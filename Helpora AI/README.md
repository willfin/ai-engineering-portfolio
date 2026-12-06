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
- `GET /returns/policy?tenant_id=...` reads a tenant's return/refund policy;
  `PUT /returns/policy` configures the return window, supported requests, and
  evidence rules. Human approval remains mandatory.
- `POST /returns/eligibility` checks a return, refund, or replacement request
  against provider-confirmed order facts and the tenant policy.
- `POST /returns/requests` records an eligible request; list and detail routes
  are available at `/returns/requests`.
- `POST /returns/requests/{request_id}/evidence?tenant_id=...` attaches evidence
  references for requests awaiting evidence.
- `POST /returns/requests/{request_id}/decision?tenant_id=...` records a
  human approve/reject decision. Approval submits the action to the provider.
- `GET /refunds/{order_id}/status?tenant_id=...&customer_id=...` returns the
  provider-confirmed refund status.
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
- `GET /experience/policy?tenant_id=...` and `PUT /experience/policy` read and
  configure tenant VIP tiers.
- `PUT /experience/customers/{customer_id}` and
  `GET /experience/customers/{customer_id}?tenant_id=...` manage customer
  personalization, trusted VIP attributes, contact details, and channel opt-in.
- `GET /experience/complaints?tenant_id=...` lists complaint/frustration cases;
  `PATCH /experience/complaints/{complaint_id}?tenant_id=...` updates status.
- `POST /experience/follow-ups` schedules an email or WhatsApp follow-up only
  when the customer profile has the contact and opted in to that channel.
  `GET /experience/follow-ups?tenant_id=...` lists scheduled/delivery states.
- `POST /experience/follow-ups/dispatch-due` dispatches due follow-ups. A
  scheduler must provide `X-Helpora-Scheduler-Token`, matching
  `HELPORA_SCHEDULER_TOKEN`.
- `POST /tickets/{ticket_id}/resolve?tenant_id=...` resolves a ticket.
- `POST /experience/tickets/{ticket_id}/surveys?tenant_id=...` issues a
  one-time response token for a resolved ticket; clients can display or deliver
  the survey invitation. `POST /experience/surveys/{survey_id}/responses`
  accepts a 1-5 rating using that token.
- `GET /experience/surveys?tenant_id=...` lists survey outcomes without
  exposing response tokens.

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

## Customer experience management

Customer profiles and experience policies are tenant-scoped in SQLite. VIP is
derived only from the trusted `is_vip` profile field or a configured matching
customer tier; it is not inferred by the AI. Only a customer's first name and
preferred language are passed to the response model for personalization, not
VIP status or arbitrary profile attributes. Ticket sentiment and
`frustration_detected` are saved for agent review; complaint-category or
frustration signals create an open complaint case linked to the ticket.

Follow-up dispatch is designed to be called periodically by a scheduler.
Consent and channel contact are checked both when scheduling and immediately
before delivery. The notifier must honor the supplied idempotency key.
Satisfaction surveys are issued only for resolved tickets; the response token
is returned once and only its hash is stored. The client or a configured
messaging integration is responsible for delivering the invitation.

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

Returns/refunds/replacements use a separate `ReturnProvider` protocol in
`src/helpora/returns.py`. Implement provider-backed customer/order lookup,
refund-status retrieval, and approved-request submission, then inject it when
creating the app. A default tenant policy allows requests within 30 days of a
provider-confirmed delivery; configure a tenant-specific policy as needed.
Damaged and wrong-item requests require evidence references by default. All
actions require a recorded human approval before provider submission; an
approval rechecks current eligibility. Provider submission must honor the
tenant/request idempotency key and return only confirmed states. Damage photos
or evidence files themselves are not uploaded or stored by this service;
evidence references must point to a separately secured storage system.

Example return request:

```json
{
  "tenant_id": "tenant-a",
  "customer_id": "customer-123",
  "order_id": "ORDER-123",
  "request_type": "replacement",
  "reason": "damaged",
  "details": "The item arrived cracked.",
  "evidence_references": []
}
```

The request remains `pending_evidence` until evidence references are attached,
then `pending_approval` until an authorized agent approves or rejects it. A
provider submission is only reported as `submitted` or `completed` when the
provider confirms that result. The current approval route expects an
`approver_id` but does not authenticate it; protect it behind staff
authentication and authorization before production.

## Important deployment notes

This is a functional application slice, not a production-ready public service.
Tenant IDs and profile/consent fields are accepted as request data for local
integration and **are not authentication or proof of customer consent**. Before
deployment, derive tenant identity and customer identity from verified
principals, enforce authorization on every route, and source VIP/consent facts
from a trusted CRM or authenticated flow. The follow-up scheduler token is a
service credential, not a replacement for staff/customer authentication.
Document ingestion currently accepts plain
text; connectors for file formats and external knowledge systems remain future
work. The agent console and handoff transport, channel webhooks, and
integration-backed order actions still need provider-specific implementations;
the service does not claim to verify order facts or complete business actions
without those providers.

## Tests

```powershell
python -m pytest
```
