# HelporaAI customer query and ticket management

This starter service implements ticket intake and follow-up with a LangGraph
workflow. It classifies customer intent/category, recommends priority, detects
language and sentiment, summarizes the conversation, and generates a reply.
Follow-up messages are analyzed with the stored conversation context. Low
confidence results are marked for human escalation.

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
```

Configure a LangChain model using its provider-qualified model name and the
provider's credentials. For example, with OpenAI:

```powershell
$env:HELPORA_CHAT_MODEL = "openai:gpt-4o-mini"
$env:OPENAI_API_KEY = "your-key"
$env:HELPORA_DB_PATH = "helpora.db"
uvicorn helpora.main:app --app-dir src --reload
```

The model is deliberately not silently stubbed. Without `HELPORA_CHAT_MODEL`,
the API starts but ticket processing returns `503 Service Unavailable`.

## API

- `POST /tickets` creates and analyzes a ticket.
- `GET /tickets?tenant_id=...` lists a tenant's tickets.
- `GET /tickets/{ticket_id}?tenant_id=...` retrieves a ticket and its messages.
- `POST /tickets/{ticket_id}/messages` adds a customer follow-up and re-analyzes
  the conversation.
- `GET /health` checks service availability.

Ticket creation payload:

```json
{
  "tenant_id": "tenant-a",
  "customer_id": "customer-123",
  "channel": "email",
  "message": "Where is my order?"
}
```

## Important deployment notes

This is a functional application slice, not a production-ready public service.
Tenant IDs are accepted as request data for local integration and **are not
authentication**. Before deployment, derive tenant identity from a verified
authenticated principal and enforce authorization on every route. The knowledge
base/RAG integration, agent console and handoff transport, channel webhooks,
and integration-backed order actions are separate implementation work; this
service does not claim to verify order facts or complete business actions.

## Tests

```powershell
python -m pytest
```
