from fastapi import APIRouter, Header

from app.ops_inspection.service import get_inspection_service
from app.security import require_admin_id, verify_internal_token

router = APIRouter(prefix="/api/agent/inspections", tags=["inspection"])


@router.post("/run")
async def run_inspection(
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    report = await get_inspection_service().run(admin_id, include_summary=True)
    return report.model_dump(mode="json")


@router.get("/latest")
async def latest_inspection(
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    report = await get_inspection_service().latest(admin_id)
    return report.model_dump(mode="json") if report else None
