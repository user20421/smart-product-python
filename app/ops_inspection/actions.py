import logging
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from fastapi import HTTPException

from app.config import Settings, get_settings
from app.ops_inspection.action_models import InspectionAction
from app.ops_inspection.action_store import InspectionActionStore
from app.ops_inspection.audit import InspectionAuditClient
from app.ops_inspection.mcp import McpInspectionClient, McpToolError

logger = logging.getLogger("smart_product_python.inspection.actions")


class InspectionActionService:

    def __init__(
        self,
        settings: Settings,
        store: InspectionActionStore,
        client: McpInspectionClient | None = None,
        audit: InspectionAuditClient | None = None,
    ):
        self.settings = settings
        self.store = store
        self.client = client
        self.audit = audit

    async def prepare(self, admin_id: int) -> InspectionAction:
        active = await self.store.current_active(admin_id)
        if active:
            return await self.refresh(admin_id, active.actionId) if active.status in {"EXECUTING", "UNKNOWN"} else active
        client = self.client_for(admin_id)
        try:
            async with client.connection():
                payload = self.validate_consistency(await client.call_tool("searchConsistency", {}))
        except McpToolError as error:
            logger.warning("Index preview is unavailable: %s", type(error).__name__)
            raise HTTPException(status_code=503, detail="索引一致性检查暂不可用，请稍后重试。") from error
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
            expiresAt=(now + timedelta(seconds=self.settings.inspection_action_preview_seconds)).isoformat(),
        )
        return await self.store.put(action)

    async def current(self, admin_id: int) -> InspectionAction | None:
        action = await self.store.current_active(admin_id)
        if action is None:
            return None
        return await self.refresh(admin_id, action.actionId)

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
            self.store.result_ttl_ms(),
            started_at=datetime.now(timezone.utc).isoformat(),
        )
        if started is None:
            return await self.store.get(admin_id, action_id)
        action = started
        client = self.client_for(admin_id)
        async with client.connection():
            try:
                current = self.validate_consistency(await client.call_tool("searchConsistency", {}))
            except Exception as error:
                logger.warning("Index rebuild preflight failed: %s", type(error).__name__)
                return await self.finish(action, "FAILED", "执行前状态检查失败，本次未执行重建，请稍后重新预览。")
            if current["backend"] != "elasticsearch":
                return await self.finish(action, "CANCELLED", "当前搜索后端无需重建。")
            if current["outboxPendingCount"] > 0:
                return await self.finish(action, "FAILED", "商品事件尚未同步完成，本次未执行重建，请稍后重新预览。")
            if current["difference"] == 0 and current.get("sampleMismatchCount", 0) == 0:
                return await self.finish(action, "CANCELLED", "索引当前已一致，无需执行重建。")
            try:
                await self.require_audit(action)
            except HTTPException:
                return await self.finish(action, "FAILED", "操作审计暂不可用，本次未执行重建，请稍后重新预览。")
            attempted = await self.store.transition(
                admin_id,
                action_id,
                "EXECUTING",
                "EXECUTING",
                "正在调用索引重建。",
                self.store.result_ttl_ms(),
                attempted=True,
            )
            if attempted is None:
                return await self.store.get(admin_id, action_id)
            action = attempted
            try:
                result = await client.call_tool("reindexProducts", {})
                recorded = await self.store.transition(
                    admin_id,
                    action_id,
                    "EXECUTING",
                    "EXECUTING",
                    "重建已调用，正在复核。",
                    self.store.result_ttl_ms(),
                    result=result,
                )
                action = recorded or action
            except Exception as error:
                logger.warning("Index rebuild invocation failed: %s", type(error).__name__)
            return await self.reconcile(action, client)

    async def cancel(self, admin_id: int, action_id: str) -> InspectionAction:
        action = await self.store.get(admin_id, action_id)
        if action.status == "PENDING":
            message = "操作已取消，未执行重建。"
        elif action.status == "UNKNOWN":
            message = "已关闭结果未知的操作，未自动重放重建；可重新生成预览。"
        else:
            return action
        cancelled = await self.store.transition(
            admin_id,
            action_id,
            action.status,
            "CANCELLED",
            message,
            self.store.result_ttl_ms(),
        )
        return cancelled or await self.store.get(admin_id, action_id)

    async def refresh(self, admin_id: int, action_id: str) -> InspectionAction:
        action = await self.store.get(admin_id, action_id)
        if action.status == "EXECUTING":
            if not self.store.stale(action, self.settings.inspection_action_execution_timeout_seconds):
                return action
            interrupted = await self.store.transition(
                admin_id,
                action_id,
                "EXECUTING",
                "UNKNOWN",
                "检测到执行中断，正在进行只读复检。",
                self.store.result_ttl_ms(),
            )
            if interrupted is None:
                return await self.store.get(admin_id, action_id)
            action = interrupted
        if action.status != "UNKNOWN":
            return action
        client = self.client_for(admin_id)
        async with client.connection():
            return await self.reconcile(action, client)

    async def recover_interrupted(self) -> None:
        for admin_id, action_id in await self.store.interrupted(self.settings.inspection_action_execution_timeout_seconds):
            try:
                await self.refresh(admin_id, action_id)
            except Exception as error:
                logger.warning("Interrupted action recovery failed: action=%s error=%s", action_id, type(error).__name__)

    async def reconcile(self, action: InspectionAction, client: McpInspectionClient) -> InspectionAction:
        try:
            current = self.validate_consistency(await client.call_tool("searchConsistency", {}))
            if self.consistent(current):
                return await self.finish(action, "SUCCEEDED", "索引当前一致，操作复检已完成。", current)
            if not action.attempted:
                return await self.finish(action, "FAILED", "执行在调用重建前中断，本次未执行，请重新生成预览。", current)
            return await self.finish(action, "UNKNOWN", "重建已调用，索引仍在同步，请稍后复检。", current)
        except Exception as error:
            logger.warning("Index rebuild reconciliation failed: %s", type(error).__name__)
            return await self.finish(action, "UNKNOWN", "重建结果暂时无法确认，请刷新结果或到商品页核对。")

    async def finish(
        self,
        action: InspectionAction,
        status: str,
        message: str,
        preview: dict[str, Any] | None = None,
    ) -> InspectionAction:
        finished = await self.store.transition(
            action.adminId,
            action.actionId,
            action.status,
            status,
            message,
            self.store.result_ttl_ms(),
            preview,
        )
        return finished or await self.store.get(action.adminId, action.actionId)

    async def require_audit(self, action: InspectionAction) -> None:
        if self.audit:
            await self.audit.record(action, required=True)

    def validate_consistency(self, payload: dict[str, Any]) -> dict[str, Any]:
        numeric_fields = ("mysqlOnShelfCount", "elasticsearchDocumentCount", "difference", "outboxPendingCount")
        optional_fields = ("sampleCheckedCount", "sampleMismatchCount")
        if not isinstance(payload.get("backend"), str) or any(type(payload.get(field)) is not int for field in numeric_fields):
            raise ValueError("Invalid search consistency response")
        if any(type(payload.get(field, 0)) is not int for field in optional_fields):
            raise ValueError("Invalid search sample response")
        if "sampleMismatches" in payload and not isinstance(payload["sampleMismatches"], list):
            raise ValueError("Invalid search mismatch response")
        return payload

    def consistent(self, payload: dict[str, Any]) -> bool:
        return (
            payload["backend"] == "elasticsearch"
            and payload["difference"] == 0
            and payload["outboxPendingCount"] == 0
            and payload.get("sampleMismatchCount", 0) == 0
        )

    def evaluate(self, payload: dict[str, Any]) -> dict[str, str]:
        if payload.get("backend") != "elasticsearch":
            return {"status": "NO_ACTION", "message": "当前未启用 Elasticsearch，无需重建索引。"}
        if payload.get("outboxPendingCount", 0) > 0:
            return {"status": "NO_ACTION", "message": "商品事件仍在同步，请先等待 Outbox 和消费队列追平。"}
        if self.consistent(payload):
            return {"status": "NO_ACTION", "message": "MySQL 与 ES 当前一致，无需重建索引。"}
        return {"status": "PENDING", "message": "确认后将从 MySQL 全量重建商品索引，请确认是否继续。"}

    def client_for(self, admin_id: int) -> McpInspectionClient:
        return self.client or McpInspectionClient(self.settings, admin_id)


@lru_cache
def get_action_service() -> InspectionActionService:
    settings = get_settings()
    audit = InspectionAuditClient(settings)
    return InspectionActionService(settings, InspectionActionStore(settings, audit), audit=audit)
