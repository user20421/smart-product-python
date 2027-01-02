import asyncio
import logging
from functools import lru_cache

from app.after_sales.service import AfterSaleAssistantService, get_after_sale_service
from app.config import Settings, get_settings
from app.mcp_client import McpToolClient

logger = logging.getLogger("smart_product_python.after_sales.scheduler")


class AfterSaleAutoScheduler:

    def __init__(self, settings: Settings, service: AfterSaleAssistantService):
        self.settings = settings
        self.service = service
        self.client = McpToolClient(settings, settings.after_sale_auto_admin_id)
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task | None = None

    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if not self.settings.after_sale_auto_scheduler_enabled or self._task:
            return
        self._task = asyncio.create_task(self._run(), name="after-sale-auto-scheduler")

    async def stop(self) -> None:
        self._stop_event.set()
        if not self._task:
            return
        self._task.cancel()
        try:
            await self._task
        except asyncio.CancelledError:
            pass
        self._task = None

    async def run_once(self) -> str:
        async with self.client.connection():
            setting = await self.client.call_tool("getAfterSaleAssistantSettings", {})
            mode = setting.get("mode", "DISABLED")
            if mode not in {"PREVIEW", "ALL_AUTO"}:
                return "DISABLED"
            pending = await self.client.call_tool("getAfterSaleAutomaticPending", {
                "limit": self.settings.after_sale_auto_batch_size,
                "mode": mode,
            })
        after_sale_ids = pending.get("afterSaleIds", [])
        processed = 0
        for after_sale_id in after_sale_ids:
            if self._stop_event.is_set():
                break
            if not await self.service.store.try_acquire_auto_slot():
                return "LIMIT_REACHED"
            try:
                await self.service.review(self.settings.after_sale_auto_admin_id, int(after_sale_id))
                processed += 1
            except Exception as error:
                logger.warning(
                    "Automatic after-sale review failed: sale=%s error=%s",
                    after_sale_id,
                    type(error).__name__,
                )
        return f"PROCESSED:{processed}"

    async def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except Exception as error:
                logger.warning("After-sale automatic cycle failed: %s", type(error).__name__)
            try:
                await asyncio.wait_for(
                    self._stop_event.wait(),
                    timeout=self.settings.after_sale_auto_interval_seconds,
                )
            except TimeoutError:
                pass


@lru_cache
def get_after_sale_scheduler() -> AfterSaleAutoScheduler:
    settings = get_settings()
    return AfterSaleAutoScheduler(settings, get_after_sale_service())
