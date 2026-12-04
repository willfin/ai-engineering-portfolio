import os
from typing import Annotated

from fastapi import FastAPI, HTTPException, Query, status

from helpora.repository import TicketRepository
from helpora.schemas import (
    AddMessageRequest,
    CreateTicketRequest,
    TicketList,
    TicketView,
)
from helpora.workflow import (
    CustomerSupportWorkflow,
    SupportAnalyzer,
    create_configured_analyzer,
)


def create_app(
    *,
    repository: TicketRepository | None = None,
    analyzer: SupportAnalyzer | None = None,
    confidence_threshold: float = 0.6,
) -> FastAPI:
    configured_analyzer = analyzer or create_configured_analyzer(
        os.getenv("HELPORA_CHAT_MODEL")
    )
    ticket_repository = repository or TicketRepository(
        os.getenv("HELPORA_DB_PATH", "helpora.db")
    )
    app = FastAPI(title="HelporaAI Support API", version="0.1.0")
    app.state.repository = ticket_repository
    app.state.workflow = (
        CustomerSupportWorkflow(configured_analyzer)
        if configured_analyzer is not None
        else None
    )
    app.state.confidence_threshold = confidence_threshold

    def run_workflow(conversation: list[dict[str, str]]):
        workflow = app.state.workflow
        if workflow is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI model is not configured. Set HELPORA_CHAT_MODEL.",
            )
        analysis = workflow.run(conversation)
        if analysis.confidence < app.state.confidence_threshold:
            analysis = analysis.model_copy(update={"requires_human": True})
        return analysis

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post(
        "/tickets",
        response_model=TicketView,
        status_code=status.HTTP_201_CREATED,
    )
    def create_ticket(payload: CreateTicketRequest) -> TicketView:
        analysis = run_workflow(
            [{"role": "customer", "content": payload.message}]
        )
        ticket = ticket_repository.create_ticket(
            tenant_id=payload.tenant_id,
            customer_id=payload.customer_id,
            channel=payload.channel,
            customer_message=payload.message,
            analysis=analysis,
        )
        return TicketView.model_validate(ticket)

    @app.get("/tickets", response_model=TicketList)
    def list_tickets(
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
        limit: Annotated[int, Query(ge=1, le=100)] = 25,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> TicketList:
        tickets = ticket_repository.list_tickets(
            tenant_id, limit=limit, offset=offset
        )
        items = [TicketView.model_validate(ticket) for ticket in tickets]
        return TicketList(items=items, limit=limit, offset=offset)

    @app.get("/tickets/{ticket_id}", response_model=TicketView)
    def get_ticket(
        ticket_id: str,
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
    ) -> TicketView:
        ticket = ticket_repository.get_ticket(tenant_id, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        return TicketView.model_validate(ticket)

    @app.post("/tickets/{ticket_id}/messages", response_model=TicketView)
    def add_customer_message(
        ticket_id: str, payload: AddMessageRequest
    ) -> TicketView:
        ticket = ticket_repository.get_ticket(payload.tenant_id, ticket_id)
        if ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")

        conversation = [
            {"role": message["sender"], "content": message["content"]}
            for message in ticket["messages"][-20:]
        ]
        conversation.append({"role": "customer", "content": payload.message})
        analysis = run_workflow(conversation)
        updated_ticket = ticket_repository.append_turn(
            tenant_id=payload.tenant_id,
            ticket_id=ticket_id,
            customer_message=payload.message,
            analysis=analysis,
        )
        if updated_ticket is None:
            raise HTTPException(status_code=404, detail="Ticket not found.")
        return TicketView.model_validate(updated_ticket)

    return app


app = create_app()
