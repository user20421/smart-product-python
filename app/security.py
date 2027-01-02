import hmac

from fastapi import HTTPException

from app.config import get_settings


def verify_internal_token(supplied_token: str) -> None:
    expected = get_settings().internal_service_token
    if not expected or not supplied_token or not hmac.compare_digest(expected, supplied_token):
        raise HTTPException(status_code=401, detail="内部服务身份验证失败")


def require_admin_id(admin_id: int | None) -> int:
    if admin_id is None or admin_id <= 0:
        raise HTTPException(status_code=403, detail="仅管理员可以使用智能售后助手")
    return admin_id
