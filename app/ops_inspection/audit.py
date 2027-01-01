import logging

import httpx
from fastapi import HTTPException

from app.config import Settings
from app.ops_inspection.action_models import InspectionAction

logger = logging.getLogger("smart_product_python.inspection.audit")


class InspectionAuditClient:

    def __init__(self, settings: Settings):
        self.settings = settings

    async def record(self, action: InspectionAction, required: bool = False) -> None:
        headers = {
            "X-Internal-Token": self.settings.internal_service_token,
            "X-Internal-Service": self.settings.app_name,
            "X-Admin-Id": str(action.adminId),
        }
        payload = action.model_dump(mode="json", exclude={"adminId"})
        try:
            async with httpx.AsyncClient(timeout=5) as client:
                response = await client.post(
                    f"{self.settings.java_service_url}/api/internal/inspections/audit",
                    headers=headers,
                    json=payload,
                )
                response.raise_for_status()
        except httpx.HTTPError as error:
            logger.warning(
                "Persistent inspection audit unavailable: action=%s status=%s error=%s",
                action.actionId,
                action.status,
                type(error).__name__,
            )
            if required:
                raise HTTPException(status_code=503, detail="操作审计暂不可用，本次未执行重建，请稍后重试。") from error
