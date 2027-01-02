import asyncio
from datetime import datetime, timezone
from typing import Awaitable, TypeVar
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from app.after_sales.models import AfterSaleReview
from app.config import Settings

T = TypeVar("T")
ACTIVE_STATUSES = {"ANALYZING", "DECIDED", "WAITING_ADMIN", "EXECUTING", "UNKNOWN"}

SAVE_SCRIPT = """
local currentId = redis.call('GET', KEYS[2])
if currentId then
    local currentValue = redis.call('GET', 'after-sale:assistant:review:' .. currentId)
    if currentValue then
        local current = cjson.decode(currentValue)
        if current.status == 'ANALYZING' or current.status == 'DECIDED' or current.status == 'WAITING_ADMIN'
            or current.status == 'EXECUTING' or current.status == 'UNKNOWN' then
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
local review = cjson.decode(value)
if review.status ~= ARGV[1] or tostring(review.adminId) ~= ARGV[2] then
    return 0
end
redis.call('SET', KEYS[1], ARGV[3], 'PX', ARGV[4])
redis.call('SET', KEYS[2], ARGV[5], 'PX', ARGV[4])
return 1
"""


class AfterSaleReviewStore:

    def __init__(self, settings: Settings):
        import redis.asyncio as redis
        self.settings = settings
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

    async def put(self, review: AfterSaleReview) -> AfterSaleReview:
        value = await self.execute(self.client.eval(
            SAVE_SCRIPT,
            2,
            self.key(review.reviewId),
            self.sale_key(review.afterSaleId),
            review.model_dump_json(),
            str(self.review_ttl_ms(review)),
            review.reviewId,
        ))
        return AfterSaleReview.model_validate_json(value)

    async def get(self, admin_id: int, review_id: str) -> AfterSaleReview:
        value = await self.execute(self.client.get(self.key(review_id)))
        if not value:
            raise HTTPException(status_code=404, detail="审核记录不存在或已失效")
        review = AfterSaleReview.model_validate_json(value)
        if review.adminId != admin_id:
            raise HTTPException(status_code=404, detail="审核记录不存在或已失效")
        if review.status in {"WAITING_ADMIN", "ANALYZING", "DECIDED"} and self.expired(review):
            target = "EXPIRED" if review.status == "WAITING_ADMIN" else "FAILED"
            updated = review.model_copy(update={
                "status": target,
                "message": "审核预览已过期，请重新发起智能审核。" if target == "EXPIRED" else "分析流程已中断，请重新发起智能审核。",
            })
            expired = await self.transition(review, target, updated)
            return expired or await self.get(admin_id, review_id)
        return review

    async def for_sale(self, admin_id: int, after_sale_id: int) -> AfterSaleReview | None:
        review_id = await self.execute(self.client.get(self.sale_key(after_sale_id)))
        if not review_id:
            return None
        try:
            review = await self.get(admin_id, review_id)
        except HTTPException as error:
            if error.status_code == 404:
                return None
            raise
        return review if review.status in ACTIVE_STATUSES else None

    async def transition(self, current: AfterSaleReview, expected: str, updated: AfterSaleReview) -> AfterSaleReview | None:
        result = await self.execute(self.client.eval(
            TRANSITION_SCRIPT,
            2,
            self.key(current.reviewId),
            self.sale_key(current.afterSaleId),
            expected,
            str(current.adminId),
            updated.model_dump_json(),
            str(self.review_ttl_ms(updated)),
            current.reviewId,
        ))
        return updated if result == 1 else None

    async def interrupted(self, timeout_seconds: int) -> list[tuple[int, str]]:
        result = []
        async with asyncio.timeout(self.settings.redis_timeout_seconds):
            async for key in self.client.scan_iter("after-sale:assistant:review:*", count=100):
                value = await self.client.get(key)
                if not value:
                    continue
                try:
                    review = AfterSaleReview.model_validate_json(value)
                except (ValueError, TypeError):
                    continue
                if review.status == "EXECUTING" and self.stale(review, timeout_seconds):
                    result.append((review.adminId, review.reviewId))
        return result

    def stale(self, review: AfterSaleReview, timeout_seconds: int) -> bool:
        if not review.startedAt:
            return True
        elapsed = datetime.now(timezone.utc) - datetime.fromisoformat(review.startedAt)
        return elapsed.total_seconds() > timeout_seconds

    def expired(self, review: AfterSaleReview) -> bool:
        return datetime.now(timezone.utc) > datetime.fromisoformat(review.expiresAt)

    def review_ttl_ms(self, review: AfterSaleReview) -> int:
        remaining = (datetime.fromisoformat(review.expiresAt) - datetime.now(timezone.utc)).total_seconds()
        return max(1000, int(remaining * 1000)) + 3600000

    async def try_acquire_auto_slot(self) -> bool:
        key = self.daily_auto_key()

        async def acquire() -> bool:
            count = await self.client.incr(key)
            if count == 1:
                await self.client.expire(key, 172800)
            if count > self.settings.after_sale_auto_daily_limit:
                await self.client.decr(key)
                return False
            return True

        return await self.execute(acquire())

    async def auto_slots_used(self) -> int:
        value = await self.execute(self.client.get(self.daily_auto_key()))
        return int(value or 0)

    def daily_auto_key(self) -> str:
        return f"after-sale:assistant:auto-daily:{datetime.now(ZoneInfo('Asia/Shanghai')).date()}"

    def key(self, review_id: str) -> str:
        return f"after-sale:assistant:review:{review_id}"

    def sale_key(self, after_sale_id: int) -> str:
        return f"after-sale:assistant:sale:{after_sale_id}"

    async def execute(self, operation: Awaitable[T]) -> T:
        try:
            async with asyncio.timeout(self.settings.redis_timeout_seconds):
                return await operation
        except (RedisError, TimeoutError) as error:
            raise HTTPException(status_code=503, detail="审核状态存储暂不可用，请稍后重试；系统不会自动重放操作。") from error
