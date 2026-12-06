import os
from typing import Annotated

from fastapi import FastAPI, Header, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from helpora.knowledge import (
    EmbeddingProvider,
    KnowledgeBase,
    KnowledgeEmbeddingError,
)
from helpora.orders import (
    DelayedDeliveryEvent,
    DelayedDeliveryNotifier,
    DelayedDeliveryNotification,
    MissingOrderInvestigation,
    MissingOrderInvestigationRequest,
    OrderChangeRequest,
    OrderChangeResult,
    OrderIntegrationUnavailable,
    OrderProvider,
    OrderRecord,
    OrderService,
)
from helpora.repository import TicketRepository
from helpora.schemas import (
    AddMessageRequest,
    CreateTicketRequest,
    KnowledgeDocumentList,
    KnowledgeDocumentRequest,
    KnowledgeDocumentView,
    KnowledgeSearchResponse,
    TicketList,
    TicketView,
)
from helpora.workflow import (
    CustomerSupportWorkflow,
    SupportAnalyzer,
    create_configured_analyzer,
    create_configured_embeddings,
)


def create_app(
    *,
    repository: TicketRepository | None = None,
    analyzer: SupportAnalyzer | None = None,
    knowledge_base: KnowledgeBase | None = None,
    embeddings: EmbeddingProvider | None = None,
    order_service: OrderService | None = None,
    order_provider: OrderProvider | None = None,
    delayed_delivery_notifier: DelayedDeliveryNotifier | None = None,
    confidence_threshold: float = 0.6,
) -> FastAPI:
    configured_analyzer = analyzer or create_configured_analyzer(
        os.getenv("HELPORA_CHAT_MODEL")
    )
    ticket_repository = repository or TicketRepository(
        os.getenv("HELPORA_DB_PATH", "helpora.db")
    )
    configured_embeddings = (
        embeddings
        if embeddings is not None
        else create_configured_embeddings(os.getenv("HELPORA_EMBEDDING_MODEL"))
    )
    knowledge_service = knowledge_base or KnowledgeBase(
        ticket_repository.database_path, configured_embeddings
    )
    order_management = order_service or OrderService(
        ticket_repository.database_path,
        provider=order_provider,
        notifier=delayed_delivery_notifier,
    )
    app = FastAPI(title="HelporaAI Support API", version="0.1.0")
    app.state.repository = ticket_repository
    app.state.knowledge_base = knowledge_service
    app.state.order_service = order_management
    app.state.workflow = (
        CustomerSupportWorkflow(configured_analyzer)
        if configured_analyzer is not None
        else None
    )
    app.state.confidence_threshold = confidence_threshold

    @app.exception_handler(KnowledgeEmbeddingError)
    def handle_embedding_error(_, exc: KnowledgeEmbeddingError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    @app.exception_handler(OrderIntegrationUnavailable)
    def handle_order_integration_error(
        _, exc: OrderIntegrationUnavailable
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": str(exc)},
        )

    def run_workflow(
        conversation: list[dict[str, str]],
        *,
        tenant_id: str,
        locale: str | None = None,
        product: str | None = None,
        customer_segment: str | None = None,
    ):
        workflow = app.state.workflow
        if workflow is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="AI model is not configured. Set HELPORA_CHAT_MODEL.",
            )
        recent_customer_messages = [
            message["content"]
            for message in conversation
            if message["role"] == "customer"
        ][-5:]
        retrieval_query = " ".join(recent_customer_messages)[-2000:]
        knowledge_context, _ = knowledge_service.search(
            tenant_id=tenant_id,
            query=retrieval_query,
            limit=5,
            locale=locale,
            product=product,
            customer_segment=customer_segment,
        )
        analysis = workflow.run(conversation, knowledge_context)
        if analysis.confidence < app.state.confidence_threshold:
            analysis = analysis.model_copy(update={"requires_human": True})
        return analysis

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/orders/{order_id}", response_model=OrderRecord)
    def get_order(
        order_id: str,
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
        customer_id: Annotated[str, Query(min_length=1, max_length=256)],
    ) -> OrderRecord:
        order = order_management.get_order(
            tenant_id=tenant_id,
            order_id=order_id,
            customer_id=customer_id,
        )
        if order is None:
            raise HTTPException(status_code=404, detail="Order not found.")
        return order

    @app.post(
        "/orders/{order_id}/change-requests",
        response_model=OrderChangeResult,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def request_order_change(
        order_id: str, payload: OrderChangeRequest
    ) -> OrderChangeResult:
        return order_management.request_change(order_id=order_id, payload=payload)

    @app.post(
        "/order-investigations",
        response_model=MissingOrderInvestigation,
        status_code=status.HTTP_201_CREATED,
    )
    def create_order_investigation(
        payload: MissingOrderInvestigationRequest,
    ) -> MissingOrderInvestigation:
        return order_management.create_investigation(payload)

    @app.get(
        "/order-investigations",
        response_model=list[MissingOrderInvestigation],
    )
    def list_order_investigations(
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
        customer_id: Annotated[str | None, Query(max_length=256)] = None,
    ) -> list[MissingOrderInvestigation]:
        return order_management.list_investigations(
            tenant_id=tenant_id,
            customer_id=customer_id,
        )

    @app.post(
        "/integrations/orders/delayed-delivery",
        response_model=DelayedDeliveryNotification,
    )
    async def delayed_delivery_event(
        request: Request,
        signature: Annotated[str | None, Header(alias="X-Helpora-Signature")] = None,
    ) -> DelayedDeliveryNotification:
        body = await request.body()
        webhook_secret = os.getenv("HELPORA_ORDER_WEBHOOK_SECRET")
        if not OrderService.verify_webhook_signature(
            body, signature, webhook_secret
        ):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or missing order event signature.",
            )
        try:
            event = DelayedDeliveryEvent.model_validate_json(body)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=exc.errors(include_url=False),
            ) from exc
        try:
            result = await run_in_threadpool(
                order_management.notify_delayed_delivery, event
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return result

    @app.post(
        "/knowledge/documents",
        response_model=KnowledgeDocumentView,
        status_code=status.HTTP_201_CREATED,
    )
    def create_knowledge_document(
        payload: KnowledgeDocumentRequest,
    ) -> KnowledgeDocumentView:
        document = knowledge_service.create_document(payload)
        return KnowledgeDocumentView.model_validate(document)

    @app.get("/knowledge/documents", response_model=KnowledgeDocumentList)
    def list_knowledge_documents(
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
    ) -> KnowledgeDocumentList:
        documents = knowledge_service.list_documents(tenant_id)
        return KnowledgeDocumentList(
            items=[
                KnowledgeDocumentView.model_validate(document)
                for document in documents
            ]
        )

    @app.get(
        "/knowledge/documents/{document_id}",
        response_model=KnowledgeDocumentView,
    )
    def get_knowledge_document(
        document_id: str,
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
    ) -> KnowledgeDocumentView:
        document = knowledge_service.get_document(tenant_id, document_id)
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        return KnowledgeDocumentView.model_validate(document)

    @app.put(
        "/knowledge/documents/{document_id}",
        response_model=KnowledgeDocumentView,
    )
    def update_knowledge_document(
        document_id: str,
        payload: KnowledgeDocumentRequest,
    ) -> KnowledgeDocumentView:
        document = knowledge_service.update_document(
            payload.tenant_id, document_id, payload
        )
        if document is None:
            raise HTTPException(status_code=404, detail="Document not found.")
        return KnowledgeDocumentView.model_validate(document)

    @app.delete(
        "/knowledge/documents/{document_id}",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def delete_knowledge_document(
        document_id: str,
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
    ) -> Response:
        if not knowledge_service.delete_document(tenant_id, document_id):
            raise HTTPException(status_code=404, detail="Document not found.")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get("/knowledge/search", response_model=KnowledgeSearchResponse)
    def search_knowledge(
        tenant_id: Annotated[str, Query(min_length=1, max_length=128)],
        query: Annotated[str, Query(min_length=1, max_length=2000)],
        limit: Annotated[int, Query(ge=1, le=20)] = 5,
        locale: Annotated[str | None, Query(max_length=32)] = None,
        product: Annotated[str | None, Query(max_length=256)] = None,
        customer_segment: Annotated[str | None, Query(max_length=256)] = None,
        include_stale: bool = True,
    ) -> KnowledgeSearchResponse:
        results, retrieval_mode = knowledge_service.search(
            tenant_id=tenant_id,
            query=query,
            limit=limit,
            locale=locale,
            product=product,
            customer_segment=customer_segment,
            include_stale=include_stale,
        )
        return KnowledgeSearchResponse(
            results=results, retrieval_mode=retrieval_mode
        )

    @app.post(
        "/tickets",
        response_model=TicketView,
        status_code=status.HTTP_201_CREATED,
    )
    def create_ticket(payload: CreateTicketRequest) -> TicketView:
        analysis = run_workflow(
            [{"role": "customer", "content": payload.message}],
            tenant_id=payload.tenant_id,
            locale=payload.locale,
            product=payload.product,
            customer_segment=payload.customer_segment,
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
        analysis = run_workflow(
            conversation,
            tenant_id=payload.tenant_id,
            locale=payload.locale,
            product=payload.product,
            customer_segment=payload.customer_segment,
        )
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
