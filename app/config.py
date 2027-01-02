from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    app_name: str = "agent-service"
    app_host: str = "127.0.0.1"
    app_port: int = 8090
    app_version: str = "0.3.0"

    nacos_server_addr: str = "127.0.0.1:8848"
    nacos_namespace: str = ""
    nacos_group: str = "DEFAULT_GROUP"
    nacos_username: str = ""
    nacos_password: str = ""
    nacos_discovery_enabled: bool = True
    nacos_discovery_ip: str = ""
    nacos_heartbeat_seconds: float = 5.0
    nacos_config_enabled: bool = True
    nacos_config_required: bool = False
    nacos_config_data_id: str = "agent-service.yaml"
    nacos_config_timeout_seconds: float = 4.0

    internal_service_token: str = "SmartProductInternalLocalSecret2026!ChangeMe"

    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_password: str = "Redis@123456"
    redis_database: int = 0
    redis_timeout_seconds: float = 2.0

    java_mcp_sse_url: str = "http://127.0.0.1:8088/mcp/sse"
    mcp_tool_timeout_seconds: float = 20.0
    mcp_after_sale_write_timeout_seconds: float = 30.0
    after_sale_review_ttl_seconds: int = 1800
    after_sale_execution_timeout_seconds: int = 30
    after_sale_auto_scheduler_enabled: bool = True
    after_sale_auto_admin_id: int = 1
    after_sale_auto_interval_seconds: float = 30.0
    after_sale_auto_batch_size: int = 2
    after_sale_auto_daily_limit: int = 100

    aliyun_api_key: str = ""
    openai_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    openai_model: str = "qwen4-max"


@lru_cache
def get_settings() -> Settings:
    from app.nacos_config import load_settings
    return load_settings()
