import asyncio
import json
from datetime import datetime, timezone
from typing import Any, Awaitable, TypeVar

from fastapi import HTTPException
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

T = TypeVar("T")

from app.config import Settings
from app.ops_inspection.action_models import InspectionAction
from app.ops_inspection.audit import InspectionAuditClient

SAVE_PREVIEW_SCRIPT = """
local currentId = redis.call('GET', KEYS[2])
if currentId then
    local currentValue = redis.call('GET', 'ops:inspection:action:' .. currentId)
    if currentValue then
        local current = cjson.decode(currentValue)
        if current.status == 'PENDING' or current.status == 'EXECUTING' or current.status == 'UNKNOWN' then
            return currentValue
        end
    end
end
redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
redis.call('SET', KEYS[2], ARGV[3], 'PX', ARGV[2])
return ARGV[1]
"""

TRANSITION_SCRIPT = """
local value = redis.call('GET', KEYS[1])
if not value then
    return 0
end
local action = cjson.decode(value)
if action.status ~= ARGV[1] or tostring(action.adminId) ~= ARGV[2] then
    return 0
end
action.status = ARGV[3]
action.message = ARGV[4]
if ARGV[7] ~= '' then
    action.preview = cjson.decode(ARGV[7])
end
if ARGV[8] ~= '' then
    action.startedAt = ARGV[8]
end
if ARGV[9] == 'true' then
    action.attempted = true
end
if ARGV[10] ~= '' then
    action.result = cjson.decode(ARGV[10])
end
redis.call('SET', KEYS[1], cjson.encode(action), 'PX', ARGV[5])
redis.call('SET', KEYS[2], ARGV[6], 'PX', ARGV[5])
return 1
"""


class InspectionActionStore:

    def __init__(self, settings: Settings, audit: InspectionAuditClient | None = None):
        import redis.asyncio as redis
        self.settings = settings
        self.audit = audit
        self.client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password,
            db=settings.redis_database,
            decode_responses=True,
            socket_connect_timeout=1,
            socket_timeout=1,
            retry=Retry(NoBackoff(), 0),
        )

    async def put(self, action: InspectionAction) -> InspectionAction:
        try:
            value = await self.execute(self.client.eval(
                SAVE_PREVIEW_SCRIPT,
                2,
                self.key(action.actionId),
                self.index_key(action.adminId),
                action.model_dump_json(),
                str(self.pending_ttl_ms(action)),
                action.actionId,
            ))
            saved = InspectionAction.model_validate_json(value)
            if saved.actionId == action.actionId:
                await self.record_audit(saved)
            return saved
        except RedisError as error:
            raise self.unavailable() from error

    async def get(self, admin_id: int, action_id: str) -> InspectionAction:
        try:
            value = await self.execute(self.client.get(self.key(action_id)))
        except RedisError as error:
            raise self.unavailable() from error
        if not value:
            raise HTTPException(status_code=404, detail="操作不存在或已失效")
        action = InspectionAction.model_validate_json(value)
        if action.adminId != admin_id:
            raise HTTPException(status_code=404, detail="操作不存在或已失效")
        if action.status == "PENDING" and datetime.now(timezone.utc) > datetime.fromisoformat(action.expiresAt):
            expired = await self.transition(
                admin_id,
                action_id,
                "PENDING",
                "EXPIRED",
                "操作预览已过期，请重新生成。",
                self.result_ttl_ms(),
            )
            return expired or await self.get(admin_id, action_id)
        return action

    async def current_active(self, admin_id: int) -> InspectionAction | None:
        try:
            action_id = await self.execute(self.client.get(self.index_key(admin_id)))
        except RedisError as error:
            raise self.unavailable() from error
        if not action_id:
            return None
        try:
            action = await self.get(admin_id, action_id)
        except HTTPException as error:
            if error.status_code == 404:
                return None
            raise
        return action if action.status in {"PENDING", "EXECUTING", "UNKNOWN"} else None

    async def transition(
        self,
        admin_id: int,
        action_id: str,
        expected: str,
        target: str,
        message: str,
        ttl_ms: int,
        preview: dict[str, Any] | None = None,
        started_at: str | None = None,
        attempted: bool = False,
        result: dict[str, Any] | None = None,
    ) -> InspectionAction | None:
        try:
            changed = await self.execute(self.client.eval(
                TRANSITION_SCRIPT,
                2,
                self.key(action_id),
                self.index_key(admin_id),
                expected,
                str(admin_id),
                target,
                message,
                str(ttl_ms),
                action_id,
                json.dumps(preview, ensure_ascii=False) if preview is not None else "",
                started_at or "",
                "true" if attempted else "",
                json.dumps(result, ensure_ascii=False) if result is not None else "",
            ))
        except RedisError as error:
            raise self.unavailable() from error
        if changed != 1:
            return None
        action = await self.get(admin_id, action_id)
        if target != expected or attempted or result is not None:
            await self.record_audit(action)
        return action

    async def interrupted(self, timeout_seconds: int) -> list[tuple[int, str]]:
        interrupted = []
        try:
            async with asyncio.timeout(self.settings.inspection_action_redis_timeout_seconds):
                async for key in self.client.scan_iter("ops:inspection:action:*", count=100):
                    if key.startswith("ops:inspection:action:index:"):
                        continue
                    value = await self.client.get(key)
                    if not value:
                        continue
                    try:
                        action = InspectionAction.model_validate_json(value)
                    except (ValueError, TypeError):
                        continue
                    if action.status == "EXECUTING" and self.stale(action, timeout_seconds):
                        interrupted.append((action.adminId, action.actionId))
            return interrupted
        except (RedisError, TimeoutError) as error:
            raise self.unavailable() from error

    async def execute(self, operation: Awaitable[T]) -> T:
        try:
            async with asyncio.timeout(self.settings.inspection_action_redis_timeout_seconds):
                return await operation
        except (RedisError, TimeoutError) as error:
            raise self.unavailable() from error

    def stale(self, action: InspectionAction, timeout_seconds: int) -> bool:
        if not action.startedAt:
            return True
        elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(action.startedAt)
        return elapsed.total_seconds() > timeout_seconds

    def key(self, action_id: str) -> str:
        return f"ops:inspection:action:{action_id}"

    def index_key(self, admin_id: int) -> str:
        return f"ops:inspection:action:index:{admin_id}"

    def pending_ttl_ms(self, action: InspectionAction) -> int:
        remaining = (datetime.fromisoformat(action.expiresAt) - datetime.now(timezone.utc)).total_seconds()
        return max(1000, int(remaining * 1000)) + self.result_ttl_ms()

    def result_ttl_ms(self) -> int:
        return self.settings.inspection_action_result_ttl_seconds * 1000

    async def record_audit(self, action: InspectionAction) -> None:
        if self.audit:
            await self.audit.record(action)

    def unavailable(self) -> HTTPException:
        return HTTPException(status_code=503, detail="操作状态存储暂不可用，请稍后重试；系统不会自动重放重建。")
