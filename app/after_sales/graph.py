import logging
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.after_sales.model import AfterSaleModelService
from app.after_sales.models import AfterSaleAnalysis
from app.mcp_client import McpToolClient

logger = logging.getLogger("smart_product_python.after_sales.graph")


class ReviewGraphState(TypedDict, total=False):
    afterSaleId: int
    context: dict[str, Any]
    analysis: dict[str, Any]
    critic: dict[str, Any]
    reviewRound: int
    error: str


class AfterSaleReviewGraph:

    def __init__(self, client: McpToolClient, model: AfterSaleModelService):
        self.client = client
        self.model = model
        self.graph = self.build()

    async def invoke(self, after_sale_id: int) -> ReviewGraphState:
        return await self.graph.ainvoke({"afterSaleId": after_sale_id, "reviewRound": 0})

    def build(self):
        graph = StateGraph(ReviewGraphState)
        graph.add_node("loadContext", self.load_context)
        graph.add_node("initialReview", self.initial_review)
        graph.add_node("evaluateReview", self.evaluate_review)
        graph.add_node("reviseReview", self.revise_review)
        graph.add_node("finalize", self.finalize)
        graph.add_edge(START, "loadContext")
        graph.add_conditional_edges("loadContext", self.after_context, {"initial": "initialReview", "final": "finalize"})
        graph.add_conditional_edges("initialReview", self.has_analysis, {"review": "evaluateReview", "final": "finalize"})
        graph.add_conditional_edges("evaluateReview", self.after_critic, {"revise": "reviseReview", "final": "finalize"})
        graph.add_conditional_edges("reviseReview", self.has_analysis, {"review": "evaluateReview", "final": "finalize"})
        graph.add_edge("finalize", END)
        return graph.compile()

    async def load_context(self, state: ReviewGraphState) -> ReviewGraphState:
        try:
            context = await self.client.call_tool("getAfterSaleReviewContext", {"afterSaleId": state["afterSaleId"]})
            if not isinstance(context, dict) or not context.get("afterSaleId"):
                raise ValueError("Invalid after-sale context")
            logger.info("Loaded after-sale context: sale=%s policy=%s", state["afterSaleId"], context.get("policyRecommendation"))
            return {"context": context}
        except Exception as error:
            return {"error": type(error).__name__}

    async def initial_review(self, state: ReviewGraphState) -> ReviewGraphState:
        try:
            analysis = await self.model.initial(state["context"])
            logger.info("Initial after-sale draft completed: sale=%s", state["afterSaleId"])
            return {"analysis": analysis.model_dump()}
        except Exception as error:
            return {"error": type(error).__name__}

    async def evaluate_review(self, state: ReviewGraphState) -> ReviewGraphState:
        try:
            analysis = AfterSaleAnalysis.model_validate(state["analysis"])
            critic = await self.model.evaluate(state["context"], analysis)
            logger.info("Evaluated after-sale draft: sale=%s round=%s verdict=%s", state["afterSaleId"], state.get("reviewRound", 0), critic.verdict)
            return {"critic": critic.model_dump()}
        except Exception as error:
            return {
                "critic": {
                    "verdict": "MANUAL",
                    "issues": ["评审模型暂时不可用"],
                    "summaryQuality": "POOR",
                    "rationale": type(error).__name__,
                }
            }

    async def revise_review(self, state: ReviewGraphState) -> ReviewGraphState:
        try:
            analysis = await self.model.initial(
                state["context"],
                state.get("analysis"),
                state.get("critic", {}).get("issues", []),
            )
            logger.info("Revised after-sale draft: sale=%s round=%s", state["afterSaleId"], state.get("reviewRound", 0) + 1)
            return {"analysis": analysis.model_dump(), "reviewRound": state.get("reviewRound", 0) + 1}
        except Exception as error:
            return {"error": type(error).__name__}

    async def finalize(self, state: ReviewGraphState) -> ReviewGraphState:
        critic = state.get("critic", {})
        if state.get("error") or critic.get("verdict") == "MANUAL" or (
            critic.get("verdict") == "REVISE" and state.get("reviewRound", 0) >= 3
        ):
            analysis = dict(state.get("analysis", {}))
            if analysis:
                analysis["suggestedDecision"] = "MANUAL"
            return {"analysis": analysis}
        return {}

    def after_context(self, state: ReviewGraphState) -> str:
        if state.get("error") or state.get("context", {}).get("policyRecommendation") == "NO_ACTION":
            return "final"
        if state.get("context", {}).get("mode") == "DISABLED":
            return "final"
        return "initial"

    def has_analysis(self, state: ReviewGraphState) -> str:
        return "final" if state.get("error") or not state.get("analysis") else "review"

    def after_critic(self, state: ReviewGraphState) -> str:
        verdict = state.get("critic", {}).get("verdict")
        if verdict == "REVISE" and state.get("reviewRound", 0) < 3:
            return "revise"
        return "final"
