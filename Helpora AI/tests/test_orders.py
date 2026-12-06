import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from helpora.main import create_app
from helpora.orders import (
    OrderChangeResult,
    OrderRecord,
    OrderService,
)
from helpora.repository import TicketRepository


class FakeOrderProvider:
    def __init__(self) -> None:
        self.orders = {
            ("tenant-a", "order-1", "customer-1"): OrderRecord(
                order_id="order-1",
                status="shipped",
                shipment_status="in_transit",
                tracking_number="TRACK-1",
                tracking_url="https://tracking.example.test/TRACK-1",
                estimated_delivery_at="2026-12-10T00:00:00+00:00",
                is_delayed=True,
            )
        }
        self.lookups: list[tuple[str, str, str]] = []
        self.change_requests: list[dict[str, str | None]] = []

    def get_order(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> OrderRecord | None:
        self.lookups.append((tenant_id, order_id, customer_id))
        return self.orders.get((tenant_id, order_id, customer_id))

    def request_change(
        self,
        *,
        tenant_id: str,
        order_id: str,
        customer_id: str,
        change_type: str,
        reason: str,
        new_address: str | None,
    ) -> OrderChangeResult:
        self.change_requests.append(
            {
                "tenant_id": tenant_id,
                "order_id": order_id,
                "customer_id": customer_id,
                "change_type": change_type,
                "reason": reason,
                "new_address": new_address,
            }
        )
        return OrderChangeResult(
            request_id="change-1",
            status="pending",
            requires_approval=True,
            message="Request submitted for human approval.",
        )


class FakeNotifier:
    def __init__(self) -> None:
        self.notifications: list[dict[str, str | None]] = []

    def send_delayed_delivery(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        order: OrderRecord,
        previous_estimated_delivery_at: str | None,
        idempotency_key: str,
    ) -> None:
        self.notifications.append(
            {
                "tenant_id": tenant_id,
                "customer_id": customer_id,
                "order_id": order.order_id,
                "previous_estimated_delivery_at": previous_estimated_delivery_at,
                "idempotency_key": idempotency_key,
            }
        )


def make_client(
    tmp_path: Path,
    *,
    provider: FakeOrderProvider | None = None,
    notifier: FakeNotifier | None = None,
) -> TestClient:
    repository = TicketRepository(tmp_path / "tickets.db")
    order_service = OrderService(
        repository.database_path,
        provider=provider,
        notifier=notifier,
    )
    return TestClient(create_app(repository=repository, order_service=order_service))


def _signed_body(payload: dict, secret: str) -> tuple[bytes, str]:
    body = json.dumps(payload, separators=(",", ":")).encode()
    signature = "sha256=" + hmac.new(
        secret.encode(), body, hashlib.sha256
    ).hexdigest()
    return body, signature


def test_order_lookup_returns_only_provider_confirmed_data_and_scopes_customer(
    tmp_path: Path,
) -> None:
    provider = FakeOrderProvider()
    client = make_client(tmp_path, provider=provider)

    response = client.get(
        "/orders/order-1",
        params={"tenant_id": "tenant-a", "customer_id": "customer-1"},
    )
    other_customer = client.get(
        "/orders/order-1",
        params={"tenant_id": "tenant-a", "customer_id": "customer-2"},
    )

    assert response.status_code == 200
    assert response.json()["shipment_status"] == "in_transit"
    assert response.json()["estimated_delivery_at"] == "2026-12-10T00:00:00+00:00"
    assert other_customer.status_code == 404
    assert provider.lookups == [
        ("tenant-a", "order-1", "customer-1"),
        ("tenant-a", "order-1", "customer-2"),
    ]


def test_order_change_request_delegates_policy_and_reports_approval(
    tmp_path: Path,
) -> None:
    provider = FakeOrderProvider()
    client = make_client(tmp_path, provider=provider)

    response = client.post(
        "/orders/order-1/change-requests",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "change_type": "shipping_address",
            "new_address": "10 Main Street",
            "reason": "I moved.",
        },
    )
    invalid = client.post(
        "/orders/order-1/change-requests",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "change_type": "shipping_address",
            "reason": "I moved.",
        },
    )

    assert response.status_code == 202
    assert response.json()["status"] == "pending"
    assert response.json()["requires_approval"] is True
    assert provider.change_requests[0]["new_address"] == "10 Main Street"
    assert invalid.status_code == 422


def test_missing_order_investigation_is_saved_and_tenant_scoped(
    tmp_path: Path,
) -> None:
    client = make_client(tmp_path)
    created = client.post(
        "/order-investigations",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "order_reference": "ORDER-MISSING",
            "description": "I was charged but cannot find my order.",
        },
    )

    assert created.status_code == 201
    assert created.json()["status"] == "open"
    assert len(
        client.get(
            "/order-investigations",
            params={"tenant_id": "tenant-a", "customer_id": "customer-1"},
        ).json()
    ) == 1
    assert client.get(
        "/order-investigations",
        params={"tenant_id": "tenant-b"},
    ).json() == []


def test_delayed_delivery_event_requires_signature_and_is_idempotent(
    tmp_path: Path, monkeypatch
) -> None:
    secret = "local-test-webhook-secret"
    monkeypatch.setenv("HELPORA_ORDER_WEBHOOK_SECRET", secret)
    provider = FakeOrderProvider()
    notifier = FakeNotifier()
    client = make_client(tmp_path, provider=provider, notifier=notifier)
    payload = {
        "tenant_id": "tenant-a",
        "event_id": "event-1",
        "order_id": "order-1",
        "customer_id": "customer-1",
        "previous_estimated_delivery_at": "2026-12-08T00:00:00+00:00",
    }
    body, signature = _signed_body(payload, secret)

    unauthorized = client.post(
        "/integrations/orders/delayed-delivery",
        content=body,
        headers={"X-Helpora-Signature": "sha256=invalid"},
    )
    first = client.post(
        "/integrations/orders/delayed-delivery",
        content=body,
        headers={"X-Helpora-Signature": signature},
    )
    duplicate = client.post(
        "/integrations/orders/delayed-delivery",
        content=body,
        headers={"X-Helpora-Signature": signature},
    )

    assert unauthorized.status_code == 401
    assert first.status_code == 200
    assert first.json()["status"] == "sent"
    assert duplicate.json()["status"] == "already_processed"
    assert len(notifier.notifications) == 1
    assert notifier.notifications[0]["idempotency_key"] == "tenant-a:event-1"


def test_order_endpoints_report_unconfigured_provider(tmp_path: Path) -> None:
    client = make_client(tmp_path)

    response = client.get(
        "/orders/order-unknown",
        params={"tenant_id": "tenant-a", "customer_id": "customer-1"},
    )

    assert response.status_code == 503

