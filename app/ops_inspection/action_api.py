from fastapi import APIRouter, Header

from app.ops_inspection.actions import get_action_service
from app.security import require_admin_id, verify_internal_token

router = APIRouter(prefix="/api/agent/inspections/actions", tags=["inspection-actions"])


@router.post("/reindex/prepare")
async def prepare_reindex(
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    action = await get_action_service().prepare(admin_id)
    return action.model_dump(mode="json", exclude={"adminId"})


@router.post("/{action_id}/confirm")
async def confirm_action(
    action_id: str,
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    action = await get_action_service().confirm(admin_id, action_id)
    return action.model_dump(mode="json", exclude={"adminId"})


@router.post("/{action_id}/cancel")
async def cancel_action(
    action_id: str,
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    action = await get_action_service().cancel(admin_id, action_id)
    return action.model_dump(mode="json", exclude={"adminId"})


@router.get("/current")
async def current_action(
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    action = await get_action_service().current(admin_id)
    return action.model_dump(mode="json", exclude={"adminId"}) if action else None


@router.get("/{action_id}")
async def get_action(
    action_id: str,
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    action = await get_action_service().refresh(admin_id, action_id)
    return action.model_dump(mode="json", exclude={"adminId"})
