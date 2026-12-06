from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from helpora.experience import ExperienceService
from helpora.main import create_app
from helpora.repository import TicketRepository
from helpora.schemas import TicketAnalysis


class FakeAnalyzer:
    def __init__(self) -> None:
        self.customer_contexts: list[dict[str, str]] = []

    def analyze(
        self,
        conversation: list[dict[str, str]],
        knowledge_context=None,
        customer_context: dict[str, str] | None = None,
    ) -> TicketAnalysis:
        self.customer_contexts.append(customer_context or {})
        latest_customer_message = next(
            item["content"]
            for item in reversed(conversation)
            if item["role"] == "customer"
        )
        return TicketAnalysis(
            intent="customer support",
            category="complaint" if "complaint" in latest_customer_message.lower() else "other",
            priority="normal",
            language="en",
            sentiment="frustrated"
            if any(
                term in latest_customer_message.lower()
                for term in ("frustrated", "angry", "unacceptable")
            )
            else "neutral",
            confidence=0.9,
            requires_human=False,
            missing_information=[],
            summary=f"Customer message: {latest_customer_message}",
            reply="I understand. How can I help?",
            frustration_detected=any(
                term in latest_customer_message.lower()
                for term in ("frustrated", "angry", "unacceptable")
            ),
        )


class FakeFollowUpNotifier:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    def send_follow_up(
        self,
        *,
        tenant_id: str,
        customer_id: str,
        channel: str,
        recipient: str,
        message: str,
        idempotency_key: str,
    ) -> None:
        self.sent.append(
            {
                "tenant_id": tenant_id,
                "customer_id": customer_id,
                "channel": channel,
                "recipient": recipient,
                "message": message,
                "idempotency_key": idempotency_key,
            }
        )


def make_client(
    tmp_path: Path,
    *,
    analyzer: FakeAnalyzer | None = None,
    notifier: FakeFollowUpNotifier | None = None,
) -> TestClient:
    repository = TicketRepository(tmp_path / "experience.db")
    experience = ExperienceService(
        repository.database_path,
        notifier=notifier,
    )
    return TestClient(
        create_app(
            repository=repository,
            analyzer=analyzer,
            experience_service=experience,
        )
    )


def create_ticket(
    client: TestClient,
    *,
    tenant_id: str = "tenant-a",
    customer_id: str | None = "customer-1",
    message: str = "Can you help me?",
) -> dict:
    return client.post(
        "/tickets",
        json={
            "tenant_id": tenant_id,
            "customer_id": customer_id,
            "channel": "web",
            "message": message,
        },
    ).json()


def test_vip_uses_tenant_profile_rules_and_personalizes_with_approved_context(
    tmp_path: Path,
) -> None:
    analyzer = FakeAnalyzer()
    client = make_client(tmp_path, analyzer=analyzer)
    policy = client.put(
        "/experience/policy",
        json={"tenant_id": "tenant-a", "vip_tiers": ["gold", "platinum"]},
    )
    profile = client.put(
        "/experience/customers/customer-1",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "first_name": "Ari",
            "preferred_language": "fr",
            "tier": "Gold",
            "attributes": {"loyalty_years": 5},
        },
    )

    ticket = create_ticket(client)

    assert policy.status_code == 200
    assert profile.status_code == 200
    assert profile.json()["is_vip"] is True
    assert ticket["vip_customer"] is True
    assert analyzer.customer_contexts[-1] == {
        "first_name": "Ari",
        "preferred_language": "fr",
    }


def test_frustration_is_recorded_as_a_complaint_case(
    tmp_path: Path,
) -> None:
    client = make_client(tmp_path, analyzer=FakeAnalyzer())

    ticket = create_ticket(
        client,
        message="I'm frustrated and this is unacceptable.",
    )
    complaints = client.get(
        "/experience/complaints",
        params={"tenant_id": "tenant-a"},
    )

    assert ticket["frustration_detected"] is True
    assert complaints.status_code == 200
    assert len(complaints.json()) == 1
    assert complaints.json()[0]["classification"] == "frustration"
    complaint_id = complaints.json()[0]["id"]
    updated = client.patch(
        f"/experience/complaints/{complaint_id}?tenant_id=tenant-a",
        json={"status": "in_review"},
    )
    assert updated.json()["status"] == "in_review"


def test_follow_up_requires_consent_and_dispatch_rechecks_it(
    tmp_path: Path, monkeypatch
) -> None:
    notifier = FakeFollowUpNotifier()
    client = make_client(tmp_path, notifier=notifier)
    no_consent = client.post(
        "/experience/follow-ups",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "channel": "email",
            "message": "Checking in.",
            "scheduled_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    assert no_consent.status_code == 404

    client.put(
        "/experience/customers/customer-1",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "email": "customer@example.test",
            "email_opt_in": True,
        },
    )
    scheduled = client.post(
        "/experience/follow-ups",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "channel": "email",
            "message": "Checking in.",
            "scheduled_at": (
                datetime.now(timezone.utc) - timedelta(minutes=1)
            ).isoformat(),
        },
    )
    assert scheduled.status_code == 201

    client.put(
        "/experience/customers/customer-1",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "email": "customer@example.test",
            "email_opt_in": False,
        },
    )
    unauthorized = client.post("/experience/follow-ups/dispatch-due")
    assert unauthorized.status_code == 503

    monkeypatch.setenv("HELPORA_SCHEDULER_TOKEN", "test-scheduler-secret")
    dispatch = client.post(
        "/experience/follow-ups/dispatch-due",
        headers={"X-Helpora-Scheduler-Token": "test-scheduler-secret"},
    )
    follow_up = client.get(
        "/experience/follow-ups",
        params={"tenant_id": "tenant-a"},
    ).json()[0]

    assert dispatch.status_code == 200
    assert dispatch.json()["skipped_no_consent"] == 1
    assert notifier.sent == []
    assert follow_up["status"] == "skipped_no_consent"


def test_follow_up_dispatch_sends_once_and_uses_idempotency_key(
    tmp_path: Path, monkeypatch
) -> None:
    notifier = FakeFollowUpNotifier()
    client = make_client(tmp_path, notifier=notifier)
    client.put(
        "/experience/customers/customer-1",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "email": "customer@example.test",
            "email_opt_in": True,
        },
    )
    scheduled = client.post(
        "/experience/follow-ups",
        json={
            "tenant_id": "tenant-a",
            "customer_id": "customer-1",
            "channel": "email",
            "message": "Checking in.",
            "scheduled_at": (
                datetime.now(timezone.utc) - timedelta(minutes=1)
            ).isoformat(),
        },
    ).json()
    monkeypatch.setenv("HELPORA_SCHEDULER_TOKEN", "test-scheduler-secret")
    headers = {"X-Helpora-Scheduler-Token": "test-scheduler-secret"}

    first = client.post("/experience/follow-ups/dispatch-due", headers=headers)
    second = client.post("/experience/follow-ups/dispatch-due", headers=headers)

    assert first.json()["sent"] == 1
    assert second.json()["processed"] == 0
    assert len(notifier.sent) == 1
    assert notifier.sent[0]["idempotency_key"] == (
        f"tenant-a:{scheduled['id']}"
    )


def test_surveys_are_issued_only_for_resolved_tickets_and_capture_rating(
    tmp_path: Path,
) -> None:
    client = make_client(tmp_path, analyzer=FakeAnalyzer())
    ticket = create_ticket(client)

    not_resolved = client.post(
        f"/experience/tickets/{ticket['id']}/surveys?tenant_id=tenant-a"
    )
    assert not_resolved.status_code == 409

    resolved = client.post(
        f"/tickets/{ticket['id']}/resolve?tenant_id=tenant-a"
    )
    issued = client.post(
        f"/experience/tickets/{ticket['id']}/surveys?tenant_id=tenant-a"
    )
    duplicate = client.post(
        f"/experience/tickets/{ticket['id']}/surveys?tenant_id=tenant-a"
    )

    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert issued.status_code == 201
    assert duplicate.status_code == 409
    survey = issued.json()
    response = client.post(
        f"/experience/surveys/{survey['id']}/responses",
        json={
            "response_token": survey["response_token"],
            "rating": 5,
            "comment": "Quick and helpful.",
        },
    )

    assert response.status_code == 200
    assert response.json()["status"] == "responded"
    assert response.json()["rating"] == 5
    assert "response_token_hash" not in response.json()

