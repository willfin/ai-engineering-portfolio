import hashlib
import hmac
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Protocol

from pydantic import BaseModel, Field, model_validator


class OrderIntegrationUnavailable(RuntimeError):
    """Raised when an order or notification integration is not configured."""


class OrderRecord(BaseModel):
    order_id: str
    status: str
    shipment_status: str | None = None
    tracking_number: str | None = None
    tracking_url: str | None = None
    estimated_delivery_at: str | None = None
    is_delayed: bool = False


ChangeType = Literal["cancellation", "shipping_address"]
ChangeStatus = Literal["pending", "approved", "completed", "unavailable"]


class OrderChangeRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    customer_id: str = Field(min_length=1, max_length=256)
    change_type: ChangeType
    reason: str = Field(min_length=1, max_length=2000)
    new_address: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_address_change(self) -> "OrderChangeRequest":
        if self.change_type == "shipping_address" and not self.new_address:
            raise ValueError("new_address is required for a shipping address change.")
        if self.change_type == "cancellation" and self.new_address is not None:
            raise ValueError("new_address is only valid for a shipping address change.")
        return self


class OrderChangeResult(BaseModel):
    request_id: str
    status: ChangeStatus
    message: str
    requires_approval: bool = False


class MissingOrderInvestigationRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    customer_id: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=4000)
    order_reference: str | None = Field(default=None, max_length=256)


class MissingOrderInvestigation(BaseModel):
    id: str
    tenant_id: str
    customer_id: str
    order_reference: str | None
    description: str
    status: Literal["open"] = "open"
    created_at: str


class DelayedDeliveryEvent(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    event_id: str = Field(min_length=1, max_length=256)
    order_id: str = Field(min_length=1, max_length=256)
    customer_id: str = Field(min_length=1, max_length=256)
    previous_estimated_delivery_at: str | None = None
    estimated_delivery_at: str | None = None


class DelayedDeliveryNotification(BaseModel):
    event_id: str
    status: Literal["sent", "already_processed"]


class OrderProvider(Protocol):
    def get_order(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> OrderRecord | None: ...

    def request_change(
        self,
        *,
        tenant_id: str,
        order_id: str,
        customer_id: str,
        change_type: ChangeType,
        reason: str,
        new_address: str | None,
    ) -> OrderChangeResult: ...


class DelayedDeliveryNotifier(Protocol):
    def send_delayed_delivery(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        order: OrderRecord,
        previous_estimated_delivery_at: str | None,
        idempotency_key: str,
    ) -> None: ...


class OrderService:
    def __init__(
        self,
        database_path: str | Path,
        *,
        provider: OrderProvider | None = None,
        notifier: DelayedDeliveryNotifier | None = None,
    ) -> None:
        self._database_path = str(database_path)
        self._provider = provider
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
                CREATE TABLE IF NOT EXISTS missing_order_investigations (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT NOT NULL,
                    order_reference TEXT,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_order_investigations_tenant
                    ON missing_order_investigations (tenant_id, created_at DESC);
                CREATE TABLE IF NOT EXISTS delayed_delivery_events (
                    tenant_id TEXT NOT NULL,
                    event_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, event_id)
                );
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def get_order(
        self, *, tenant_id: str, order_id: str, customer_id: str
    ) -> OrderRecord | None:
        if self._provider is None:
            raise OrderIntegrationUnavailable(
                "Order lookup is unavailable because no order provider is configured."
            )
        return self._provider.get_order(
            tenant_id=tenant_id,
            order_id=order_id,
            customer_id=customer_id,
        )

    def request_change(
        self, *, order_id: str, payload: OrderChangeRequest
    ) -> OrderChangeResult:
        if self._provider is None:
            raise OrderIntegrationUnavailable(
                "Order changes are unavailable because no order provider is configured."
            )
        result = self._provider.request_change(
            tenant_id=payload.tenant_id,
            order_id=order_id,
            customer_id=payload.customer_id,
            change_type=payload.change_type,
            reason=payload.reason,
            new_address=payload.new_address,
        )
        return result

    def create_investigation(
        self, payload: MissingOrderInvestigationRequest
    ) -> MissingOrderInvestigation:
        investigation = MissingOrderInvestigation(
            id=uuid.uuid4().hex,
            tenant_id=payload.tenant_id,
            customer_id=payload.customer_id,
            order_reference=payload.order_reference,
            description=payload.description,
            created_at=self._now(),
        )
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO missing_order_investigations (
                    id, tenant_id, customer_id, order_reference, description,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    investigation.id,
                    investigation.tenant_id,
                    investigation.customer_id,
                    investigation.order_reference,
                    investigation.description,
                    investigation.status,
                    investigation.created_at,
                ),
            )
        return investigation

    def list_investigations(
        self, *, tenant_id: str, customer_id: str | None = None
    ) -> list[MissingOrderInvestigation]:
        with self._connect() as connection:
            if customer_id is None:
                rows = connection.execute(
                    """
                    SELECT * FROM missing_order_investigations
                    WHERE tenant_id = ?
                    ORDER BY created_at DESC
                    """,
                    (tenant_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM missing_order_investigations
                    WHERE tenant_id = ? AND customer_id = ?
                    ORDER BY created_at DESC
                    """,
                    (tenant_id, customer_id),
                ).fetchall()
        return [
            MissingOrderInvestigation.model_validate(dict(row)) for row in rows
        ]

    @staticmethod
    def verify_webhook_signature(
        body: bytes, signature: str | None, secret: str | None
    ) -> bool:
        if not secret or not signature:
            return False
        expected = "sha256=" + hmac.new(
            secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        return hmac.compare_digest(expected, signature)

    def notify_delayed_delivery(
        self, event: DelayedDeliveryEvent
    ) -> DelayedDeliveryNotification:
        if self._provider is None:
            raise OrderIntegrationUnavailable(
                "Order verification is unavailable because no order provider is configured."
            )
        if self._notifier is None:
            raise OrderIntegrationUnavailable(
                "Delayed-delivery notifications are unavailable because no notifier is configured."
            )
        order = self._provider.get_order(
            tenant_id=event.tenant_id,
            order_id=event.order_id,
            customer_id=event.customer_id,
        )
        if order is None:
            raise LookupError("Order not found for this customer.")
        if not order.is_delayed:
            raise ValueError("The order provider has not confirmed a delivery delay.")

        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                """
                SELECT status FROM delayed_delivery_events
                WHERE tenant_id = ? AND event_id = ?
                """,
                (event.tenant_id, event.event_id),
            ).fetchone()
            if existing is not None and existing["status"] in {"sent", "processing"}:
                return DelayedDeliveryNotification(
                    event_id=event.event_id,
                    status="already_processed",
                )
            connection.execute(
                """
                INSERT INTO delayed_delivery_events (
                    tenant_id, event_id, status, updated_at
                ) VALUES (?, ?, 'processing', ?)
                ON CONFLICT (tenant_id, event_id) DO UPDATE SET
                    status = 'processing', updated_at = excluded.updated_at
                """,
                (event.tenant_id, event.event_id, self._now()),
            )

        idempotency_key = f"{event.tenant_id}:{event.event_id}"
        try:
            self._notifier.send_delayed_delivery(
                tenant_id=event.tenant_id,
                customer_id=event.customer_id,
                order=order,
                previous_estimated_delivery_at=event.previous_estimated_delivery_at,
                idempotency_key=idempotency_key,
            )
        except Exception:
            with self._connect() as connection:
                connection.execute(
                    """
                    UPDATE delayed_delivery_events
                    SET status = 'failed', updated_at = ?
                    WHERE tenant_id = ? AND event_id = ?
                    """,
                    (self._now(), event.tenant_id, event.event_id),
                )
            raise

        with self._connect() as connection:
            connection.execute(
                """
                UPDATE delayed_delivery_events
                SET status = 'sent', updated_at = ?
                WHERE tenant_id = ? AND event_id = ?
                """,
                (self._now(), event.tenant_id, event.event_id),
            )
        return DelayedDeliveryNotification(
            event_id=event.event_id,
            status="sent",
        )

