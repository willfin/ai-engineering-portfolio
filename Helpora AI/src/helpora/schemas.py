from typing import Literal

from pydantic import BaseModel, Field


TicketCategory = Literal[
    "order_status",
    "shipping",
    "returns_refunds",
    "product_information",
    "technical_support",
    "billing",
    "complaint",
    "other",
]
TicketPriority = Literal["low", "normal", "high", "urgent"]
TicketSentiment = Literal["positive", "neutral", "negative", "frustrated"]
TicketStatus = Literal["open", "escalated", "resolved"]
Channel = Literal["web", "email", "whatsapp"]
DocumentStatus = Literal["pending", "indexed", "failed"]


class KnowledgeCitation(BaseModel):
    document_id: str
    title: str
    source_uri: str | None = None
    snippet: str


class KnowledgePassage(KnowledgeCitation):
    score: float
    source_updated_at: str | None = None
    is_stale: bool = False


class KnowledgeDocumentRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=500_000)
    source_uri: str | None = Field(default=None, max_length=2048)
    source_updated_at: str | None = None
    freshness_days: int | None = Field(default=None, ge=1, le=3650)
    locale: str | None = Field(default=None, max_length=32)
    product: str | None = Field(default=None, max_length=256)
    customer_segment: str | None = Field(default=None, max_length=256)


class KnowledgeDocumentView(BaseModel):
    id: str
    tenant_id: str
    title: str
    source_uri: str | None
    source_updated_at: str | None
    freshness_days: int | None
    locale: str | None
    product: str | None
    customer_segment: str | None
    status: DocumentStatus
    ingestion_error: str | None
    indexed_at: str | None
    updated_at: str
    is_stale: bool


class KnowledgeDocumentList(BaseModel):
    items: list[KnowledgeDocumentView]


class KnowledgeSearchResponse(BaseModel):
    results: list[KnowledgePassage]
    retrieval_mode: Literal["lexical", "semantic", "hybrid"]


class TicketAnalysis(BaseModel):
    intent: str = Field(min_length=1, description="What the customer wants to accomplish.")
    category: TicketCategory
    priority: TicketPriority
    language: str = Field(min_length=2, description="Detected language name or BCP-47 tag.")
    sentiment: TicketSentiment
    confidence: float = Field(ge=0, le=1)
    requires_human: bool
    missing_information: list[str] = Field(default_factory=list)
    summary: str = Field(min_length=1)
    reply: str = Field(min_length=1)
    citations: list[KnowledgeCitation] = Field(default_factory=list)
    frustration_detected: bool = False


class TicketMessage(BaseModel):
    id: int
    sender: Literal["customer", "assistant"]
    content: str
    created_at: str


class TicketView(BaseModel):
    id: str
    tenant_id: str
    customer_id: str | None
    channel: Channel
    status: TicketStatus
    intent: str
    category: TicketCategory
    priority: TicketPriority
    language: str
    sentiment: TicketSentiment
    confidence: float
    requires_human: bool
    vip_customer: bool = False
    frustration_detected: bool = False
    missing_information: list[str]
    summary: str
    citations: list[KnowledgeCitation] = Field(default_factory=list)
    created_at: str
    updated_at: str
    messages: list[TicketMessage] = Field(default_factory=list)


class CreateTicketRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    customer_id: str | None = Field(default=None, max_length=256)
    channel: Channel = "web"
    message: str = Field(min_length=1, max_length=20_000)
    locale: str | None = Field(default=None, max_length=32)
    product: str | None = Field(default=None, max_length=256)
    customer_segment: str | None = Field(default=None, max_length=256)


class AddMessageRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=20_000)
    locale: str | None = Field(default=None, max_length=32)
    product: str | None = Field(default=None, max_length=256)
    customer_segment: str | None = Field(default=None, max_length=256)


class TicketList(BaseModel):
    items: list[TicketView]
    limit: int
    offset: int
