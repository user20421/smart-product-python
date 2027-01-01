import asyncio
import logging

from app.config import Settings
from app.ops_inspection.service import InspectionService

logger = logging.getLogger("smart_product_python.inspection.scheduler")


class InspectionScheduler:

    def __init__(self, settings: Settings, service: InspectionService):
        self.settings = settings
        self.service = service
        self.task: asyncio.Task | None = None

    def start(self) -> None:
        if not self.settings.inspection_schedule_enabled:
            logger.info("Inspection scheduler is disabled")
            return
        if self.task and not self.task.done():
            return
        self.task = asyncio.create_task(self._loop(), name="ops-inspection-scheduler")
        logger.info("Inspection scheduler started")

    async def stop(self) -> None:
        if not self.task:
            return
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        logger.info("Inspection scheduler stopped")

    async def _loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(max(0.01, self.settings.inspection_schedule_initial_delay_seconds)
                                    if self.settings.inspection_schedule_initial_delay_seconds >= 0
                                    else self.settings.inspection_schedule_interval_seconds)
                if not self.settings.inspection_schedule_enabled:
                    break
                try:
                    report = await self.service.run(self.settings.inspection_admin_id)
                    logger.info("Scheduled inspection completed: %s", report.status)
                except Exception as error:
                    logger.warning("Scheduled inspection failed: %s", type(error).__name__)
                await asyncio.sleep(max(0.01, self.settings.inspection_schedule_interval_seconds))
        except asyncio.CancelledError:
            return
