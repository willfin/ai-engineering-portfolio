import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from helpora.schemas import TicketAnalysis


class TicketRepository:
    def __init__(self, database_path: str | Path) -> None:
        self._database_path = str(database_path)
        if self._database_path != ":memory:":
            Path(self._database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @property
    def database_path(self) -> str:
        return self._database_path

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self._database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS tickets (
                    id TEXT PRIMARY KEY,
                    tenant_id TEXT NOT NULL,
                    customer_id TEXT,
                    channel TEXT NOT NULL,
                    status TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    category TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    language TEXT NOT NULL,
                    sentiment TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    requires_human INTEGER NOT NULL,
                    missing_information TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    citations TEXT NOT NULL DEFAULT '[]',
                    vip_customer INTEGER NOT NULL DEFAULT 0,
                    frustration_detected INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_tickets_tenant_updated
                    ON tickets (tenant_id, updated_at DESC);
                CREATE TABLE IF NOT EXISTS ticket_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ticket_id TEXT NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
                    sender TEXT NOT NULL CHECK (sender IN ('customer', 'assistant')),
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            ticket_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(tickets)")
            }
            if "citations" not in ticket_columns:
                connection.execute(
                    "ALTER TABLE tickets ADD COLUMN citations TEXT NOT NULL DEFAULT '[]'"
                )
            if "vip_customer" not in ticket_columns:
                connection.execute(
                    "ALTER TABLE tickets ADD COLUMN vip_customer INTEGER NOT NULL DEFAULT 0"
                )
            if "frustration_detected" not in ticket_columns:
                connection.execute(
                    "ALTER TABLE tickets ADD COLUMN frustration_detected INTEGER NOT NULL DEFAULT 0"
                )

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _analysis_values(analysis: TicketAnalysis) -> tuple[Any, ...]:
        return (
            analysis.intent,
            analysis.category,
            analysis.priority,
            analysis.language,
            analysis.sentiment,
            analysis.confidence,
            int(analysis.requires_human),
            json.dumps(analysis.missing_information, ensure_ascii=False),
            analysis.summary,
            json.dumps(
                [citation.model_dump() for citation in analysis.citations],
                ensure_ascii=False,
            ),
            int(analysis.frustration_detected),
            "escalated" if analysis.requires_human else "open",
        )

    def create_ticket(
        self,
        *,
        tenant_id: str,
        customer_id: str | None,
        channel: str,
        customer_message: str,
        analysis: TicketAnalysis,
        vip_customer: bool = False,
    ) -> dict[str, Any]:
        ticket_id = uuid.uuid4().hex
        now = self._now()
        values = self._analysis_values(analysis)
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tickets (
                    id, tenant_id, customer_id, channel, status, intent, category,
                    priority, language, sentiment, confidence, requires_human,
                    missing_information, summary, citations, vip_customer,
                    frustration_detected, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket_id,
                    tenant_id,
                    customer_id,
                    channel,
                    values[11],
                    *values[:10],
                    int(vip_customer),
                    values[10],
                    now,
                    now,
                ),
            )
            self._insert_message(connection, ticket_id, "customer", customer_message)
            self._insert_message(connection, ticket_id, "assistant", analysis.reply)
        return self.get_ticket(tenant_id, ticket_id)

    def append_turn(
        self,
        *,
        tenant_id: str,
        ticket_id: str,
        customer_message: str,
        analysis: TicketAnalysis,
        vip_customer: bool = False,
    ) -> dict[str, Any] | None:
        now = self._now()
        values = self._analysis_values(analysis)
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE tickets
                SET status = ?, intent = ?, category = ?, priority = ?, language = ?,
                    sentiment = ?, confidence = ?, requires_human = ?,
                    missing_information = ?, summary = ?, citations = ?,
                    vip_customer = ?, frustration_detected = ?, updated_at = ?
                WHERE tenant_id = ? AND id = ?
                """,
                (
                    values[11],
                    *values[:10],
                    int(vip_customer),
                    values[10],
                    now,
                    tenant_id,
                    ticket_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            self._insert_message(connection, ticket_id, "customer", customer_message)
            self._insert_message(connection, ticket_id, "assistant", analysis.reply)
        return self.get_ticket(tenant_id, ticket_id)

    @staticmethod
    def _insert_message(
        connection: sqlite3.Connection,
        ticket_id: str,
        sender: str,
        content: str,
    ) -> None:
        connection.execute(
            """
            INSERT INTO ticket_messages (ticket_id, sender, content, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (ticket_id, sender, content, TicketRepository._now()),
        )

    @staticmethod
    def _serialize_ticket(
        ticket: sqlite3.Row, messages: list[sqlite3.Row] | None = None
    ) -> dict[str, Any]:
        result = dict(ticket)
        result["requires_human"] = bool(result["requires_human"])
        result["vip_customer"] = bool(result["vip_customer"])
        result["frustration_detected"] = bool(result["frustration_detected"])
        result["missing_information"] = json.loads(result["missing_information"])
        result["citations"] = json.loads(result["citations"])
        if messages is not None:
            result["messages"] = [dict(message) for message in messages]
        return result

    def get_ticket(self, tenant_id: str, ticket_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            ticket = connection.execute(
                "SELECT * FROM tickets WHERE tenant_id = ? AND id = ?",
                (tenant_id, ticket_id),
            ).fetchone()
            if ticket is None:
                return None
            messages = connection.execute(
                """
                SELECT id, sender, content, created_at
                FROM ticket_messages
                WHERE ticket_id = ?
                ORDER BY id
                """,
                (ticket_id,),
            ).fetchall()
        return self._serialize_ticket(ticket, messages)

    def list_tickets(
        self, tenant_id: str, *, limit: int, offset: int
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            tickets = connection.execute(
                """
                SELECT * FROM tickets
                WHERE tenant_id = ?
                ORDER BY updated_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (tenant_id, limit, offset),
            ).fetchall()
        return [self._serialize_ticket(ticket) for ticket in tickets]

    def resolve_ticket(self, tenant_id: str, ticket_id: str) -> bool:
        with self._connect() as connection:
            cursor = connection.execute(
                """
                UPDATE tickets SET status = 'resolved', updated_at = ?
                WHERE tenant_id = ? AND id = ? AND status != 'resolved'
                """,
                (self._now(), tenant_id, ticket_id),
            )
        return cursor.rowcount > 0
