import asyncio
import logging
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo
from typing import Any

from langchain_core.callbacks import AsyncCallbackHandler
from redis.exceptions import RedisError

from app.config import Settings, get_settings

logger = logging.getLogger("smart_product_python.after_sales.usage")


class ModelUsageCollector(AsyncCallbackHandler):
    def __init__(self):
        self.input_tokens = 0
        self.output_tokens = 0

    async def on_llm_end(self, response: Any, **kwargs: Any) -> None:
        for choices in getattr(response, "generations", []):
            for generation in choices:
                usage = getattr(getattr(generation, "message", None), "usage_metadata", None) or {}
                self.input_tokens += int(usage.get("input_tokens", 0) or 0)
                self.output_tokens += int(usage.get("output_tokens", 0) or 0)
        if self.input_tokens == 0 and self.output_tokens == 0:
            usage = (getattr(response, "llm_output", None) or {}).get("token_usage", {})
            self.input_tokens += int(usage.get("prompt_tokens", 0) or 0)
            self.output_tokens += int(usage.get("completion_tokens", 0) or 0)


class AfterSaleUsageStore:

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
        )

    async def record(self, usage: ModelUsageCollector, failed: bool) -> None:
        try:
            async with asyncio.timeout(self.settings.redis_timeout_seconds):
                async with self.client.pipeline(transaction=True) as pipeline:
                    pipeline.hincrby(self.daily_key(), "calls", 1)
                    pipeline.hincrby(self.daily_key(), "failedCalls", int(failed))
                    pipeline.hincrby(self.daily_key(), "inputTokens", usage.input_tokens)
                    pipeline.hincrby(self.daily_key(), "outputTokens", usage.output_tokens)
                    pipeline.expire(self.daily_key(), 172800)
                    await pipeline.execute()
        except (RedisError, TimeoutError) as error:
            logger.warning("Model usage recording is unavailable: %s", type(error).__name__)

    async def daily(self) -> dict[str, int | bool]:
        try:
            async with asyncio.timeout(self.settings.redis_timeout_seconds):
                values = await self.client.hgetall(self.daily_key())
            return {
                "available": True,
                "calls": int(values.get("calls", 0)),
                "failedCalls": int(values.get("failedCalls", 0)),
                "inputTokens": int(values.get("inputTokens", 0)),
                "outputTokens": int(values.get("outputTokens", 0)),
            }
        except (RedisError, TimeoutError):
            return {"available": False, "calls": 0, "failedCalls": 0, "inputTokens": 0, "outputTokens": 0}

    def daily_key(self) -> str:
        return f"after-sale:assistant:model-daily:{datetime.now(ZoneInfo('Asia/Shanghai')).date()}"


@lru_cache
def get_after_sale_usage_store() -> AfterSaleUsageStore:
    return AfterSaleUsageStore(get_settings())
