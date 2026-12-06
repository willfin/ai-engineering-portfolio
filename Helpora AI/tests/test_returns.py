from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from helpora.main import create_app
from helpora.orders import OrderService
from helpora.repository import TicketRepository
from helpora.returns import (
    RefundStatusValue,
    ReturnAction,
    ReturnOrderFacts,
    ReturnService,
    SubmitReturnOutcome,
)


class FakeReturnProvider:
    def __init__(self) -> None:
        self.facts: dict[tuple[str, str, str], ReturnOrderFacts] = {}
        self.refund_statuses: dict[
            tuple[str, str, str],
            tuple[RefundStatusValue, str | None, str | None],
        ] = {}
        self.submissions: list[tuple[ReturnAction, str]] = []
        self.outcome = SubmitReturnOutcome(
            status="submitted",
            provider_reference="provider-return-1",
            message="Request submitted to the returns system.",
        )

    def get_order_facts(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> ReturnOrderFacts | None:
        return self.facts.get((tenant_id, order_id, customer_id))

    def get_refund_status(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> tuple[RefundStatusValue, str | None, str | None] | None:
        return self.refund_statuses.get((tenant_id, order_id, customer_id))

    def submit_approved_request(
        self, *, action: ReturnAction, idempotency_key: str
    ) -> SubmitReturnOutcome:
        self.submissions.append((action, idempotency_key))
        return self.outcome


def make_client(
    tmp_path: Path, provider: FakeReturnProvider
) -> TestClient:
    repository = TicketRepository(tmp_path / "returns.db")
    return_service = ReturnService(repository.database_path, provider=provider)
    app = create_app(
        repository=repository,
        order_service=OrderService(repository.database_path),
        return_service=return_service,
    )
    return TestClient(app)


def delivered_order(
    *,
    order_id: str = "order-1",
    customer_id: str = "customer-1",
    delivered_at: str | None = None,
    status: str = "delivered",
    refundable_amount: float | None = 49.99,
) -> ReturnOrderFacts:
    return ReturnOrderFacts(
        order_id=order_id,
        customer_id=customer_id,
        status=status,
        delivered_at=delivered_at
        or (datetime.now(timezone.utc) - timedelta(days=5)).isoformat(),
        refundable_amount=refundable_amount,
        currency="USD",
    )


def test_eligibility_uses_tenant_policy_and_confirmed_order_facts(
    tmp_path: Path,
) -> None:
    provider = FakeReturnProvider()
    provider.facts[("tenant-a", "order-1", "customer-1")] = delivered_order(
        delivered_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    )
    client = make_client(tmp_path, provider)

    eligible = client.post(
        "/returns/eligibility",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "order-1",
            "request_type": "refund",
            "reason": "changed_mind",
        },
    )
    wrong_customer = client.post(
        "/returns/eligibility",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-2",
            "order_id": "order-1",
            "request_type": "return",
            "reason": "other",
        },
    )

    assert eligible.status_code == 200
    assert eligible.json()["eligible"] is True
    assert eligible.json()["refundable_amount"] == 49.99
    assert eligible.json()["requires_approval"] is True
    assert wrong_customer.status_code == 404


def test_expired_and_undelivered_orders_are_not_eligible(
    tmp_path: Path,
) -> None:
    provider = FakeReturnProvider()
    provider.facts[("tenant-a", "old-order", "customer-1")] = delivered_order(
        order_id="old-order",
        delivered_at=(datetime.now(timezone.utc) - timedelta(days=90)).isoformat(),
    )
    provider.facts[("tenant-a", "new-order", "customer-1")] = delivered_order(
        order_id="new-order",
        status="in_transit",
    )
    client = make_client(tmp_path, provider)

    expired = client.post(
        "/returns/eligibility",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "old-order",
            "request_type": "return",
            "reason": "changed_mind",
        },
    ).json()
    not_delivered = client.post(
        "/returns/eligibility",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "new-order",
            "request_type": "return",
            "reason": "changed_mind",
        },
    ).json()

    assert expired["eligible"] is False
    assert expired["reason"] == "return_window_expired"
    assert not_delivered["eligible"] is False
    assert not_delivered["reason"] == "order_not_delivered"


def test_damaged_item_requires_evidence_then_human_approval(
    tmp_path: Path,
) -> None:
    provider = FakeReturnProvider()
    provider.facts[("tenant-a", "order-1", "customer-1")] = delivered_order()
    client = make_client(tmp_path, provider)

    created = client.post(
        "/returns/requests",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "order-1",
            "request_type": "replacement",
            "reason": "damaged",
            "details": "The package arrived with a cracked item.",
        },
    )

    assert created.status_code == 201
    request_id = created.json()["id"]
    assert created.json()["status"] == "pending_evidence"
    assert provider.submissions == []

    premature_approval = client.post(
        f"/returns/requests/{request_id}/decision?tenant_id=tenant-a",
        json={"approver_id": "agent-1", "approved": True},
    )
    assert premature_approval.status_code == 409

    evidence = client.post(
        f"/returns/requests/{request_id}/evidence?tenant_id=tenant-a",
        json={"evidence_references": ["upload://photo-1"]},
    )
    assert evidence.status_code == 200
    assert evidence.json()["status"] == "pending_approval"

    approved = client.post(
        f"/returns/requests/{request_id}/decision?tenant_id=tenant-a",
        json={"approver_id": "agent-1", "approved": True},
    )
    assert approved.status_code == 200
    assert approved.json()["status"] == "submitted"
    assert approved.json()["approval_actor"] == "agent-1"
    assert approved.json()["provider_reference"] == "provider-return-1"
    assert provider.submissions[0][1] == f"tenant-a:{request_id}"


def test_refund_status_is_provider_confirmed_and_logged(
    tmp_path: Path,
) -> None:
    provider = FakeReturnProvider()
    provider.facts[("tenant-a", "order-1", "customer-1")] = delivered_order()
    provider.refund_statuses[("tenant-a", "order-1", "customer-1")] = (
        "processing",
        "refund-1",
        "Refund is being processed.",
    )
    client = make_client(tmp_path, provider)

    result = client.get(
        "/refunds/order-1/status",
        params={"tenant_id": "tenant-a", "customer_id": "customer-1"},
    )

    assert result.status_code == 200
    assert result.json()["status"] == "processing"
    assert result.json()["provider_reference"] == "refund-1"


def test_refund_request_rejected_when_existing_refund_is_processing(
    tmp_path: Path,
) -> None:
    provider = FakeReturnProvider()
    provider.facts[("tenant-a", "order-1", "customer-1")] = delivered_order()
    provider.refund_statuses[("tenant-a", "order-1", "customer-1")] = (
        "processing",
        "refund-1",
        "Refund is being processed.",
    )
    client = make_client(tmp_path, provider)

    response = client.post(
        "/returns/requests",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "order-1",
            "request_type": "refund",
            "reason": "defective",
            "details": "Item does not turn on.",
        },
    )

    assert response.status_code == 409
    assert "already pending" in response.json()["detail"]


def test_returns_routes_report_missing_integration(tmp_path: Path) -> None:
    repository = TicketRepository(tmp_path / "returns.db")
    app = create_app(
        repository=repository,
        return_service=ReturnService(repository.database_path),
    )
    client = TestClient(app)

    response = client.post(
        "/returns/eligibility",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "order-1",
            "request_type": "return",
            "reason": "other",
        },
    )

    assert response.status_code == 503


def test_tenant_policy_can_change_window_and_human_can_reject_request(
    tmp_path: Path,
) -> None:
    provider = FakeReturnProvider()
    provider.facts[("tenant-a", "order-1", "customer-1")] = delivered_order(
        delivered_at=(datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
    )
    client = make_client(tmp_path, provider)
    policy = client.put(
        "/returns/policy",
        json={"tenant_id": "tenant-a", "return_window_days": 3},
    )
    rejected_eligibility = client.post(
        "/returns/eligibility",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "order-1",
            "request_type": "return",
            "reason": "other",
        },
    )
    provider.facts[("tenant-a", "order-1", "customer-1")] = delivered_order(
        delivered_at=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    )
    request = client.post(
        "/returns/requests",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_id": "order-1",
            "request_type": "return",
            "reason": "other",
            "details": "Please review this return.",
        },
    )
    decision = client.post(
        f"/returns/requests/{request.json()['id']}/decision?tenant_id=tenant-a",
        json={"approver_id": "agent-1", "approved": False},
    )

    assert policy.status_code == 200
    assert policy.json()["return_window_days"] == 3
    assert rejected_eligibility.json()["eligible"] is False
    assert rejected_eligibility.json()["reason"] == "return_window_expired"
    assert decision.status_code == 200
    assert decision.json()["status"] == "rejected"
    assert provider.submissions == []
