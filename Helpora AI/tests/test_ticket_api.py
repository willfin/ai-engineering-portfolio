from pathlib import Path

from fastapi.testclient import TestClient

from helpora.main import create_app
from helpora.repository import TicketRepository
from helpora.schemas import TicketAnalysis


class FakeAnalyzer:
    def __init__(self) -> None:
        self.conversations: list[list[dict[str, str]]] = []

    def analyze(self, conversation: list[dict[str, str]]) -> TicketAnalysis:
        self.conversations.append(conversation)
        customer_messages = [
            message["content"]
            for message in conversation
            if message["role"] == "customer"
        ]
        return TicketAnalysis(
            intent="check order status",
            category="order_status",
            priority="high",
            language="en",
            sentiment="neutral",
            confidence=0.9,
            requires_human=False,
            missing_information=[],
            summary=f"Customer asks about: {customer_messages[-1]}",
            reply="Please share your order number so I can check.",
        )


def make_client(tmp_path: Path) -> tuple[TestClient, FakeAnalyzer]:
    analyzer = FakeAnalyzer()
    app = create_app(
        repository=TicketRepository(tmp_path / "tickets.db"),
        analyzer=analyzer,
    )
    return TestClient(app), analyzer


def test_create_ticket_classifies_and_replies(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path)

    response = client.post(
        "/tickets",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-7",
            "channel": "email",
            "message": "Where is my order?",
        },
    )

    assert response.status_code == 201
    ticket = response.json()
    assert ticket["category"] == "order_status"
    assert ticket["priority"] == "high"
    assert ticket["status"] == "open"
    assert ticket["summary"] == "Customer asks about: Where is my order?"
    assert [message["sender"] for message in ticket["messages"]] == [
        "customer",
        "assistant",
    ]


def test_follow_up_uses_ticket_context_and_is_tenant_scoped(
    tmp_path: Path,
) -> None:
    client, analyzer = make_client(tmp_path)
    created = client.post(
        "/tickets",
        json={
            "tenant_id": "tenant-a",
            "channel": "web",
            "message": "I need help with an order.",
        },
    ).json()

    update = client.post(
        f"/tickets/{created['id']}/messages",
        json={"tenant_id": "tenant-a", "message": "The number is 12345."},
    )

    assert update.status_code == 200
    assert len(analyzer.conversations[-1]) == 3
    assert analyzer.conversations[-1][-1]["content"] == "The number is 12345."
    assert update.json()["summary"].endswith("The number is 12345.")

    hidden = client.get(
        f"/tickets/{created['id']}",
        params={"tenant_id": "tenant-b"},
    )
    assert hidden.status_code == 404


def test_low_confidence_ticket_is_escalated(tmp_path: Path) -> None:
    client, analyzer = make_client(tmp_path)
    original_analyze = analyzer.analyze

    def low_confidence(conversation: list[dict[str, str]]) -> TicketAnalysis:
        result = original_analyze(conversation)
        return result.model_copy(update={"confidence": 0.2})

    analyzer.analyze = low_confidence  # type: ignore[method-assign]
    response = client.post(
        "/tickets",
        json={
            "tenant_id": "tenant-a",
            "channel": "web",
            "message": "I need help with something unusual.",
        },
    )

    assert response.status_code == 201
    assert response.json()["requires_human"] is True
    assert response.json()["status"] == "escalated"


def test_unconfigured_model_returns_service_unavailable(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv("HELPORA_CHAT_MODEL", raising=False)
    app = create_app(repository=TicketRepository(tmp_path / "tickets.db"))
    response = TestClient(app).post(
        "/tickets",
        json={
            "tenant_id": "tenant-a",
            "channel": "web",
            "message": "Hello",
        },
    )

    assert response.status_code == 503
