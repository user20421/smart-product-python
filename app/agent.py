import json
from functools import lru_cache
from typing import Any, Literal, TypedDict

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.config import Settings, get_settings


class AgentInvocationError(RuntimeError):
    pass


class IntentResult(BaseModel):
    count: int = Field(ge=0, le=2)
    intent: Literal[
        "CHAT",
        "UNKNOWN",
        "NO_ACTION",
        "GUIDE",
        "MULTIPLE",
        "PRODUCT_LIST",
        "PRODUCT_SEARCH",
        "PRODUCT_DETAIL",
        "ORDER_QUERY_RECENT",
        "CART_ADD_PREVIEW",
    ]
    params: dict[str, Any] = Field(default_factory=dict)
    answer: str | None = None


class AgentState(TypedDict, total=False):
    message: str
    json_mode: bool
    answer: str
    payload: dict[str, Any]


class AgentGraph:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._chat_model: ChatOpenAI | None = None
        self._graph = self._build_graph()

    def invoke(self, message: str, json_mode: bool) -> AgentState:
        return self._graph.invoke({"message": message, "json_mode": json_mode})

    def _build_graph(self):
        graph = StateGraph(AgentState)
        graph.add_node("model", self._call_model)
        graph.add_edge(START, "model")
        graph.add_edge("model", END)
        return graph.compile()

    def _model(self) -> ChatOpenAI:
        if self._chat_model is None:
            self._chat_model = build_chat_model(self.settings)
        return self._chat_model

    def _call_model(self, state: AgentState) -> AgentState:
        json_mode = state.get("json_mode", False)
        if json_mode:
            messages = [
                SystemMessage(content=(
                    "你是商城会员 AI 的意图分类器，只输出结构化结果，不执行任何业务。"
                    "count=0 表示闲聊或不执行，count=1 表示一个业务意图，count=2 表示多个意图。"
                    "商品列表使用 PRODUCT_LIST，关键词搜索使用 PRODUCT_SEARCH，"
                    "具体商品价格或详情使用 PRODUCT_DETAIL，最近订单使用 ORDER_QUERY_RECENT，"
                    "加购预览使用 CART_ADD_PREVIEW。普通闲聊使用 CHAT，"
                    "不理解使用 UNKNOWN，明确否定使用 NO_ACTION，多个意图使用 MULTIPLE。"
                    "params 必须是对象，商品名称或 SPU 编号放 keyword，数字数据库 ID 才能放 productId。"
                    "除 CHAT 的 answer 外，不要编造业务数据或声称已经执行操作。"
                )),
                HumanMessage(content=state["message"]),
            ]
            result = self._model().with_structured_output(IntentResult).invoke(messages)
            validated = result if isinstance(result, IntentResult) else IntentResult.model_validate(result)
            payload = validated.model_dump()
            return {
                "answer": json.dumps(payload, ensure_ascii=False),
                "payload": payload,
            }

        response = self._model().invoke([
            SystemMessage(content=(
                "你是 Smart Product 商城助手，用简短、自然的简体中文回答。"
                "不要声称已经执行了任何业务操作。"
            )),
            HumanMessage(content=state["message"]),
        ])
        answer = response.content
        if not isinstance(answer, str):
            answer = json.dumps(answer, ensure_ascii=False)
        return {"answer": answer, "payload": {"answer": answer}}


def build_chat_model(settings: Settings) -> ChatOpenAI:
    if not settings.aliyun_api_key:
        raise AgentInvocationError("模型访问密钥未配置，服务暂时无法调用模型")
    return ChatOpenAI(
        model=settings.openai_model,
        api_key=settings.aliyun_api_key,
        base_url=settings.openai_base_url,
        temperature=0.7,
        max_tokens=800,
        extra_body={"enable_thinking": False},
    )


@lru_cache
def get_agent_graph() -> AgentGraph:
    return AgentGraph(get_settings())
