import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from fastapi import HTTPException

from app.after_sales.graph import AfterSaleReviewGraph
from app.after_sales.model import AfterSaleModelService
from app.after_sales.models import AfterSaleReview
from app.after_sales.store import AfterSaleReviewStore
from app.config import Settings, get_settings
from app.mcp_client import McpToolClient

logger = logging.getLogger("smart_product_python.after_sales")


class AfterSaleAssistantService:

    def __init__(self, settings: Settings, store: AfterSaleReviewStore, model: AfterSaleModelService, client: McpToolClient | None = None):
        self.settings = settings
        self.store = store
        self.model = model
        self.client = client

    async def review(self, admin_id: int, after_sale_id: int) -> AfterSaleReview:
        active = await self.store.for_sale(admin_id, after_sale_id)
        if active:
            if active.status in {"EXECUTING", "UNKNOWN"}:
                return await self.refresh(admin_id, active.reviewId)
            if active.status == "WAITING_ADMIN" and active.mode == "PREVIEW":
                return await self.reuse_preview(active)
            return active
        now = datetime.now(timezone.utc)
        review = AfterSaleReview(
            reviewId=uuid.uuid4().hex,
            adminId=admin_id,
            afterSaleId=after_sale_id,
            afterSaleNo="",
            afterSaleVersion=0,
            mode="PREVIEW",
            status="ANALYZING",
            decision="NONE",
            summary="正在收集资料并进行智能审核。",
            createdAt=now.isoformat(),
            expiresAt=(now + timedelta(seconds=self.settings.after_sale_review_ttl_seconds)).isoformat(),
        )
        requested_review_id = review.reviewId
        review = await self.store.put(review)
        if review.reviewId != requested_review_id:
            return review
        if review.afterSaleId != after_sale_id or review.status != "ANALYZING":
            return review
        client = self.client_for(admin_id)
        async with client.connection():
            graph = AfterSaleReviewGraph(client, self.model)
            state = await graph.invoke(after_sale_id)
            context = state.get("context")
            if not context:
                return await self.finish(review, "FAILED", "售后资料暂时无法获取，请稍后重试。", "售后资料获取失败，未执行任何审批。")
            review = review.model_copy(update={
                "afterSaleNo": context["afterSaleNo"],
                "afterSaleVersion": context["afterSaleVersion"],
                "mode": context["mode"],
                "facts": context,
                "rules": {
                    "recommendation": context["policyRecommendation"],
                    "reason": context["rejectReason"],
                    "ruleCodes": context["ruleCodes"],
                },
                "analysis": state.get("analysis", {}),
                "critic": state.get("critic", {}),
                "reviewRound": state.get("reviewRound", 0),
            })
            if review.mode == "DISABLED":
                return await self.finish(review, "NO_ACTION", "智能售后助手已停用，请使用原有售后审核。", "智能售后助手已停用，本次未进行分析。")
            if context["policyRecommendation"] == "NO_ACTION":
                return await self.finish(review, "NO_ACTION", context["rejectReason"], "申请已在其他流程处理，无需重复操作。")
            analysis = review.analysis or self.fallback_analysis()
            decision = self.route(context, analysis, review.critic, bool(state.get("error")))
            summary = analysis.get("summary") or self.fallback_summary(context)
            review = review.model_copy(update={
                "analysis": analysis,
                "decision": decision,
                "summary": summary,
                "message": "等待管理员确认。",
            })
            waiting = review.model_copy(update={"status": "WAITING_ADMIN"})
            saved = await self.store.transition(review, "ANALYZING", waiting)
            if saved is None:
                return await self.store.get(admin_id, review.reviewId)
            review = saved
            await self.audit(review)
            if review.mode in {"SINGLE_AUTO", "ALL_AUTO"} and decision in {"APPROVE", "REJECT"}:
                if decision == "REJECT" and not context.get("autoRejectEnabled", False):
                    return review
                return await self.execute(review, automatic=True)
            return review

    async def reuse_preview(self, review: AfterSaleReview) -> AfterSaleReview:
        client = self.client_for(review.adminId)
        context = await client.call_tool("getAfterSaleReviewContext", {"afterSaleId": review.afterSaleId})
        if context.get("mode") != "ALL_AUTO":
            return review
        if context.get("policyRecommendation") == "NO_ACTION":
            return await self.finish(review, "NO_ACTION", context["rejectReason"], review.summary)
        decision = self.route(context, review.analysis, review.critic, False)
        updated = review.model_copy(update={
            "afterSaleVersion": context["afterSaleVersion"],
            "mode": "ALL_AUTO",
            "facts": context,
            "rules": {
                "recommendation": context["policyRecommendation"],
                "reason": context["rejectReason"],
                "ruleCodes": context["ruleCodes"],
            },
            "decision": decision,
            "message": "已复用智能预审结果，正在按全部自动审核模式处理。",
        })
        saved = await self.store.transition(review, "WAITING_ADMIN", updated)
        if saved is None:
            return await self.store.get(review.adminId, review.reviewId)
        review = saved
        await self.audit(review)
        if decision in {"APPROVE", "REJECT"} and (decision != "REJECT" or context.get("autoRejectEnabled", False)):
            return await self.execute(review, automatic=True)
        return review

    async def get(self, admin_id: int, review_id: str) -> AfterSaleReview:
        return await self.refresh(admin_id, review_id)

    async def confirm(self, admin_id: int, review_id: str, decision: str) -> AfterSaleReview:
        review = await self.store.get(admin_id, review_id)
        if review.status != "WAITING_ADMIN":
            return review
        client = self.client_for(admin_id)
        async with client.connection():
            latest = await client.call_tool("getAfterSaleReviewResult", {"afterSaleId": review.afterSaleId})
            expected = "COMPLETED" if decision == "APPROVE" else "REJECTED"
            if latest["status"] == expected:
                completed = review.model_copy(update={
                    "decision": decision,
                    "status": "SUCCEEDED",
                    "result": latest,
                    "message": "申请已由其他审核流程完成，本次未重复执行。",
                })
                saved = await self.store.transition(review, "WAITING_ADMIN", completed)
                return saved or await self.store.get(admin_id, review_id)
            if latest["status"] != "PENDING" or latest["version"] != review.afterSaleVersion:
                return await self.finish(review, "EXPIRED", "申请状态或版本已变化，请重新发起智能审核。", "审核预览已失效，本次未执行。")
            review = review.model_copy(update={"decision": decision})
            return await self.execute(review, automatic=False, client=client)

    async def cancel(self, admin_id: int, review_id: str) -> AfterSaleReview:
        review = await self.store.get(admin_id, review_id)
        if review.status not in {"WAITING_ADMIN", "UNKNOWN"}:
            return review
        message = "审核已取消，未执行售后操作。" if review.status == "WAITING_ADMIN" else "已关闭结果未知的审核，未自动重放；可重新发起。"
        return await self.finish(review, "CANCELLED", message, review.summary)

    async def refresh(self, admin_id: int, review_id: str) -> AfterSaleReview:
        review = await self.store.get(admin_id, review_id)
        if review.status == "EXECUTING":
            if not self.store.stale(review, self.settings.after_sale_execution_timeout_seconds):
                return review
            interrupted = review.model_copy(update={
                "status": "UNKNOWN",
                "message": "检测到执行中断，正在进行只读复核。",
            })
            saved = await self.store.transition(review, "EXECUTING", interrupted)
            if saved is None:
                return await self.store.get(admin_id, review_id)
            review = saved
            await self.audit(review)
        if review.status != "UNKNOWN":
            return review
        client = self.client_for(admin_id)
        async with client.connection():
            return await self.reconcile(review, client)

    async def recover_interrupted(self) -> None:
        for admin_id, review_id in await self.store.interrupted(self.settings.after_sale_execution_timeout_seconds):
            try:
                await self.refresh(admin_id, review_id)
            except Exception as error:
                logger.warning("After-sale review recovery failed: review=%s error=%s", review_id, type(error).__name__)

    async def execute(self, review: AfterSaleReview, automatic: bool, client: McpToolClient | None = None) -> AfterSaleReview:
        executing = review.model_copy(update={
            "status": "EXECUTING",
            "startedAt": datetime.now(timezone.utc).isoformat(),
            "message": "正在执行售后审核。",
        })
        saved = await self.store.transition(review, review.status, executing)
        if saved is None:
            return await self.store.get(review.adminId, review.reviewId)
        review = saved
        try:
            await self.audit(review, required=True)
        except HTTPException:
            return await self.finish(review, "FAILED", "审核审计暂不可用，本次未执行售后操作。", review.summary)
        attempted = review.model_copy(update={"attempted": True})
        attempted_saved = await self.store.transition(review, "EXECUTING", attempted)
        if attempted_saved is None:
            return await self.store.get(review.adminId, review.reviewId)
        review = attempted_saved
        mcp = client or self.client_for(review.adminId)
        async with mcp.connection():
            try:
                result = await mcp.call_tool("executeAfterSaleReview", {
                    "reviewId": review.reviewId,
                    "afterSaleId": review.afterSaleId,
                    "expectedVersion": review.afterSaleVersion,
                    "decision": review.decision,
                    "automatic": automatic,
                })
                if not isinstance(result, dict):
                    raise ValueError("Invalid execution result")
                recorded = review.model_copy(update={"result": result, "message": "售后操作已调用，正在复核。"})
                review = await self.store.transition(review, "EXECUTING", recorded) or recorded
                await self.audit(review)
            except Exception as error:
                logger.warning("After-sale execution needs reconciliation: %s", type(error).__name__)
            return await self.reconcile(review, mcp)

    async def reconcile(self, review: AfterSaleReview, client: McpToolClient) -> AfterSaleReview:
        try:
            result = await client.call_tool("getAfterSaleReviewResult", {"afterSaleId": review.afterSaleId})
            expected = "COMPLETED" if review.decision == "APPROVE" else "REJECTED"
            completed = (
                result.get("status") == expected
                and (review.decision != "APPROVE" or result.get("refundStatus") == "SUCCESS")
                and (review.decision != "REJECT" or not result.get("refundStatus"))
            )
            if completed:
                return await self.finish(
                    review,
                    "SUCCEEDED",
                    "售后审核及结果复核已完成。",
                    review.summary + " 处理结果已复核。",
                    result,
                )
            return await self.finish(review, "UNKNOWN", "操作已发起，业务处理尚未完成，请稍后复核。", review.summary, result)
        except Exception as error:
            logger.warning("After-sale reconciliation failed: %s", type(error).__name__)
            return await self.finish(review, "UNKNOWN", "操作结果暂时无法确认，请刷新复核，不要重复提交。", review.summary)

    async def finish(
        self,
        review: AfterSaleReview,
        status: str,
        message: str,
        summary: str,
        result: dict[str, Any] | None = None,
    ) -> AfterSaleReview:
        if review.status == status and review.message == message and review.summary == summary and (result is None or result == review.result):
            return review
        updated = review.model_copy(update={
            "status": status,
            "message": message,
            "summary": summary,
            "result": result if result is not None else review.result,
        })
        saved = await self.store.transition(review, review.status, updated)
        review = saved or await self.store.get(review.adminId, review.reviewId)
        await self.audit(review)
        return review

    async def audit(self, review: AfterSaleReview, required: bool = False) -> None:
        client = self.client_for(review.adminId)
        try:
            await client.call_tool("recordAfterSaleReview", {
                "adminId": review.adminId,
                "requestJson": json.dumps({
                    "reviewId": review.reviewId,
                    "afterSaleId": review.afterSaleId,
                    "afterSaleVersion": review.afterSaleVersion,
                    "mode": review.mode,
                    "status": review.status,
                    "decision": review.decision,
                    "summary": review.summary[:500],
                    "analysis": review.analysis,
                    "critic": review.critic,
                    "rules": review.rules,
                    "result": review.result,
                    "message": review.message[:500],
                }, ensure_ascii=False),
            })
        except Exception as error:
            logger.warning("Persistent after-sale audit unavailable: review=%s error=%s", review.reviewId, type(error).__name__)
            if required:
                raise HTTPException(status_code=503, detail="审核审计暂不可用，请稍后重试。") from error

    async def audit_timeline(self, admin_id: int, review_id: str) -> list[dict[str, Any]]:
        review = await self.store.get(admin_id, review_id)
        client = self.client_for(review.adminId)
        result = await client.call_tool("getAfterSaleReviewAudit", {"reviewId": review.reviewId, "adminId": admin_id})
        if isinstance(result, dict):
            records = result.get("records", [])
            return records if isinstance(records, list) else []
        return result if isinstance(result, list) else []

    def client_for(self, admin_id: int) -> McpToolClient:
        return self.client or McpToolClient(self.settings, admin_id)

    def route(self, context: dict[str, Any], analysis: dict[str, Any], critic: dict[str, Any], error: bool) -> str:
        if error or not analysis or critic.get("verdict") != "PASS" or critic.get("summaryQuality") != "GOOD":
            return "MANUAL"
        if analysis.get("clarity") != "CLEAR" or not analysis.get("evidenceRefs"):
            return "MANUAL"
        policy = context["policyRecommendation"]
        suggested = analysis.get("suggestedDecision")
        if policy == "REJECT":
            if suggested == "REJECT" and analysis.get("consistency") in {"CONSISTENT", "CONFLICT"}:
                return "REJECT"
            return "MANUAL"
        if analysis.get("consistency") != "CONSISTENT" or analysis.get("riskFlags"):
            return "MANUAL"
        if policy == "APPROVE":
            if suggested == "APPROVE" and analysis.get("reasonCategory") == "NO_LONGER_NEEDED":
                return "APPROVE"
            return "MANUAL"
        if policy == "REJECT" and suggested == "REJECT":
            return "REJECT"
        return "MANUAL"

    def fallback_analysis(self) -> dict[str, Any]:
        return {
            "reasonCategory": "OTHER",
            "consistency": "UNKNOWN",
            "clarity": "UNCLEAR",
            "riskFlags": ["MODEL_UNAVAILABLE"],
            "suggestedDecision": "MANUAL",
            "summary": "AI 分析暂不可用，请人工核对售后申请。",
            "evidenceRefs": [],
        }

    def fallback_summary(self, context: dict[str, Any]) -> str:
        return context.get("rejectReason") or "请人工核对售后申请。"


@lru_cache
def get_after_sale_service() -> AfterSaleAssistantService:
    settings = get_settings()
    return AfterSaleAssistantService(settings, AfterSaleReviewStore(settings), AfterSaleModelService(settings))
