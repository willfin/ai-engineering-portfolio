from pathlib import Path

from fastapi.testclient import TestClient

from helpora.main import create_app
from helpora.knowledge import KnowledgeBase
from helpora.repository import TicketRepository
from helpora.schemas import (
    KnowledgeCitation,
    KnowledgeDocumentRequest,
    KnowledgePassage,
    TicketAnalysis,
)


class FakeEmbeddings:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)

    @staticmethod
    def _vector(text: str) -> list[float]:
        lowered = text.lower()
        return [
            float(any(term in lowered for term in ("refund", "money back", "return"))),
            float(any(term in lowered for term in ("shipping", "delivery", "shipment"))),
        ]


class FailingEmbeddings:
    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        raise RuntimeError("provider unavailable")

    def embed_query(self, text: str) -> list[float]:
        raise RuntimeError("provider unavailable")


class FakeAnalyzer:
    def __init__(self) -> None:
        self.conversations: list[list[dict[str, str]]] = []
        self.knowledge_contexts: list[list[KnowledgePassage]] = []
        self.customer_contexts: list[dict[str, str]] = []

    def analyze(
        self,
        conversation: list[dict[str, str]],
        knowledge_context: list[KnowledgePassage] | None = None,
        customer_context: dict[str, str] | None = None,
    ) -> TicketAnalysis:
        self.conversations.append(conversation)
        context = knowledge_context or []
        self.knowledge_contexts.append(context)
        self.customer_contexts.append(customer_context or {})
        customer_messages = [
            message["content"]
            for message in conversation
            if message["role"] == "customer"
        ]
        citations = [
            KnowledgeCitation(
                document_id=context[0].document_id,
                title=context[0].title,
                source_uri=context[0].source_uri,
                snippet=context[0].snippet,
            )
        ] if context else []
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
            citations=citations,
            frustration_detected=any(
                term in " ".join(customer_messages).lower()
                for term in ("frustrated", "angry", "unacceptable")
            ),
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

    def low_confidence(
        conversation: list[dict[str, str]],
        knowledge_context: list[KnowledgePassage] | None = None,
        customer_context: dict[str, str] | None = None,
    ) -> TicketAnalysis:
        result = original_analyze(conversation, knowledge_context, customer_context)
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


def test_knowledge_documents_are_tenant_scoped_and_cited_in_tickets(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "tickets.db"
    repository = TicketRepository(database_path)
    analyzer = FakeAnalyzer()
    app = create_app(
        repository=repository,
        analyzer=analyzer,
        knowledge_base=KnowledgeBase(database_path),
    )
    client = TestClient(app)
    created_document = client.post(
        "/knowledge/documents",
        json={
            "tenant_id": "tenant-a",
            "title": "Shipping FAQ",
            "content": "Standard shipping usually takes three to five business days.",
            "source_uri": "https://docs.example.test/shipping",
            "locale": "en",
            "product": "standard",
        },
    )

    assert created_document.status_code == 201
    assert created_document.json()["status"] == "indexed"
    search = client.get(
        "/knowledge/search",
        params={
            "tenant_id": "tenant-a",
            "query": "shipping time",
            "locale": "en",
            "product": "standard",
        },
    )
    assert search.status_code == 200
    assert search.json()["retrieval_mode"] == "lexical"
    assert search.json()["results"][0]["document_id"] == created_document.json()["id"]

    hidden = client.get(
        "/knowledge/search",
        params={"tenant_id": "tenant-b", "query": "shipping time"},
    )
    assert hidden.json()["results"] == []

    ticket = client.post(
        "/tickets",
        json={
            "tenant_id": "tenant-a",
            "channel": "web",
            "message": "How long does shipping take?",
            "locale": "en",
            "product": "standard",
        },
    )
    assert ticket.status_code == 201
    assert analyzer.knowledge_contexts[-1][0].document_id == created_document.json()["id"]
    assert ticket.json()["citations"][0]["title"] == "Shipping FAQ"


def test_hybrid_search_reranks_semantic_and_keyword_results(
    tmp_path: Path,
) -> None:
    knowledge = KnowledgeBase(
        tmp_path / "knowledge.db",
        embeddings=FakeEmbeddings(),
    )
    knowledge.create_document(
        KnowledgeDocumentRequest(
            tenant_id="tenant-a",
            title="Refund policy",
            content="Refunds are returned to the original payment method.",
        )
    )

    results, retrieval_mode = knowledge.search(
        tenant_id="tenant-a",
        query="refunds process",
    )

    assert retrieval_mode == "hybrid"
    assert results[0].title == "Refund policy"


def test_stale_knowledge_is_excluded_from_customer_retrieval(
    tmp_path: Path,
) -> None:
    knowledge = KnowledgeBase(tmp_path / "knowledge.db")
    document = knowledge.create_document(
        KnowledgeDocumentRequest(
            tenant_id="tenant-a",
            title="Old returns policy",
            content="Returns are accepted within thirty days.",
            source_updated_at="2020-01-01T00:00:00+00:00",
            freshness_days=30,
        )
    )

    fresh_results, _ = knowledge.search(
        tenant_id="tenant-a",
        query="returns policy",
    )
    admin_results, _ = knowledge.search(
        tenant_id="tenant-a",
        query="returns policy",
        include_stale=True,
    )

    assert document["is_stale"] is True
    assert fresh_results == []
    assert admin_results[0].is_stale is True


def test_knowledge_document_update_and_delete_refresh_search_index(
    tmp_path: Path,
) -> None:
    knowledge = KnowledgeBase(tmp_path / "knowledge.db")
    document = knowledge.create_document(
        KnowledgeDocumentRequest(
            tenant_id="tenant-a",
            title="Shipping FAQ",
            content="Shipping takes five days.",
        )
    )
    updated = knowledge.update_document(
        "tenant-a",
        document["id"],
        KnowledgeDocumentRequest(
            tenant_id="tenant-a",
            title="Updated Shipping FAQ",
            content="Express delivery takes one day.",
        ),
    )

    assert updated is not None
    assert updated["title"] == "Updated Shipping FAQ"
    assert knowledge.search(tenant_id="tenant-a", query="shipping five")[0] == []
    assert knowledge.search(tenant_id="tenant-a", query="express delivery")[0][0].title == (
        "Updated Shipping FAQ"
    )
    assert knowledge.delete_document("tenant-b", document["id"]) is False
    assert knowledge.delete_document("tenant-a", document["id"]) is True
    assert knowledge.search(tenant_id="tenant-a", query="express delivery")[0] == []


def test_embedding_failure_is_reported_and_document_status_is_visible(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "tickets.db"
    repository = TicketRepository(database_path)
    knowledge = KnowledgeBase(database_path, embeddings=FailingEmbeddings())
    app = create_app(repository=repository, knowledge_base=knowledge)
    client = TestClient(app)

    response = client.post(
        "/knowledge/documents",
        json={
            "tenant_id": "tenant-a",
            "title": "Shipping FAQ",
            "content": "Shipping times vary by destination.",
        },
    )

    assert response.status_code == 503
    document = client.get(
        "/knowledge/documents",
        params={"tenant_id": "tenant-a"},
    ).json()["items"][0]
    assert document["status"] == "failed"
    assert "embedding provider" in document["ingestion_error"]
