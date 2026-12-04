import json
from typing import Protocol, TypedDict

from langchain.chat_models import init_chat_model
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langgraph.graph import END, START, StateGraph

from helpora.schemas import TicketAnalysis


class SupportAnalyzer(Protocol):
    def analyze(self, conversation: list[dict[str, str]]) -> TicketAnalysis: ...


class WorkflowState(TypedDict):
    conversation: list[dict[str, str]]
    analysis: TicketAnalysis | None


SYSTEM_PROMPT = """\
You are HelporaAI, a customer support assistant. Analyze the conversation and
return the requested structured ticket analysis and customer reply.

Use the full conversation to understand context and avoid asking again for
information the customer already supplied. Detect the customer's language and
write the reply and summary in that language. Classify intent and category,
estimate urgency and sentiment, and list only information actually needed to
continue.

Do not invent order status, delivery dates, policy terms, refunds, or actions.
Never claim an action was completed unless the conversation contains confirmed
evidence. Ask a focused question when required information is missing. Set
requires_human when the issue is sensitive, ambiguous, outside support scope,
the customer asks for a person, or you cannot safely resolve it. When requires_human is true, tell
the customer in their language that a support agent needs to review the issue;
do not imply a handoff has completed unless it has. Keep the reply empathetic
and concise. The summary should include the issue, known facts, and what
remains to be done.
"""


class LangChainSupportAnalyzer:
    def __init__(self, model: BaseChatModel) -> None:
        self._structured_model = model.with_structured_output(TicketAnalysis)

    def analyze(self, conversation: list[dict[str, str]]) -> TicketAnalysis:
        prompt = HumanMessage(
            content=json.dumps(conversation, ensure_ascii=False)
        )
        result = self._structured_model.invoke(
            [SystemMessage(content=SYSTEM_PROMPT), prompt]
        )
        return TicketAnalysis.model_validate(result)


class CustomerSupportWorkflow:
    def __init__(self, analyzer: SupportAnalyzer) -> None:
        self._analyzer = analyzer
        builder = StateGraph(WorkflowState)
        builder.add_node("analyze_conversation", self._analyze_conversation)
        builder.add_edge(START, "analyze_conversation")
        builder.add_edge("analyze_conversation", END)
        self._graph = builder.compile()

    def _analyze_conversation(self, state: WorkflowState) -> dict[str, TicketAnalysis]:
        return {"analysis": self._analyzer.analyze(state["conversation"])}

    def run(self, conversation: list[dict[str, str]]) -> TicketAnalysis:
        result = self._graph.invoke(
            {"conversation": conversation, "analysis": None}
        )
        analysis = result["analysis"]
        if analysis is None:
            raise RuntimeError("The support workflow completed without an analysis.")
        return analysis


def create_configured_analyzer(model_spec: str | None) -> SupportAnalyzer | None:
    if not model_spec:
        return None
    return LangChainSupportAnalyzer(init_chat_model(model_spec))
