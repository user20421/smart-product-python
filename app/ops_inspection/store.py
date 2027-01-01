import logging
from functools import lru_cache

import redis.asyncio as redis

from app.config import Settings, get_settings
from app.ops_inspection.models import InspectionReport

logger = logging.getLogger("smart_product_python.inspection.store")


class LatestReportStore:

    def __init__(self, settings: Settings):
        self.settings = settings
        self.client = redis.Redis(
            host=settings.redis_host,
            port=settings.redis_port,
            password=settings.redis_password,
            db=settings.redis_database,
            decode_responses=True,
            socket_connect_timeout=2,
            socket_timeout=2,
        )
        self.fallback: dict[int, InspectionReport] = {}

    async def save(self, report: InspectionReport) -> None:
        self.fallback[report.requestedBy] = report
        try:
            await self.client.set(
                self.key(report.requestedBy),
                report.model_dump_json(),
                ex=self.settings.inspection_report_ttl_seconds,
            )
        except Exception as error:
            logger.warning("Inspection report cache write failed: %s", type(error).__name__)

    async def latest(self, admin_id: int) -> InspectionReport | None:
        try:
            value = await self.client.get(self.key(admin_id))
            if value:
                return InspectionReport.model_validate_json(value)
        except Exception as error:
            logger.warning("Inspection report cache read failed: %s", type(error).__name__)
        return self.fallback.get(admin_id)

    def key(self, admin_id: int) -> str:
        return f"ops:inspection:latest:{admin_id}"


@lru_cache
def get_report_store() -> LatestReportStore:
    return LatestReportStore(get_settings())
