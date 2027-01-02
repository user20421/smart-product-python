from typing import Literal

from fastapi import APIRouter, Header

from app.after_sales.models import AfterSaleReview
from app.after_sales.service import get_after_sale_service
from app.security import require_admin_id, verify_internal_token

router = APIRouter(prefix="/api/agent/after-sales", tags=["after-sale-assistant"])


def response(review: AfterSaleReview):
    return review.model_dump(mode="json", exclude={"adminId"})


@router.post("/{after_sale_id}/review")
async def review(
    after_sale_id: int,
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    return response(await get_after_sale_service().review(admin_id, after_sale_id))


@router.get("/reviews/{review_id}")
async def get_review(
    review_id: str,
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    return response(await get_after_sale_service().get(admin_id, review_id))


@router.post("/reviews/{review_id}/confirm")
async def confirm(
    review_id: str,
    decision: Literal["APPROVE", "REJECT"],
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    return response(await get_after_sale_service().confirm(admin_id, review_id, decision))


@router.post("/reviews/{review_id}/cancel")
async def cancel(
    review_id: str,
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    return response(await get_after_sale_service().cancel(admin_id, review_id))


@router.get("/reviews/{review_id}/audit")
async def audit(
    review_id: str,
    x_internal_token: str = Header(default=""),
    x_admin_id: int | None = Header(default=None),
):
    verify_internal_token(x_internal_token)
    admin_id = require_admin_id(x_admin_id)
    return await get_after_sale_service().audit_timeline(admin_id, review_id)
