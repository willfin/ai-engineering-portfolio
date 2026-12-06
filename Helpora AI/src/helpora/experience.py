import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field, model_validator


ExperienceChannel = Literal["email", "whatsapp"]
FollowUpStatus = Literal[
    "scheduled", "sending", "sent", "failed", "skipped_no_consent"
]
ComplaintStatus = Literal["open", "in_review", "resolved"]
SurveyStatus = Literal["pending", "responded", "expired"]


class CustomerProfileUpdate(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    customer_id: str = Field(min_length=1, max_length=256)
    first_name: str | None = Field(default=None, max_length=120)
    preferred_language: str | None = Field(default=None, max_length=32)
    tier: str | None = Field(default=None, max_length=64)
    is_vip: bool = False
    attributes: dict[str, str | bool | int] = Field(default_factory=dict)
    email: str | None = Field(default=None, max_length=320)
    whatsapp_number: str | None = Field(default=None, max_length=32)
    email_opt_in: bool = False
    whatsapp_opt_in: bool = False


class CustomerProfile(CustomerProfileUpdate):
    updated_at: str


class TenantExperiencePolicy(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    vip_tiers: list[str] = Field(default_factory=lambda: ["vip"])

    @model_validator(mode="after")
    def normalize_vip_tiers(self) -> "TenantExperiencePolicy":
        self.vip_tiers = sorted(
            {tier.strip().casefold() for tier in self.vip_tiers if tier.strip()}
        )
        return self


class ComplaintCase(BaseModel):
    id: str
    tenant_id: str
    customer_id: str | None
    ticket_id: str
    classification: Literal["complaint", "frustration"]
    sentiment: str
    summary: str
    status: ComplaintStatus
    created_at: str
    updated_at: str


class ComplaintStatusUpdate(BaseModel):
    status: ComplaintStatus


class FollowUpRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    customer_id: str = Field(min_length=1, max_length=256)
    ticket_id: str | None = Field(default=None, max_length=64)
    channel: ExperienceChannel
    message: str = Field(min_length=1, max_length=4000)
    scheduled_at: str

    @model_validator(mode="after")
    def validate_schedule(self) -> "FollowUpRequest":
        try:
            scheduled = datetime.fromisoformat(self.scheduled_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("scheduled_at must be a valid ISO-8601 datetime.") from exc
        if scheduled.tzinfo is None:
            raise ValueError("scheduled_at must include a timezone.")
        return self


class FollowUp(BaseModel):
    id: str
    tenant_id: str
    customer_id: str
    ticket_id: str | None
    channel: ExperienceChannel
    message: str
    scheduled_at: str
    status: FollowUpStatus
    sent_at: str | None = None
    error: str | None = None
    created_at: str


class FollowUpDispatchResult(BaseModel):
    processed: int
    sent: int
    skipped_no_consent: int


class SurveyIssued(BaseModel):
    id: str
    tenant_id: str
    ticket_id: str
    status: Literal["pending"] = "pending"
    response_token: str
    expires_at: str


class SurveyResponseRequest(BaseModel):
    response_token: str = Field(min_length=20, max_length=256)
    rating: int = Field(ge=1, le=5)
    comment: str | None = Field(default=None, max_length=2000)


class CustomerSatisfactionSurvey(BaseModel):
    id: str
    tenant_id: str
    ticket_id: str
    customer_id: str | None
    status: SurveyStatus
    rating: int | None
    comment: str | None
    created_at: str
    expires_at: str
    responded_at: str | None


class FollowUpNotifier(Protocol):
    def send_follow_up(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        channel: ExperienceChannel,
        recipient: str,
        message: str,
        idempotency_key: str,
    ) -> None: ...


class FollowUpNotifierUnavailable(RuntimeError):
    """Raised when scheduled follow-up delivery is not configured."""


class FollowUpDispatchFailed(RuntimeError):
    """Raised when a scheduled follow-up could not be delivered."""


class ExperienceService:
    def __init__(
        self,
        database_path: str | Path,
        *,
        notifier: FollowUpNotifier | None = None,
    ) -> None:
        self._database_path = str(database_path)
        self._notifier = notifier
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
                CREATE TABLE IF NOT EXISTS customer_profiles (
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    profile_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, customer_id)
                );
                CREATE TABLE IF NOT EXISTS tenant_experience_policies (
                    tenant_id TEXT PRIMARY KEY,
                    policy_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS complaint_cases (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT,
                    ticket_id TEXT NOT NULL,
                    classification TEXT NOT NULL,
                    sentiment TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE (tenant_id, ticket_id)
                );
                CREATE INDEX IF NOT EXISTS ix_complaint_cases_tenant_status
                    ON complaint_cases (tenant_id, status, created_at DESC);
                CREATE TABLE IF NOT EXISTS experience_follow_ups (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    ticket_id TEXT,
                    channel TEXT NOT NULL,
                    message TEXT NOT NULL,
                    scheduled_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    sent_at TEXT,
                    error TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_follow_ups_due
                    ON experience_follow_ups (status, scheduled_at);
                CREATE TABLE IF NOT EXISTS satisfaction_surveys (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    ticket_id TEXT NOT NULL,
                    customer_id TEXT,
                    response_token_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    rating INTEGER,
                    comment TEXT,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    responded_at TEXT,
                    UNIQUE (tenant_id, ticket_id)
                );
                """
            )

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @classmethod
    def _now_iso(cls) -> str:
        return cls._now().isoformat()

    def get_policy(self, tenant_id: str) -> TenantExperiencePolicy:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT policy_json FROM tenant_experience_policies WHERE tenant_id = ?",
                (tenant_id,),
            ).fetchone()
        if row is None:
            return TenantExperiencePolicy(tenant_id=tenant_id)
        return TenantExperiencePolicy.model_validate_json(row["policy_json"])

    def set_policy(self, policy: TenantExperiencePolicy) -> TenantExperiencePolicy:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tenant_experience_policies (tenant_id, policy_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT (tenant_id) DO UPDATE SET
                    policy_json = excluded.policy_json,
                    updated_at = excluded.updated_at
                """,
                (policy.tenant_id, policy.model_dump_json(), self._now_iso()),
            )
        return policy

    def upsert_profile(self, payload: CustomerProfileUpdate) -> CustomerProfile:
        now = self._now_iso()
        profile_data = payload.model_dump(exclude={"tenant_id", "customer_id"})
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO customer_profiles (
                    tenant_id, customer_id, profile_json, updated_at
                ) VALUES (?, ?, ?, ?)
                ON CONFLICT (tenant_id, customer_id) DO UPDATE SET
                    profile_json = excluded.profile_json,
                    updated_at = excluded.updated_at
                """,
                (
                    payload.tenant_id,
                    payload.customer_id,
                    json.dumps(profile_data, ensure_ascii=False),
                    now,
                ),
            )
        profile = self.get_profile(payload.tenant_id, payload.customer_id)
        if profile is None:
            raise RuntimeError("Customer profile could not be retrieved after saving.")
        return profile

    def get_profile(
        self, tenant_id: str, customer_id: str
    ) -> CustomerProfile | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT profile_json, updated_at FROM customer_profiles
                WHERE tenant_id = ? AND customer_id = ?
                """,
                (tenant_id, customer_id),
            ).fetchone()
        if row is None:
            return None
        profile_data = json.loads(row["profile_json"])
        policy = self.get_policy(tenant_id)
        tier = profile_data.get("tier")
        is_vip = bool(profile_data.get("is_vip")) or (
            isinstance(tier, str) and tier.casefold() in policy.vip_tiers
        )
        return CustomerProfile(
            tenant_id=tenant_id,
            customer_id=customer_id,
            updated_at=row["updated_at"],
            **{**profile_data, "is_vip": is_vip},
        )

    def personalization_context(
        self, tenant_id: str, customer_id: str | None
    ) -> dict[str, str]:
        if customer_id is None:
            return {}
        profile = self.get_profile(tenant_id, customer_id)
        if profile is None:
            return {}
        context: dict[str, str] = {}
        if profile.first_name:
            context["first_name"] = profile.first_name
        if profile.preferred_language:
            context["preferred_language"] = profile.preferred_language
        return context

    def record_ticket_signals(
        self,
        *,
        tenant_id: str,
        ticket_id: str,
        customer_id: str | None,
        category: str,
        sentiment: str,
        frustration_detected: bool,
        summary: str,
    ) -> ComplaintCase | None:
        if category != "complaint" and not frustration_detected:
            return None
        classification: Literal["complaint", "frustration"] = (
            "complaint" if category == "complaint" else "frustration"
        )
        now = self._now_iso()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO complaint_cases (
                    id, tenant_id, customer_id, ticket_id, classification,
                    sentiment, summary, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                ON CONFLICT (tenant_id, ticket_id) DO UPDATE SET
                    classification = excluded.classification,
                    sentiment = excluded.sentiment,
                    summary = excluded.summary,
                    updated_at = excluded.updated_at
                """,
                (
                    uuid.uuid4().hex,
                    tenant_id,
                    customer_id,
                    ticket_id,
                    classification,
                    sentiment,
                    summary,
                    now,
                    now,
                ),
            )
            row = connection.execute(
                """
                SELECT * FROM complaint_cases
                WHERE tenant_id = ? AND ticket_id = ?
                """,
                (tenant_id, ticket_id),
            ).fetchone()
        return ComplaintCase.model_validate(dict(row))

    def list_complaints(
        self,
        *,
        tenant_id: str,
        customer_id: str | None = None,
        status_filter: ComplaintStatus | None = None,
    ) -> list[ComplaintCase]:
        clauses = ["tenant_id = ?"]
        values: list[str] = [tenant_id]
        if customer_id is not None:
            clauses.append("customer_id = ?")
            values.append(customer_id)
        if status_filter is not None:
            clauses.append("status = ?")
            values.append(status_filter)
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM complaint_cases
                WHERE {" AND ".join(clauses)}
                ORDER BY updated_at DESC
                """,
                values,
            ).fetchall()
        return [ComplaintCase.model_validate(dict(row)) for row in rows]

    def set_complaint_status(
        self, *, tenant_id: str, complaint_id: str, status: ComplaintStatus
    ) -> ComplaintCase | None:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE complaint_cases SET status = ?, updated_at = ?
                WHERE tenant_id = ? AND id = ?
                """,
                (status, self._now_iso(), tenant_id, complaint_id),
            )
            if cursor.rowcount == 0:
                return None
            row = connection.execute(
                "SELECT * FROM complaint_cases WHERE tenant_id = ? AND id = ?",
                (tenant_id, complaint_id),
            ).fetchone()
        return ComplaintCase.model_validate(dict(row))

    def create_follow_up(self, payload: FollowUpRequest) -> FollowUp:
        profile = self.get_profile(payload.tenant_id, payload.customer_id)
        if profile is None:
            raise LookupError("Customer profile not found.")
        has_consent = (
            profile.email_opt_in
            if payload.channel == "email"
            else profile.whatsapp_opt_in
        )
        if not has_consent:
            raise PermissionError(
                f"Customer has not opted in to {payload.channel} follow-ups."
            )
        has_contact = (
            bool(profile.email)
            if payload.channel == "email"
            else bool(profile.whatsapp_number)
        )
        if not has_contact:
            raise ValueError(f"Customer has no {payload.channel} contact configured.")
        scheduled = datetime.fromisoformat(payload.scheduled_at.replace("Z", "+00:00"))
        follow_up = FollowUp(
            id=uuid.uuid4().hex,
            tenant_id=payload.tenant_id,
            customer_id=payload.customer_id,
            ticket_id=payload.ticket_id,
            channel=payload.channel,
            message=payload.message,
            scheduled_at=scheduled.astimezone(timezone.utc).isoformat(),
            status="scheduled",
            created_at=self._now_iso(),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO experience_follow_ups (
                    id, tenant_id, customer_id, ticket_id, channel, message,
                    scheduled_at, status, sent_at, error, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?)
                """,
                (
                    follow_up.id,
                    follow_up.tenant_id,
                    follow_up.customer_id,
                    follow_up.ticket_id,
                    follow_up.channel,
                    follow_up.message,
                    follow_up.scheduled_at,
                    follow_up.status,
                    follow_up.created_at,
                ),
            )
        return follow_up

    def list_follow_ups(
        self, *, tenant_id: str, customer_id: str | None = None
    ) -> list[FollowUp]:
        with self._connect() as connection:
            if customer_id is None:
                rows = connection.execute(
                    """
                    SELECT * FROM experience_follow_ups WHERE tenant_id = ?
                    ORDER BY scheduled_at DESC
                    """,
                    (tenant_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM experience_follow_ups
                    WHERE tenant_id = ? AND customer_id = ?
                    ORDER BY scheduled_at DESC
                    """,
                    (tenant_id, customer_id),
                ).fetchall()
        return [FollowUp.model_validate(dict(row)) for row in rows]

    def dispatch_due_follow_ups(self, *, limit: int = 50) -> FollowUpDispatchResult:
        if self._notifier is None:
            raise FollowUpNotifierUnavailable(
                "No follow-up notification provider is configured."
            )
        processed = sent = skipped = failed = 0
        now = self._now_iso()
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id FROM experience_follow_ups
                WHERE status = 'scheduled' AND scheduled_at <= ?
                ORDER BY scheduled_at
                LIMIT ?
                """,
                (now, limit),
            ).fetchall()
        for selected in rows:
            with self._connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                row = connection.execute(
                    """
                    SELECT * FROM experience_follow_ups
                    WHERE id = ? AND status = 'scheduled'
                    """,
                    (selected["id"],),
                ).fetchone()
                if row is None:
                    continue
                connection.execute(
                    "UPDATE experience_follow_ups SET status = 'sending' WHERE id = ?",
                    (row["id"],),
                )
                follow_up = FollowUp.model_validate(dict(row))
            processed += 1
            profile = self.get_profile(follow_up.tenant_id, follow_up.customer_id)
            has_consent = bool(
                profile
                and (
                    profile.email_opt_in
                    if follow_up.channel == "email"
                    else profile.whatsapp_opt_in
                )
            )
            has_contact = bool(
                profile
                and (
                    profile.email
                    if follow_up.channel == "email"
                    else profile.whatsapp_number
                )
            )
            if not has_consent or not has_contact or profile is None:
                with self._connect() as connection:
                    connection.execute(
                        """
                        UPDATE experience_follow_ups
                        SET status = 'skipped_no_consent',
                            error = 'Consent is no longer active.'
                        WHERE id = ?
                        """,
                        (follow_up.id,),
                    )
                skipped += 1
                continue
            recipient = (
                profile.email
                if follow_up.channel == "email"
                else profile.whatsapp_number
            )
            if recipient is None:
                with self._connect() as connection:
                    connection.execute(
                        """
                        UPDATE experience_follow_ups
                        SET status = 'skipped_no_consent',
                            error = 'Contact is no longer available.'
                        WHERE id = ?
                        """,
                        (follow_up.id,),
                    )
                skipped += 1
                continue
            try:
                self._notifier.send_follow_up(
                    tenant_id=follow_up.tenant_id,
                    customer_id=follow_up.customer_id,
                    channel=follow_up.channel,
                    recipient=recipient,
                    message=follow_up.message,
                    idempotency_key=f"{follow_up.tenant_id}:{follow_up.id}",
                )
            except Exception as exc:
                with self._connect() as connection:
                    connection.execute(
                        """
                        UPDATE experience_follow_ups
                        SET status = 'failed', error = ?
                        WHERE id = ?
                        """,
                        (type(exc).__name__, follow_up.id),
                    )
                raise FollowUpDispatchFailed(
                    f"Follow-up delivery failed for job {follow_up.id}."
                ) from exc
            with self._connect() as connection:
                connection.execute(
                    """
                    UPDATE experience_follow_ups
                    SET status = 'sent', sent_at = ?, error = NULL
                    WHERE id = ?
                    """,
                    (self._now_iso(), follow_up.id),
                )
            sent += 1
        return FollowUpDispatchResult(
            processed=processed,
            sent=sent,
            skipped_no_consent=skipped,
        )

    def issue_survey(
        self, *, tenant_id: str, ticket_id: str, customer_id: str | None
    ) -> SurveyIssued:
        survey_id = uuid.uuid4().hex
        response_token = secrets.token_urlsafe(32)
        now = self._now()
        expires_at = (now + timedelta(days=30)).isoformat()
        with self._connect() as connection:
            try:
                connection.execute(
                    """
                    INSERT INTO satisfaction_surveys (
                        id, tenant_id, ticket_id, customer_id,
                        response_token_hash, status, rating, comment,
                        created_at, expires_at, responded_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', NULL, NULL, ?, ?, NULL)
                    """,
                    (
                        survey_id,
                        tenant_id,
                        ticket_id,
                        customer_id,
                        hashlib.sha256(response_token.encode()).hexdigest(),
                        now.isoformat(),
                        expires_at,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("A survey has already been issued for this ticket.") from exc
        return SurveyIssued(
            id=survey_id,
            tenant_id=tenant_id,
            ticket_id=ticket_id,
            response_token=response_token,
            expires_at=expires_at,
        )

    def submit_survey_response(
        self, *, survey_id: str, response: SurveyResponseRequest
    ) -> CustomerSatisfactionSurvey:
        supplied_hash = hashlib.sha256(response.response_token.encode()).hexdigest()
        expired = False
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT * FROM satisfaction_surveys WHERE id = ?",
                (survey_id,),
            ).fetchone()
            if row is None:
                raise LookupError("Survey not found.")
            if not hmac.compare_digest(row["response_token_hash"], supplied_hash):
                raise PermissionError("Invalid survey response token.")
            if row["status"] != "pending":
                raise ValueError("Survey is no longer accepting responses.")
            if datetime.fromisoformat(row["expires_at"]) <= self._now():
                connection.execute(
                    "UPDATE satisfaction_surveys SET status = 'expired' WHERE id = ?",
                    (survey_id,),
                )
                expired = True
            else:
                responded_at = self._now_iso()
                connection.execute(
                    """
                    UPDATE satisfaction_surveys
                    SET status = 'responded', rating = ?, comment = ?, responded_at = ?
                    WHERE id = ?
                    """,
                    (response.rating, response.comment, responded_at, survey_id),
                )
                updated = connection.execute(
                    "SELECT * FROM satisfaction_surveys WHERE id = ?",
                    (survey_id,),
                ).fetchone()
        if expired:
            raise ValueError("Survey has expired.")
        result = dict(updated)
        result.pop("response_token_hash")
        return CustomerSatisfactionSurvey.model_validate(result)

    def list_surveys(
        self, *, tenant_id: str
    ) -> list[CustomerSatisfactionSurvey]:
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE satisfaction_surveys
                SET status = 'expired'
                WHERE tenant_id = ? AND status = 'pending' AND expires_at <= ?
                """,
                (tenant_id, self._now_iso()),
            )
            rows = connection.execute(
                """
                SELECT id, tenant_id, ticket_id, customer_id, status, rating,
                       comment, created_at, expires_at, responded_at
                FROM satisfaction_surveys
                WHERE tenant_id = ?
                ORDER BY created_at DESC
                """,
                (tenant_id,),
            ).fetchall()
        return [CustomerSatisfactionSurvey.model_validate(dict(row)) for row in rows]
