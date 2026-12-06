import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field, model_validator


ReturnRequestType = Literal["return", "refund", "replacement"]
ReturnReason = Literal[
    "damaged",
    "wrong_item",
    "defective",
    "changed_mind",
    "other",
]
ReturnActionStatus = Literal[
    "pending_evidence",
    "pending_approval",
    "submitted",
    "completed",
    "rejected",
    "failed",
]
RefundStatusValue = Literal[
    "pending",
    "processing",
    "completed",
    "failed",
    "not_found",
]


class ReturnsIntegrationUnavailable(RuntimeError):
    """Raised when a return, refund, or replacement integration is unavailable."""


class ReturnSubmissionFailed(RuntimeError):
    """Raised when an approved request could not be confirmed by its provider."""


class ReturnPolicy(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    return_window_days: int = Field(default=30, ge=0, le=3650)
    require_approval: Literal[True] = True
    require_evidence_for_damaged_or_wrong_item: bool = True
    allow_refunds: bool = True
    allow_replacements: bool = True


class ReturnOrderFacts(BaseModel):
    order_id: str
    customer_id: str
    status: str
    delivered_at: str | None = None
    refundable_amount: float | None = Field(default=None, ge=0)
    currency: str | None = Field(default=None, min_length=3, max_length=3)


class ReturnEligibilityRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    customer_id: str = Field(min_length=1, max_length=256)
    order_id: str = Field(min_length=1, max_length=256)
    request_type: ReturnRequestType
    reason: ReturnReason


class ReturnEligibility(BaseModel):
    eligible: bool
    request_type: ReturnRequestType
    order_id: str
    reason: str
    explanation: str
    requires_evidence: bool = False
    requires_approval: bool = True
    refundable_amount: float | None = None
    currency: str | None = None
    policy_return_window_days: int


class CreateReturnRequest(ReturnEligibilityRequest):
    details: str = Field(min_length=1, max_length=4000)
    evidence_references: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def validate_evidence_references(self) -> "CreateReturnRequest":
        if any(not reference.strip() for reference in self.evidence_references):
            raise ValueError("Evidence references must not be blank.")
        return self


class ReturnAction(BaseModel):
    id: str
    tenant_id: str
    customer_id: str
    order_id: str
    request_type: ReturnRequestType
    reason: ReturnReason
    details: str
    evidence_references: list[str]
    refundable_amount: float | None
    currency: str | None
    status: ReturnActionStatus
    requires_approval: bool
    approval_actor: str | None = None
    provider_reference: str | None = None
    outcome_message: str | None = None
    created_at: str
    updated_at: str


class SubmitReturnOutcome(BaseModel):
    status: Literal["submitted", "completed", "rejected"]
    provider_reference: str | None = None
    message: str


class ReturnApprovalDecision(BaseModel):
    approver_id: str = Field(min_length=1, max_length=256)
    approved: bool


class ReturnEvidenceRequest(BaseModel):
    evidence_references: list[str] = Field(min_length=1, max_length=10)

    @model_validator(mode="after")
    def validate_references(self) -> "ReturnEvidenceRequest":
        if any(not reference.strip() for reference in self.evidence_references):
            raise ValueError("Evidence references must not be blank.")
        return self


class RefundStatusView(BaseModel):
    tenant_id: str
    customer_id: str
    order_id: str
    status: RefundStatusValue
    provider_reference: str | None = None
    message: str | None = None
    checked_at: str


class ReturnProvider(Protocol):
    def get_order_facts(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> ReturnOrderFacts | None: ...

    def get_refund_status(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> tuple[RefundStatusValue, str | None, str | None] | None: ...

    def submit_approved_request(
        self,
        *,
        action: ReturnAction,
        idempotency_key: str,
    ) -> SubmitReturnOutcome: ...


class ReturnService:
    def __init__(
        self,
        database_path: str | Path,
        *,
        provider: ReturnProvider | None = None,
    ) -> None:
        self._database_path = str(database_path)
        self._provider = provider
        if self._database_path != ":memory:":
            Path(self._database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS return_policies (
                    tenant_id TEXT PRIMARY KEY,
                    policy_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS return_actions (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    request_type TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    details TEXT NOT NULL,
                    evidence_references TEXT NOT NULL,
                    refundable_amount REAL,
                    currency TEXT,
                    status TEXT NOT NULL,
                    requires_approval INTEGER NOT NULL,
                    approval_actor TEXT,
                    provider_reference TEXT,
                    outcome_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_return_actions_tenant_customer
                    ON return_actions (tenant_id, customer_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS refund_status_checks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    order_id TEXT NOT NULL,
                    refund_status TEXT NOT NULL,
                    provider_reference TEXT,
                    checked_at TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _serialize_action(row: sqlite3.Row) -> ReturnAction:
        result = dict(row)
        result["evidence_references"] = json.loads(result["evidence_references"])
        result["requires_approval"] = bool(result["requires_approval"])
        return ReturnAction.model_validate(result)

    def get_policy(self, tenant_id: str) -> ReturnPolicy:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT policy_json FROM return_policies WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
        if row is None:
            return ReturnPolicy(tenant_id=tenant_id)
        return ReturnPolicy.model_validate_json(row["policy_json"])

    def set_policy(self, policy: ReturnPolicy) -> ReturnPolicy:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO return_policies (tenant_id, policy_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT (tenant_id) DO UPDATE SET
                    policy_json = excluded.policy_json,
                    updated_at = excluded.updated_at
                """,
                (
                    policy.tenant_id,
                    policy.model_dump_json(),
                    self._now(),
                ),
            )
        return policy

    def _get_order_facts(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> ReturnOrderFacts | None:
        if self._provider is None:
            raise ReturnsIntegrationUnavailable(
                "Returns are unavailable because no returns provider is configured."
            )
        return self._provider.get_order_facts(
            tenant_id=tenant_id,
            order_id=order_id,
            customer_id=customer_id,
        )

    @staticmethod
    def _assess_eligibility(
        request: ReturnEligibilityRequest,
        policy: ReturnPolicy,
        facts: ReturnOrderFacts,
        *,
        existing_refund_status: RefundStatusValue | None = None,
    ) -> ReturnEligibility:
        reason = "eligible"
        explanation = "Order is eligible under the tenant's configured policy."
        eligible = True

        if request.request_type == "refund" and not policy.allow_refunds:
            eligible = False
            reason = "refunds_disabled"
            explanation = "Refund requests are disabled by this tenant's policy."
        elif request.request_type == "replacement" and not policy.allow_replacements:
            eligible = False
            reason = "replacements_disabled"
            explanation = "Replacement requests are disabled by this tenant's policy."
        elif facts.status.lower() != "delivered":
            eligible = False
            reason = "order_not_delivered"
            explanation = "The order provider has not confirmed that this order was delivered."
        elif not facts.delivered_at:
            eligible = False
            reason = "delivery_date_unavailable"
            explanation = "The order provider did not provide a delivery date to verify the return window."
        else:
            try:
                delivered_at = datetime.fromisoformat(
                    facts.delivered_at.replace("Z", "+00:00")
                )
            except ValueError:
                eligible = False
                reason = "invalid_delivery_date"
                explanation = "The delivery date could not be validated."
            else:
                if delivered_at.tzinfo is None:
                    delivered_at = delivered_at.replace(tzinfo=timezone.utc)
                if delivered_at > datetime.now(timezone.utc) + timedelta(minutes=5):
                    eligible = False
                    reason = "invalid_delivery_date"
                    explanation = "The delivery date is in the future and cannot be validated."
                elif datetime.now(timezone.utc) - delivered_at > timedelta(
                    days=policy.return_window_days
                ):
                    eligible = False
                    reason = "return_window_expired"
                    explanation = (
                        f"The configured {policy.return_window_days}-day return window has expired."
                    )
        if (
            eligible
            and request.request_type == "refund"
            and (facts.refundable_amount is None or facts.refundable_amount <= 0)
        ):
            eligible = False
            reason = "refund_amount_unavailable"
            explanation = "The order provider did not confirm a refundable amount."

        if (
            eligible
            and request.request_type == "refund"
            and existing_refund_status in {"pending", "processing", "completed"}
        ):
            eligible = False
            reason = "refund_already_exists"
            explanation = "An existing refund is already pending, processing, or completed."

        requires_evidence = (
            request.reason in {"damaged", "wrong_item"}
            and policy.require_evidence_for_damaged_or_wrong_item
        )
        return ReturnEligibility(
            eligible=eligible,
            request_type=request.request_type,
            order_id=facts.order_id,
            reason=reason,
            explanation=explanation,
            requires_evidence=requires_evidence,
            requires_approval=True,
            refundable_amount=(
                facts.refundable_amount if request.request_type == "refund" else None
            ),
            currency=facts.currency if request.request_type == "refund" else None,
            policy_return_window_days=policy.return_window_days,
        )

    def check_eligibility(
        self, request: ReturnEligibilityRequest
    ) -> ReturnEligibility:
        facts = self._get_order_facts(
            tenant_id=request.tenant_id,
            order_id=request.order_id,
            customer_id=request.customer_id,
        )
        if facts is None:
            raise LookupError("Order not found for this customer.")
        if facts.order_id != request.order_id or facts.customer_id != request.customer_id:
            raise LookupError("Order not found for this customer.")
        if request.request_type == "refund":
            refund = self.get_refund_status(
                tenant_id=request.tenant_id,
                order_id=request.order_id,
                customer_id=request.customer_id,
                _record_check=False,
            )
            existing_status = refund["status"] if refund else None
        else:
            existing_status = None
        return self._assess_eligibility(
            request,
            self.get_policy(request.tenant_id),
            facts,
            existing_refund_status=existing_status,
        )

    def create_request(self, request: CreateReturnRequest) -> ReturnAction:
        eligibility = self.check_eligibility(request)
        if not eligibility.eligible:
            raise ValueError(eligibility.explanation)
        status: ReturnActionStatus = (
            "pending_evidence"
            if eligibility.requires_evidence and not request.evidence_references
            else "pending_approval"
        )
        now = self._now()
        action = ReturnAction(
            id=uuid.uuid4().hex,
            tenant_id=request.tenant_id,
            customer_id=request.customer_id,
            order_id=request.order_id,
            request_type=request.request_type,
            reason=request.reason,
            details=request.details,
            evidence_references=request.evidence_references,
            refundable_amount=eligibility.refundable_amount,
            currency=eligibility.currency,
            status=status,
            requires_approval=eligibility.requires_approval,
            created_at=now,
            updated_at=now,
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO return_actions (
                    id, tenant_id, customer_id, order_id, request_type, reason,
                    details, evidence_references, refundable_amount, currency,
                    status, requires_approval, approval_actor, provider_reference,
                    outcome_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, ?, ?)
                """,
                (
                    action.id,
                    action.tenant_id,
                    action.customer_id,
                    action.order_id,
                    action.request_type,
                    action.reason,
                    action.details,
                    json.dumps(action.evidence_references, ensure_ascii=False),
                    action.refundable_amount,
                    action.currency,
                    action.status,
                    int(action.requires_approval),
                    now,
                    now,
                ),
            )
        return action

    def get_request(
        self, *, tenant_id: str, request_id: str
    ) -> ReturnAction | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM return_actions WHERE tenant_id = ? AND id = ?",
                (tenant_id, request_id),
            ).fetchone()
        return self._serialize_action(row) if row is not None else None

    def list_requests(
        self, *, tenant_id: str, customer_id: str | None = None
    ) -> list[ReturnAction]:
        with self._connect() as connection:
            if customer_id is None:
                rows = connection.execute(
                    """
                    SELECT * FROM return_actions
                    WHERE tenant_id = ? ORDER BY created_at DESC
                    """,
                    (tenant_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM return_actions
                    WHERE tenant_id = ? AND customer_id = ?
                    ORDER BY created_at DESC
                    """,
                    (tenant_id, customer_id),
                ).fetchall()
        return [self._serialize_action(row) for row in rows]

    def add_evidence(
        self,
        *,
        tenant_id: str,
        request_id: str,
        evidence_references: list[str],
    ) -> ReturnAction | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM return_actions
                WHERE tenant_id = ? AND id = ?
                """,
                (tenant_id, request_id),
            ).fetchone()
            if row is None:
                return None
            action = self._serialize_action(row)
            if action.status != "pending_evidence":
                raise ValueError("Evidence can only be added to requests pending evidence.")
            merged = list(dict.fromkeys(action.evidence_references + evidence_references))
            if not merged:
                raise ValueError("At least one evidence reference is required.")
            connection.execute(
                """
                UPDATE return_actions
                SET evidence_references = ?, status = 'pending_approval',
                    updated_at = ?
                WHERE tenant_id = ? AND id = ?
                """,
                (
                    json.dumps(merged, ensure_ascii=False),
                    self._now(),
                    tenant_id,
                    request_id,
                ),
            )
        return self.get_request(tenant_id=tenant_id, request_id=request_id)

    def decide_request(
        self,
        *,
        tenant_id: str,
        request_id: str,
        approver_id: str,
        approved: bool,
    ) -> ReturnAction:
        if not approver_id.strip():
            raise ValueError("approver_id must not be blank.")
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT * FROM return_actions
                WHERE tenant_id = ? AND id = ?
                """,
                (tenant_id, request_id),
            ).fetchone()
            if row is None:
                raise LookupError("Return request not found.")
            action = self._serialize_action(row)
            if action.status != "pending_approval":
                raise ValueError(
                    f"Request cannot be decided while status is '{action.status}'."
                )
            if not approved:
                connection.execute(
                    """
                    UPDATE return_actions
                    SET status = 'rejected', approval_actor = ?,
                        outcome_message = ?, updated_at = ?
                    WHERE tenant_id = ? AND id = ?
                    """,
                    (
                        approver_id,
                        "Request rejected by human review.",
                        self._now(),
                        tenant_id,
                        request_id,
                    ),
                )
                rejected = connection.execute(
                    "SELECT * FROM return_actions WHERE tenant_id = ? AND id = ?",
                    (tenant_id, request_id),
                ).fetchone()
                return self._serialize_action(rejected)

        eligibility = self.check_eligibility(
            ReturnEligibilityRequest(
                tenant_id=action.tenant_id,
                customer_id=action.customer_id,
                order_id=action.order_id,
                request_type=action.request_type,
                reason=action.reason,
            )
        )
        if not eligibility.eligible:
            with self._connect() as connection:
                connection.execute(
                    """
                    UPDATE return_actions
                    SET status = 'rejected', approval_actor = ?,
                        outcome_message = ?, updated_at = ?
                    WHERE tenant_id = ? AND id = ?
                    """,
                    (
                        approver_id,
                        f"Request is no longer eligible: {eligibility.explanation}",
                        self._now(),
                        tenant_id,
                        request_id,
                    ),
                )
            result = self.get_request(tenant_id=tenant_id, request_id=request_id)
            if result is None:
                raise RuntimeError("Return request disappeared during approval.")
            return result

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM return_actions WHERE tenant_id = ? AND id = ?",
                (tenant_id, request_id),
            ).fetchone()
            if row is None:
                raise LookupError("Return request not found.")
            action = self._serialize_action(row)
            if action.status != "pending_approval":
                raise ValueError(
                    f"Request cannot be decided while status is '{action.status}'."
                )
            if self._provider is None:
                raise ReturnsIntegrationUnavailable(
                    "Approved requests cannot be submitted because no returns provider is configured."
                )
            connection.execute(
                """
                UPDATE return_actions
                SET status = 'submitted', approval_actor = ?, updated_at = ?
                WHERE tenant_id = ? AND id = ?
                """,
                (approver_id, self._now(), tenant_id, request_id),
            )
            approved_action = connection.execute(
                "SELECT * FROM return_actions WHERE tenant_id = ? AND id = ?",
                (tenant_id, request_id),
            ).fetchone()
            action = self._serialize_action(approved_action)

        try:
            outcome = self._provider.submit_approved_request(
                action=action,
                idempotency_key=f"{tenant_id}:{request_id}",
            )
        except Exception as exc:
            with self._connect() as connection:
                connection.execute(
                    """
                    UPDATE return_actions
                    SET status = 'failed', outcome_message = ?, updated_at = ?
                    WHERE tenant_id = ? AND id = ?
                    """,
                    (
                        "Provider submission failed. Retry or escalate after checking provider state.",
                        self._now(),
                        tenant_id,
                        request_id,
                    ),
                )
            raise ReturnSubmissionFailed(
                    "Approved request could not be confirmed. Check provider state before taking further action."
            ) from exc

        with self._connect() as connection:
            connection.execute(
                """
                UPDATE return_actions
                SET status = ?, provider_reference = ?, outcome_message = ?,
                    updated_at = ?
                WHERE tenant_id = ? AND id = ?
                """,
                (
                    outcome.status,
                    outcome.provider_reference,
                    outcome.message,
                    self._now(),
                    tenant_id,
                    request_id,
                ),
            )
        result = self.get_request(tenant_id=tenant_id, request_id=request_id)
        if result is None:
            raise RuntimeError("Return request disappeared after provider submission.")
        return result

    def get_refund_status(
        self,
        *,
        tenant_id: str,
        order_id: str,
        customer_id: str,
        _record_check: bool = True,
    ) -> dict[str, str | None] | None:
        if self._provider is None:
            raise ReturnsIntegrationUnavailable(
                "Refund status is unavailable because no returns provider is configured."
            )
        facts = self._provider.get_order_facts(
            tenant_id=tenant_id,
            order_id=order_id,
            customer_id=customer_id,
        )
        if (
            facts is None
            or facts.order_id != order_id
            or facts.customer_id != customer_id
        ):
            raise LookupError("Order not found for this customer.")
        result = self._provider.get_refund_status(
            tenant_id=tenant_id,
            order_id=order_id,
            customer_id=customer_id,
        )
        if result is None:
            return None
        refund_status, provider_reference, message = result
        checked_at = self._now()
        if _record_check:
            with self._connect() as connection:
                connection.execute(
                    """
                    INSERT INTO refund_status_checks (
                        tenant_id, customer_id, order_id, refund_status,
                        provider_reference, checked_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tenant_id,
                        customer_id,
                        order_id,
                        refund_status,
                        provider_reference,
                        checked_at,
                    ),
                )
        return {
            "tenant_id": tenant_id,
            "customer_id": customer_id,
            "order_id": order_id,
            "status": refund_status,
            "provider_reference": provider_reference,
            "message": message,
            "checked_at": checked_at,
        }
