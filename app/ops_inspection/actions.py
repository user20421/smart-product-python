import logging
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from app.config import Settings, get_settings
from app.ops_inspection.action_models import InspectionAction
from app.ops_inspection.action_store import InspectionActionStore
from app.ops_inspection.mcp import McpInspectionClient

logger = logging.getLogger("smart_product_python.inspection.actions")


class InspectionActionService:

    def __init__(self, settings: Settings, store: InspectionActionStore, client: McpInspectionClient | None = None):
        self.settings = settings
        self.store = store
        self.client = client

    async def prepare(self, admin_id: int) -> InspectionAction:
        active = await self.store.current_active(admin_id)
        if active:
            return active
        payload = self.validate_consistency(await self.client_for(admin_id).call_tool("searchConsistency", {}))
        preview = self.evaluate(payload)
        if preview["status"] == "NO_ACTION":
            return InspectionAction(
                actionId="",
                adminId=admin_id,
                type="REINDEX",
                status="NO_ACTION",
                message=preview["message"],
                preview=payload,
                createdAt="",
                expiresAt="",
            )
        now = datetime.now(timezone.utc)
        action = InspectionAction(
            actionId=uuid.uuid4().hex,
            adminId=admin_id,
            type="REINDEX",
            status="PENDING",
            message=preview["message"],
            preview=payload,
            createdAt=now.isoformat(),
            expiresAt=(now + timedelta(minutes=5)).isoformat(),
        )
        return await self.store.put(action)

    async def confirm(self, admin_id: int, action_id: str) -> InspectionAction:
        action = await self.store.get(admin_id, action_id)
        if action.status != "PENDING":
            return action
        started = await self.store.transition(
            admin_id,
            action_id,
            "PENDING",
            "EXECUTING",
            "正在重建索引，请稍候。",
            3600000,
        )
        if started is None:
            return await self.store.get(admin_id, action_id)
        action = started
        try:
            current = self.validate_consistency(await self.client_for(admin_id).call_tool("searchConsistency", {}))
        except Exception as error:
            logger.warning("Index rebuild preflight failed: %s", type(error).__name__)
            return await self.finish(action, "FAILED", "执行前状态检查失败，本次未执行重建，请稍后重新预览。")
        if current["backend"] != "elasticsearch":
            return await self.finish(action, "CANCELLED", "当前搜索后端无需重建。")
        if current["outboxPendingCount"] > 0:
            return await self.finish(action, "FAILED", "商品事件尚未同步完成，本次未执行重建，请稍后重新预览。")
        if current["difference"] == 0:
            return await self.finish(action, "CANCELLED", "索引当前已一致，无需执行重建。")
        try:
            await self.client_for(admin_id).call_tool("reindexProducts", {})
        except Exception as error:
            logger.warning("Index rebuild invocation failed: %s", type(error).__name__)
        return await self.reconcile(action)

    async def cancel(self, admin_id: int, action_id: str) -> InspectionAction:
        action = await self.store.get(admin_id, action_id)
        if action.status != "PENDING":
            return action
        cancelled = await self.store.transition(
            admin_id,
            action_id,
            "PENDING",
            "CANCELLED",
            "操作已取消，未执行重建。",
            3600000,
        )
        return cancelled or await self.store.get(admin_id, action_id)

    async def refresh(self, admin_id: int, action_id: str) -> InspectionAction:
        action = await self.store.get(admin_id, action_id)
        if action.status != "UNKNOWN":
            return action
        return await self.reconcile(action)

    async def reconcile(self, action: InspectionAction) -> InspectionAction:
        try:
            current = self.validate_consistency(await self.client_for(action.adminId).call_tool("searchConsistency", {}))
            if current["backend"] == "elasticsearch" and current["difference"] == 0 and current["outboxPendingCount"] == 0:
                return await self.finish(action, "SUCCEEDED", "索引重建与复核已完成。", current)
            return await self.finish(action, "UNKNOWN", "重建已调用，索引仍在同步，请稍后复检。", current)
        except Exception as error:
            logger.warning("Index rebuild reconciliation failed: %s", type(error).__name__)
            return await self.finish(action, "UNKNOWN", "重建结果暂时无法确认，请刷新结果或到商品页核对。")

    async def finish(self, action: InspectionAction, status: str, message: str, preview: dict[str, Any] | None = None) -> InspectionAction:
        finished = await self.store.transition(
            action.adminId,
            action.actionId,
            action.status,
            status,
            message,
            3600000,
            preview,
        )
        return finished or await self.store.get(action.adminId, action.actionId)

    def validate_consistency(self, payload: dict[str, Any]) -> dict[str, Any]:
        numeric_fields = ("mysqlOnShelfCount", "elasticsearchDocumentCount", "difference", "outboxPendingCount")
        if not isinstance(payload.get("backend"), str) or any(type(payload.get(field)) is not int for field in numeric_fields):
            raise ValueError("Invalid search consistency response")
        return payload

    def evaluate(self, payload: dict[str, Any]) -> dict[str, str]:
        if payload.get("backend") != "elasticsearch":
            return {"status": "NO_ACTION", "message": "当前未启用 Elasticsearch，无需重建索引。"}
        if payload.get("outboxPendingCount", 0) > 0:
            return {"status": "NO_ACTION", "message": "商品事件仍在同步，请先等待 Outbox 和消费队列追平。"}
        if payload.get("difference", 0) == 0:
            return {"status": "NO_ACTION", "message": "MySQL 与 ES 当前一致，无需重建索引。"}
        return {"status": "PENDING", "message": "确认后将从 MySQL 全量重建商品索引，请确认是否继续。"}

    def client_for(self, admin_id: int) -> McpInspectionClient:
        return self.client or McpInspectionClient(self.settings, admin_id)


@lru_cache
def get_action_service() -> InspectionActionService:
    settings = get_settings()
    return InspectionActionService(settings, InspectionActionStore(settings))
