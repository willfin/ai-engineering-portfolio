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
$env:HELPORA_EMBEDDING_MODEL = "openai:text-embedding-3-small"
$env:OPENAI_API_KEY = "your-key"
$env:HELPORA_DB_PATH = "helpora.db"
uvicorn helpora.main:app --app-dir src --reload
```

The model is deliberately not silently stubbed. Without `HELPORA_CHAT_MODEL`,
the API starts but ticket processing returns `503 Service Unavailable`.
Without `HELPORA_EMBEDDING_MODEL`, the knowledge base still supports keyword
search; configuring an embedding model enables semantic and hybrid retrieval.
SQLite FTS5 performs keyword search, and hybrid results are reranked with
reciprocal-rank fusion.

## API

- `POST /tickets` creates and analyzes a ticket.
- `GET /tickets?tenant_id=...` lists a tenant's tickets.
- `GET /tickets/{ticket_id}?tenant_id=...` retrieves a ticket and its messages.
- `POST /tickets/{ticket_id}/messages` adds a customer follow-up and re-analyzes
  the conversation.
- `GET /health` checks service availability.
- `GET /orders/{order_id}?tenant_id=...&customer_id=...` retrieves order,
  shipment, tracking, and provider-supplied delivery-estimate information.
- `POST /orders/{order_id}/change-requests` submits a cancellation or shipping
  address change to the configured provider for its eligibility and approval
  workflow.
- `POST /order-investigations` records a missing-order investigation in the
  HelporaAI database; `GET /order-investigations?tenant_id=...` lists a
  tenant's investigations (optionally filter by `customer_id`).
- `POST /integrations/orders/delayed-delivery` accepts signed delayed-delivery
  events, verifies the current order status with the provider, and notifies the
  configured notifier once per tenant/event ID.
- `POST /knowledge/documents` creates and indexes a tenant-scoped text document.
- `GET /knowledge/documents?tenant_id=...` lists document status and freshness.
- `GET /knowledge/documents/{document_id}?tenant_id=...` retrieves document
  metadata.
- `PUT /knowledge/documents/{document_id}` updates and reindexes a document.
- `DELETE /knowledge/documents/{document_id}?tenant_id=...` removes a document
  and its search index.
- `GET /knowledge/search?tenant_id=...&query=...` searches the tenant's
  knowledge base. Optional `locale`, `product`, and `customer_segment` filters
  allow scoped content; `include_stale` defaults to true for this admin-oriented
  endpoint.

Ticket creation payload:

```json
{
  "tenant_id": "tenant-a",
  "customer_id": "customer-123",
  "channel": "email",
  "message": "Where is my order?"
}
```

Knowledge document payload:

```json
{
  "tenant_id": "tenant-a",
  "title": "Shipping policy",
  "content": "Standard delivery usually takes three to five business days.",
  "source_uri": "https://docs.example.com/shipping",
  "source_updated_at": "2026-12-01T10:00:00+00:00",
  "freshness_days": 180,
  "locale": "en",
  "product": "standard"
}
```

Ticket analysis retrieves current tenant-scoped passages and includes verified
source citations in the ticket response. Stale documents (based on their
`freshness_days`) are visible in document metadata and admin search but excluded
from customer-facing retrieval. Without a configured freshness window, a source
is not automatically considered stale.

## Order integration

The order API is provider-agnostic. Implement the `OrderProvider` protocol in
`src/helpora/orders.py` for your commerce/order system. Its lookup must verify
that the supplied customer is entitled to access that order. Its change-request
method must enforce the connected system's eligibility and return a confirmed
`pending`, `approved`, `completed`, or `unavailable` result; HelporaAI does not
pretend a request succeeded.

Implement `DelayedDeliveryNotifier` to send notifications using your approved
channel. Set `HELPORA_ORDER_WEBHOOK_SECRET` to a secret shared with the event
producer. The webhook requires `X-Helpora-Signature: sha256=<HMAC-SHA256 of the
exact raw request body>`. It independently checks the provider's current order
record before sending and uses a tenant-scoped event ID for deduplication.
Notifier implementations should honor the supplied idempotency key to protect
against retries after an ambiguous provider timeout.

No commerce provider or customer messaging provider is included/configured in
this starter. Order lookup and change requests therefore return `503` until an
`OrderProvider` implementation is injected. Missing-order investigations are
stored locally and need an agent workflow or external helpdesk integration to
be actioned.

## Important deployment notes

This is a functional application slice, not a production-ready public service.
Tenant IDs are accepted as request data for local integration and **are not
authentication**. Before deployment, derive tenant identity and customer
identity from verified principals, and enforce authorization on every route,
especially knowledge document administration and order lookups. Document ingestion currently accepts plain
text; connectors for file formats and external knowledge systems remain future
work. The agent console and handoff transport, channel webhooks, and
integration-backed order actions are also separate implementation work; this
service does not claim to verify order facts or complete business actions.

## Tests

```powershell
python -m pytest
```
