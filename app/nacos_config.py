import logging
import os

import httpx
import yaml

from app.config import Settings
from app.nacos_auth import NacosAuth

logger = logging.getLogger("smart_product_python.nacos_config")

NACOS_MANAGED_FIELDS = {
    "openai_base_url", "openai_model",
    "mcp_tool_timeout_seconds", "mcp_after_sale_write_timeout_seconds",
    "after_sale_review_ttl_seconds", "after_sale_execution_timeout_seconds",
    "after_sale_auto_scheduler_enabled", "after_sale_auto_admin_id",
    "after_sale_auto_interval_seconds", "after_sale_auto_batch_size",
    "after_sale_auto_daily_limit",
}


def load_settings() -> Settings:
    local = Settings()
    if not local.nacos_config_enabled:
        return local
    try:
        content = read_config(local)
        values = flatten(yaml.safe_load(content) or {})
        if not values:
            raise ValueError("Nacos configuration is empty")
        overrides = {}
        for key, value in values.items():
            if key in NACOS_MANAGED_FIELDS and key.upper() not in os.environ:
                overrides[key] = value
        return Settings(**overrides)
    except Exception as error:
        if local.nacos_config_required:
            raise RuntimeError("Nacos configuration is required but unavailable") from error
        logger.warning("Nacos configuration unavailable; using local settings: %s", type(error).__name__)
        return local


def read_config(settings: Settings) -> str:
    server = settings.nacos_server_addr.rstrip("/")
    if not server.startswith(("http://", "https://")):
        server = "http://" + server
    params = {
        "dataId": settings.nacos_config_data_id,
        "group": settings.nacos_group,
        **NacosAuth(settings).params(),
    }
    if settings.nacos_namespace:
        params["tenant"] = settings.nacos_namespace
    response = httpx.get(
        server + "/nacos/v1/cs/configs",
        params=params,
        timeout=settings.nacos_config_timeout_seconds,
    )
    response.raise_for_status()
    return response.text


def flatten(value, prefix="") -> dict:
    if not isinstance(value, dict):
        return {}
    result = {}
    for key, item in value.items():
        normalized = str(key).replace("-", "_").replace(".", "_")
        path = f"{prefix}_{normalized}" if prefix else normalized
        if isinstance(item, dict):
            result.update(flatten(item, path))
        else:
            result[path] = item
    return result
