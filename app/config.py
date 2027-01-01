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
    app_version: str = "0.1.0"

    nacos_server_addr: str = "127.0.0.1:8848"
    nacos_namespace: str = ""
    nacos_group: str = "DEFAULT_GROUP"
    nacos_username: str = ""
    nacos_password: str = ""
    nacos_discovery_enabled: bool = True
    nacos_heartbeat_seconds: float = 5.0

    internal_service_token: str = "SmartProductInternalLocalSecret2026!ChangeMe"

    redis_host: str = "127.0.0.1"
    redis_port: int = 6379
    redis_password: str = "Redis@123456"
    redis_database: int = 0
    java_mcp_sse_url: str = "http://127.0.0.1:8088/mcp/sse"
    java_service_url: str = "http://127.0.0.1:8088"
    mcp_tool_timeout_seconds: float = 20.0
    mcp_reindex_timeout_seconds: float = 120.0
    inspection_report_ttl_seconds: int = 86400
    inspection_schedule_enabled: bool = True
    inspection_schedule_initial_delay_seconds: float = 300.0
    inspection_schedule_interval_seconds: float = 3600.0
    inspection_admin_id: int = 1
    inspection_summary_enabled: bool = True
    inspection_action_preview_seconds: int = 300
    inspection_action_result_ttl_seconds: int = 3600
    inspection_action_execution_timeout_seconds: int = 120
    inspection_action_redis_timeout_seconds: float = 2.0

    aliyun_api_key: str = ""
    openai_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    openai_model: str = "qwen4-max"


@lru_cache
def get_settings() -> Settings:
    return Settings()
