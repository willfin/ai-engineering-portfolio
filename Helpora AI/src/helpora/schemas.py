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
TicketStatus = Literal["open", "escalated"]
Channel = Literal["web", "email", "whatsapp"]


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
    missing_information: list[str]
    summary: str
    created_at: str
    updated_at: str
    messages: list[TicketMessage] = Field(default_factory=list)


class CreateTicketRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    customer_id: str | None = Field(default=None, max_length=256)
    channel: Channel = "web"
    message: str = Field(min_length=1, max_length=20_000)


class AddMessageRequest(BaseModel):
    tenant_id: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=20_000)


class TicketList(BaseModel):
    items: list[TicketView]
    limit: int
    offset: int
