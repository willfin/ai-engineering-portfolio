# Product Requirements Document: HelporaAI

**Status:** Draft  
**Version:** 1.0  
**Date:** December 4, 2026  
**Product:** HelporaAI

## 1. Product summary

HelporaAI is a multi-tenant customer-support automation platform for businesses that handle customer questions, orders, returns, and complaints across digital channels. It combines conversational AI, company knowledge retrieval, customer-service workflows, and human-agent collaboration in one system.

The product should resolve routine issues accurately and efficiently, take approved actions through connected business systems, and hand off sensitive or ambiguous cases to a human with the relevant conversation and investigation history intact. Administrators need controls over knowledge, policies, automation, access, and reporting.

## 2. Problem and opportunity

Support teams often work across disconnected channels and systems. Agents repeatedly answer the same questions, manually classify and prioritize tickets, look up order details, and follow inconsistent processes. Customers may wait for responses or need to repeat information when an issue is transferred.

HelporaAI will reduce repetitive work while preserving customer trust and human control. It will ground answers in approved company information, use operational tools only within configured permissions, and make automated decisions and actions reviewable.

## 3. Product vision

Provide customers with fast, relevant, and consistent support, while giving support teams a safe and measurable way to automate routine service and focus human attention where it matters most.

## 4. Goals

1. Resolve common customer questions using approved, current company knowledge.
2. Automate routine order, shipping, return, and refund support where integrations and policies permit.
3. Give agents useful context, summaries, classifications, and response suggestions.
4. Detect urgency, frustration, VIP status, and cases that require a human.
5. Support consistent workflows across email and WhatsApp, with a design that can accommodate additional channels.
6. Provide administrators with controls, audit trails, and analytics across their tenant.
7. Support secure, independent operation for multiple business tenants.

## 5. Non-goals

- Replacing human agents for every support interaction.
- Making unapproved financial, legal, policy, or account decisions autonomously.
- Acting as a system of record for orders, payments, shipping, or customer data.
- Guaranteeing delivery dates, refund outcomes, or policy exceptions when connected systems cannot confirm them.
- Training models on tenant data for use by other tenants.
- Defining a particular language model, vector database, helpdesk, commerce platform, or messaging vendor in this product specification.

## 6. Users and stakeholders

| User | Needs |
|---|---|
| Customer | A clear, timely answer; minimal repetition; transparent escalation when automation cannot help. |
| Support agent | A unified queue, accurate conversation context, suggested replies, and a straightforward handoff from automation. |
| Support lead | Prioritization, escalation controls, service-level visibility, and team performance insights. |
| Tenant administrator | Tenant setup, integrations, knowledge sources, policies, roles, automation rules, and audit history. |
| Business/operations owner | Reduced support effort, visibility into recurring issues, and confidence that actions follow policy. |
| Platform operator | Tenant isolation, service health, safe configuration, and operational observability. |

## 7. Product principles

- **Grounded answers:** Prefer approved, relevant sources; show citations for knowledge-based answers.
- **Safe action:** Check permissions, policy, and required data before taking consequential actions.
- **Human control:** Escalate uncertainty, sensitive requests, policy exceptions, and customer-requested handoffs.
- **Continuity:** Carry the conversation, customer context, and completed investigation steps into human support.
- **Transparency:** Distinguish confirmed facts from estimates, and disclose when an action is pending or requires approval.
- **Tenant isolation:** Keep tenant data, configuration, access, and analytics separated.
- **Measurable automation:** Attribute outcomes and actions to the automation, human agent, or integration involved.

## 8. Scope and functional requirements

Priority definitions: **P0** is required for an initial production release; **P1** is an important follow-on; **P2** is a later enhancement. Priorities assume a safe initial rollout and may be adjusted after discovery.

### 8.1 Customer query and ticket management

| ID | Priority | Requirement |
|---|---|---|
| CX-01 | P0 | Receive customer conversations from configured support channels and associate messages with a conversation and, when available, a customer record. |
| CX-02 | P0 | Generate a response to supported questions using the conversation context and approved knowledge sources. |
| CX-03 | P0 | Classify a ticket by configurable intent/category and retain the classification with confidence or an uncertainty signal. |
| CX-04 | P0 | Detect customer intent and identify missing information needed to proceed. Ask focused follow-up questions rather than guessing. |
| CX-05 | P1 | Recommend or assign ticket priority using configurable factors such as urgency, issue type, sentiment, customer tier, and service-level policy. |
| CX-06 | P1 | Support configured customer languages for detection, response, and handoff; preserve the original message and language metadata. |
| CX-07 | P0 | Use relevant conversation history when responding, while avoiding unsupported assumptions from stale or unrelated context. |
| CX-08 | P0 | Create concise conversation summaries for agents, including issue, customer intent, relevant facts, actions taken, and outstanding steps. |

### 8.2 Knowledge base and retrieval-augmented generation

| ID | Priority | Requirement |
|---|---|---|
| KB-01 | P0 | Allow authorized administrators to add, update, and remove company documents and FAQs from configured knowledge sources. |
| KB-02 | P0 | Retrieve relevant content for FAQs, product information, shipping, returns, refunds, warranties, replacements, and technical documentation. |
| KB-03 | P0 | Ground knowledge answers in retrieved content and provide source citations that an agent or customer can inspect where the channel supports them. |
| KB-04 | P0 | Abstain or ask for clarification when retrieved content is missing, conflicting, stale, or insufficient to support an answer. |
| KB-05 | P1 | Support hybrid retrieval (semantic and keyword search) and reranking to improve relevance for varied customer wording. |
| KB-06 | P1 | Provide administrators with visibility into document status, ingestion errors, and source freshness. |
| KB-07 | P1 | Allow knowledge sources and content to be scoped by tenant and, where configured, product, locale, or customer segment. |

### 8.3 Order and shipment management

| ID | Priority | Requirement |
|---|---|---|
| ORD-01 | P0 | Retrieve order status and shipment tracking details through configured business-system integrations, subject to customer verification and access rules. |
| ORD-02 | P0 | Present estimated delivery information only when supplied by a trusted integration; label estimates as estimates. |
| ORD-03 | P1 | Accept order cancellation and shipping-address change requests, check eligibility, and explain whether the request is completed, pending, or unavailable. |
| ORD-04 | P1 | Gather required information and initiate a missing-order investigation workflow. |
| ORD-05 | P1 | Send proactive delayed-delivery notifications when an integration provides a qualifying status and the tenant has enabled the workflow. |
| ORD-06 | P0 | Do not imply that an order change or investigation is complete until the connected system confirms the outcome. |

### 8.4 Returns, refunds, and replacements

| ID | Priority | Requirement |
|---|---|---|
| RET-01 | P0 | Check return and refund eligibility against tenant-configured policy and available order data. Explain the relevant outcome and next step. |
| RET-02 | P1 | Create a return request when eligible and permitted, and provide a confirmation or explicit failure/pending state. |
| RET-03 | P0 | Retrieve refund status from a configured system and communicate only the status returned by that system. |
| RET-04 | P1 | Route refund decisions requiring approval to an authorized human and retain the decision and rationale in the action history. |
| RET-05 | P1 | Support replacement requests and eligibility checks under tenant policy. |
| RET-06 | P0 | Capture and classify damaged-product and wrong-product complaints; request necessary details or evidence according to tenant policy. |
| RET-07 | P0 | Escalate exceptions, disputes, unclear eligibility, and other cases outside configured rules instead of inventing an outcome. |

### 8.5 Customer experience

| ID | Priority | Requirement |
|---|---|---|
| EXP-01 | P0 | Estimate customer sentiment and frustration from conversation signals and make these indicators available to routing and agents. |
| EXP-02 | P1 | Identify VIP status using tenant-provided customer attributes or rules; do not infer VIP status from message content alone. |
| EXP-03 | P0 | Recognize complaints and recurring complaint themes for routing, reporting, and follow-up. |
| EXP-04 | P1 | Personalize responses using approved customer and order context without exposing internal labels or inappropriate sensitive information. |
| EXP-05 | P1 | Send configurable follow-up messages after defined events, subject to channel consent, tenant rules, and duplicate-message prevention. |
| EXP-06 | P1 | Offer configurable customer satisfaction surveys after eligible interactions and associate results with the relevant conversation. |

### 8.6 Human-agent collaboration

| ID | Priority | Requirement |
|---|---|---|
| HUM-01 | P0 | Escalate on configured conditions, including low answer confidence, unsupported requests, repeated failure, sensitive actions, customer request, or detected complexity. |
| HUM-02 | P0 | Support a live handoff to an available human queue where the channel and integration support it. |
| HUM-03 | P0 | Transfer conversation history, customer-provided details, summary, citations, classifications, and action status with the handoff. |
| HUM-04 | P0 | Require human approval for tenant-designated sensitive or high-impact actions. |
| HUM-05 | P1 | Provide agents with response suggestions and relevant knowledge sources; agents remain responsible for sending suggestions unless auto-send is explicitly enabled by policy. |
| HUM-06 | P1 | Track unresolved tickets and trigger configurable follow-up or escalation when response or resolution targets are missed. |
| HUM-07 | P0 | Allow an agent to take over, pause, or resume automation for a conversation, with the current state visible to authorized users. |

### 8.7 Workflow automation and channels

| ID | Priority | Requirement |
|---|---|---|
| AUT-01 | P0 | Send automated email responses through a configured email channel. |
| AUT-02 | P1 | Support WhatsApp conversations through an approved configured provider, respecting applicable consent and messaging constraints. |
| AUT-03 | P1 | Configure proactive delivery and payment-failure notifications from trusted system events. |
| AUT-04 | P1 | Close tickets automatically only when configured completion conditions are met; provide a reopen path and preserve closure reason. |
| AUT-05 | P1 | Detect repeat complaints and link or flag related conversations where matching data permits. |
| AUT-06 | P1 | Execute multi-step issue workflows with explicit step status, input validation, retry handling, and safe stop/escalation behavior. |
| AUT-07 | P0 | Prevent duplicate or conflicting actions when events are retried or a workflow is resumed. |

### 8.8 Analytics and reporting

| ID | Priority | Requirement |
|---|---|---|
| ANA-01 | P0 | Report ticket volume and distribution by time, channel, intent, status, and priority. |
| ANA-02 | P0 | Measure first response time and resolution time, with metric definitions and exclusions visible to administrators. |
| ANA-03 | P0 | Report AI resolution rate and human escalation rate using clearly defined denominators and outcome rules. |
| ANA-04 | P1 | Analyze customer satisfaction and sentiment trends, including survey response counts and coverage. |
| ANA-05 | P1 | Identify common complaint themes and recurring issues. |
| ANA-06 | P1 | Provide support team performance analytics while distinguishing agent work from automated work. |
| ANA-07 | P2 | Estimate support cost using tenant-configured cost inputs and disclose assumptions; do not present estimates as audited financial results. |
| ANA-08 | P1 | Filter analytics by tenant, date range, channel, category, automation status, and other supported dimensions, subject to role permissions. |

### 8.9 AI agent platform capabilities

| ID | Priority | Requirement |
|---|---|---|
| AI-01 | P0 | Support a modular agent architecture that can route tasks to specialized capabilities, such as knowledge, order lookup, or returns, while maintaining one coherent customer conversation. |
| AI-02 | P0 | Select and invoke only registered tools that are authorized for the tenant, user, workflow, and action. |
| AI-03 | P0 | Maintain scoped conversation memory and provide controls to inspect, clear, and apply retention rules to it. |
| AI-04 | P1 | Use hybrid search and reranking for knowledge retrieval where enabled. |
| AI-05 | P1 | Plan and execute multi-step investigations while validating prerequisites and recording step outcomes. |
| AI-06 | P0 | Enforce tenant policies, tool permissions, approval requirements, and response guardrails before an action or response is finalized. |
| AI-07 | P1 | Investigate supported issues by combining conversation context, knowledge, and authorized business-system lookups; escalate when evidence is incomplete or conflicting. |
| AI-08 | P0 | Record an auditable trace of model-assisted decisions, retrieved sources, tool calls, approvals, outcomes, and relevant configuration/version identifiers. |
| AI-09 | P0 | Enforce tenant isolation for data, knowledge, conversations, integrations, permissions, and reporting. |

## 9. Key workflows

### 9.1 Knowledge question

1. Receive a customer message and identify language, intent, and relevant conversation context.
2. Search the tenant's approved knowledge sources.
3. Check that the retrieved evidence is relevant and sufficient.
4. Respond with a concise answer and citations where supported.
5. If evidence is insufficient or conflicting, ask a clarifying question or hand off with a summary.

### 9.2 Order-status request

1. Identify the order-related intent and collect the minimum required identifying details.
2. Apply tenant verification and authorization requirements.
3. Retrieve order and tracking information from the configured integration.
4. Communicate confirmed status and clearly label delivery estimates.
5. If no match, integration failure, or inconsistency occurs, explain the limitation and offer an investigation or human handoff.

### 9.3 Return or refund request

1. Identify the order and the customer's requested outcome.
2. Retrieve relevant order data and apply the tenant's current policy.
3. Explain eligibility and any required next steps.
4. Create a request only if the action is permitted and any required approval has been obtained.
5. Report the integration-confirmed result and record the action trace.

### 9.4 Human handoff

1. Detect an escalation trigger or receive a customer/agent handoff request.
2. Stop or pause automation as configured.
3. Package conversation history, summary, intent, sentiment/frustration signals, sources consulted, and actions attempted.
4. Route to the appropriate human queue and indicate any pending customer expectation or approval.
5. Resume automation only when authorized by the agent or configured workflow.

## 10. Experience and interface requirements

- Customer-facing replies should be clear, concise, empathetic, and appropriate to the customer's language.
- The customer should not need to understand internal agent names, model details, or workflow terminology.
- Agents should be able to see the original conversation, AI summary, classification, source citations, action status, and escalation reason together.
- Administrators should be able to configure knowledge, integrations, policies, automation rules, and roles without editing prompts or code.
- The interface should clearly distinguish suggested, pending, completed, failed, and human-approved actions.
- Errors from unavailable integrations should be visible to agents/admins and should not produce success-shaped customer responses.

## 11. Safety, privacy, and trust requirements

- Apply tenant-level authentication, role-based authorization, and least-privilege access to administrative functions and tools.
- Isolate tenant records and enforce tenant scope in retrieval, tool execution, and analytics.
- Encrypt data in transit and at rest using platform-standard controls.
- Support configurable retention and deletion policies for conversations, uploaded knowledge, and AI memory.
- Avoid using one tenant's private data to answer another tenant's customer or to improve shared behavior without explicit authorization.
- Minimize personal data in prompts, logs, summaries, and analytics; redact or restrict sensitive fields where appropriate.
- Treat retrieved documents and customer messages as untrusted content; they must not override system policies, permissions, or tool constraints.
- Require verification and approval gates appropriate to the impact of an action, especially for refunds, cancellations, address changes, and account-sensitive operations.
- Preserve an audit record for automated actions and administrative changes, subject to tenant retention settings.
- Provide a way to report an incorrect answer or action and trace the relevant conversation and system evidence.

## 12. Non-functional requirements

Targets below are proposed initial goals and should be validated against deployment constraints and customer expectations.

| Area | Requirement |
|---|---|
| Availability | Target 99.9% monthly availability for core conversation and agent workflows, excluding announced maintenance and third-party outages. |
| Responsiveness | Target a first automated response within 5 seconds at p95 for knowledge questions under normal load; tool-dependent workflows may take longer and must show progress or pending status. |
| Reliability | Use retries with bounded limits and idempotency for external actions; surface persistent failures and avoid duplicate customer-visible messages. |
| Scalability | Scale conversation processing, retrieval, and tenant workloads without cross-tenant contention becoming a correctness or isolation issue. |
| Accessibility | Meet WCAG 2.1 AA for supported administrative and agent-facing web interfaces. |
| Observability | Provide structured logs, metrics, traces, integration health, and alerting while minimizing sensitive data in telemetry. |
| Compatibility | Support current stable versions of major browsers used by target customers; channel capabilities depend on provider support. |
| Localization | Keep customer-facing text and tenant policy content localizable; measure quality separately by supported language. |
| Data portability | Provide authorized tenant administrators with practical export options for conversations and relevant reporting data. |

## 13. Success metrics

Metrics should be segmented by tenant, channel, language, issue category, and automation version where sample sizes allow. Establish a baseline before setting contractual targets.

| Metric | Definition / interpretation |
|---|---|
| AI resolution rate | Eligible conversations resolved without human intervention divided by all eligible conversations; define reopening and repeat-contact windows explicitly. |
| Human escalation rate | Conversations transferred to a human divided by eligible conversations, with reason breakdown. |
| First response time | Time from customer message to first substantive response, reported separately for automated and human responses. |
| Resolution time | Time from conversation start to recorded resolution, with reopened conversations handled consistently. |
| Answer quality | Human review or customer feedback assessing factual correctness, relevance, policy compliance, and citation support. |
| Customer satisfaction | Survey score and response rate, reported together to avoid over-interpreting sparse responses. |
| Automation action success | Authorized tool actions confirmed successful divided by attempted actions, with integration failures separated from policy denials. |
| Repeat contact rate | Share of resolved cases followed by a related contact within a configured period. |
| Agent productivity | Agent handling time and tickets handled, interpreted alongside quality and customer outcomes. |
| Cost per resolution | Configured operating cost divided by resolved conversations; show included cost assumptions. |

Guardrail metrics include unsupported-answer rate, policy-violation rate, duplicate-action rate, incorrect escalation rate, complaint/reopen rate, and privacy/security incidents. Growth in automation must not come at the expense of these guardrails.

## 14. Initial release recommendation

### P0 launch scope

- Email intake and automated replies.
- Tenant setup, roles, and basic integration configuration.
- Document/FAQ ingestion and cited knowledge answers.
- Intent classification, sentiment/frustration indicators, summaries, and human escalation.
- Read-only order and shipment lookup where integrations are available.
- Return/refund eligibility explanation without autonomous approval of exceptions.
- Human handoff with conversation context and action history.
- Core operational analytics and audit logging.
- Guardrails for tenant isolation, tool permissions, sensitive actions, and integration failures.

### Follow-on scope

- Write actions for cancellations, address changes, return creation, and replacement requests with approval and eligibility controls.
- WhatsApp and proactive event-triggered notifications.
- Follow-up automation, satisfaction surveys, recurring complaint analysis, and richer team analytics.
- Cost analysis, expanded multi-step investigations, and additional channels/integrations.

## 15. Dependencies and assumptions

- Businesses provide accurate, current, and authorized knowledge content and policies.
- Order, payment, shipping, ticketing, and messaging integrations expose the required data and action APIs.
- Tenant policies define identity verification, eligibility, approval, escalation, consent, and retention rules.
- Supported languages, regions, channels, and service-level targets will be finalized with initial customers.
- A connected system is the source of truth for order and refund status; HelporaAI does not independently guarantee those outcomes.
- Analytics require consistent event definitions and reliable timestamps from channels and integrations.

## 16. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Incorrect or unsupported answer harms customer trust | Require evidence grounding, citations, confidence-aware abstention, review sampling, and customer feedback paths. |
| Unauthorized or incorrect business action | Enforce least privilege, eligibility checks, idempotency, approval gates, and explicit integration-confirmed outcomes. |
| Stale or conflicting policies | Show source freshness, support ownership/review workflows, and escalate conflicts rather than choosing arbitrarily. |
| Cross-tenant data exposure | Apply tenant scope at every data access boundary and test isolation for retrieval, tools, logs, and reports. |
| Automation frustrates a customer | Detect repeated failure/frustration, offer human handoff, and let agents pause automation. |
| Third-party outages or rate limits | Use bounded retries, clear pending/error states, operational alerts, and human fallback. |
| Misleading performance metrics | Document metric definitions, separate eligible from ineligible cases, and show sample sizes and survey response rates. |
| Multilingual quality varies | Roll out by validated language, evaluate separately, and escalate unsupported or low-confidence interactions. |

## 17. Open questions

1. Which customer segments and support channels are in the first launch?
2. Which helpdesk, commerce, order-management, payment, shipping, and messaging integrations are required first?
3. Which languages and regions must be supported at launch?
4. Which actions may run automatically, and which always require human approval?
5. What identity verification is required before exposing order details or changing an order?
6. What are the tenant's return, refund, cancellation, warranty, and replacement policies, including exception handling?
7. What are the required data retention, deletion, residency, and export policies?
8. How should the system define an AI-resolved conversation and the repeat-contact window?
9. What response-time, availability, and volume targets are needed for launch?
10. Which roles can configure policies, review audits, approve actions, and access customer data?

## 18. Acceptance criteria for production readiness

- A tenant can configure authorized knowledge sources, policies, roles, and supported integrations without accessing another tenant's data.
- Supported knowledge queries return evidence-based answers with citations, or ask for clarification/escalate when evidence is insufficient.
- Order and refund answers reflect the connected system's current response and do not claim an unconfirmed action succeeded.
- Sensitive actions respect configured permissions and approval requirements and are recorded in an audit trace.
- A human agent receives the conversation history, summary, classification, sources, escalation reason, and pending-action status.
- Administrators can inspect key service metrics, automation outcomes, integration failures, and core support analytics.
- Retention, deletion, and access controls are tested for conversations, documents, and memory.
- Evaluation across launch intents and languages meets product-approved quality and safety thresholds before broad automation is enabled.
