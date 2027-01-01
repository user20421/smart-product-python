import json
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException
from redis.exceptions import RedisError

from app.config import Settings
from app.ops_inspection.action_models import InspectionAction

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
redis.call('SET', KEYS[1], cjson.encode(action), 'PX', ARGV[5])
redis.call('SET', KEYS[2], ARGV[6], 'PX', ARGV[5])
return 1
"""


class InspectionActionStore:

    def __init__(self, settings: Settings):
        import redis.asyncio as redis
        self.client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password,
            db=settings.redis_database,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )

    async def put(self, action: InspectionAction) -> InspectionAction:
        try:
            value = await self.client.eval(
                SAVE_PREVIEW_SCRIPT,
                2,
                self.key(action.actionId),
                self.index_key(action.adminId),
                action.model_dump_json(),
                str(self.pending_ttl_ms(action)),
                action.actionId,
            )
            return InspectionAction.model_validate_json(value)
        except RedisError as error:
            raise self.unavailable() from error

    async def get(self, admin_id: int, action_id: str) -> InspectionAction:
        try:
            value = await self.client.get(self.key(action_id))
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
                3600000,
            )
            return expired or await self.get(admin_id, action_id)
        return action

    async def current_active(self, admin_id: int) -> InspectionAction | None:
        try:
            action_id = await self.client.get(self.index_key(admin_id))
        except RedisError as error:
            raise self.unavailable() from error
        if not action_id:
            return None
        action = await self.get(admin_id, action_id)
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
    ) -> InspectionAction | None:
        try:
            result = await self.client.eval(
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
            )
        except RedisError as error:
            raise self.unavailable() from error
        return await self.get(admin_id, action_id) if result == 1 else None

    def key(self, action_id: str) -> str:
        return f"ops:inspection:action:{action_id}"

    def index_key(self, admin_id: int) -> str:
        return f"ops:inspection:action:index:{admin_id}"

    def pending_ttl_ms(self, action: InspectionAction) -> int:
        remaining = (datetime.fromisoformat(action.expiresAt) - datetime.now(timezone.utc)).total_seconds()
        return max(1000, int(remaining * 1000)) + 3600000

    def unavailable(self) -> HTTPException:
        return HTTPException(status_code=503, detail="操作状态存储暂不可用，请稍后重试；系统不会自动重放重建。")
