import logging
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app import __version__
from app.agent import AgentInvocationError, get_agent_graph
from app.config import get_settings
from app.discovery import NacosDiscovery
from app.ops_inspection.action_api import router as inspection_action_router
from app.ops_inspection.actions import get_action_service
from app.ops_inspection.api import router as inspection_router
from app.ops_inspection.scheduler import InspectionScheduler
from app.ops_inspection.service import get_inspection_service
from app.security import verify_internal_token

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("smart_product_python")
settings = get_settings()
discovery = NacosDiscovery(settings)
inspection_scheduler = InspectionScheduler(settings, get_inspection_service())
inspection_action_service = get_action_service()


@asynccontextmanager
async def lifespan(_: FastAPI):
    discovery.start()
    try:
        await inspection_action_service.recover_interrupted()
    except Exception as error:
        logger.warning("Inspection action recovery is unavailable: %s", type(error).__name__)
    inspection_scheduler.start()
    try:
        yield
    finally:
        await inspection_scheduler.stop()
        discovery.stop()


app = FastAPI(
    title="Smart Product Python Agent",
    version=__version__,
    lifespan=lifespan,
)
app.include_router(inspection_router)
app.include_router(inspection_action_router)


class MessageRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    message: str = Field(min_length=1, max_length=2000)


class ChatRequest(MessageRequest):
    json_mode: bool = False


@app.get("/healthz")
def healthz():
    return {"status": "UP"}


@app.get("/api/agent/health")
def agent_health():
    return {
        "status": "UP",
        "service": settings.app_name,
        "version": settings.app_version,
        "langchain": version("langchain"),
        "langgraph": version("langgraph"),
        "langchainOpenai": version("langchain-openai"),
    }


@app.post("/api/agent/echo")
def echo(request: MessageRequest, x_internal_token: str = Header(default="")):
    verify_internal_token(x_internal_token)
    return {"echo": request.message, "source": settings.app_name}


@app.post("/api/agent/chat")
def chat(request: ChatRequest, x_internal_token: str = Header(default="")):
    verify_internal_token(x_internal_token)
    try:
        result = get_agent_graph().invoke(request.message, request.json_mode)
        return {
            "answer": result["answer"],
            "payload": result["payload"],
            "model": settings.openai_model,
        }
    except AgentInvocationError as error:
        logger.warning("Model invocation is unavailable: %s", type(error).__name__)
        return model_error(error, str(error))
    except Exception as error:
        logger.warning("Model invocation failed: %s", type(error).__name__)
        return model_error(error, None)


def model_error(error: Exception, fallback_detail: str | None) -> JSONResponse:
    status_code = getattr(error, "status_code", None)
    message = str(error).lower()
    quota_error = any(code in message for code in (
        "allocationquota",
        "freetieronly",
        "insufficient_quota",
        "quota_exceeded",
        "quota exceeded",
        "额度不足",
        "额度已用完",
        "配额不足",
        "配额已用完",
    ))
    if quota_error:
        return JSONResponse(status_code=503, content={
            "detail": "AI 助手当前暂时不可用，你仍可通过商城和订单页面继续操作。"
        })
    if status_code == 429 or "too many requests" in message or "rate limit" in message:
        return JSONResponse(status_code=429, content={
            "detail": "当前请求较多，请稍后重试。"
        })
    return JSONResponse(status_code=503, content={
        "detail": fallback_detail or "AI 暂时无法回答，请稍后重试，或直接使用页面功能。"
    })
