import hmac
import logging
from contextlib import asynccontextmanager
from importlib.metadata import version

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app import __version__
from app.agent import AgentInvocationError, get_agent_graph
from app.config import get_settings
from app.discovery import NacosDiscovery

logging.basicConfig(level=logging.INFO)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logger = logging.getLogger("smart_product_python")
settings = get_settings()
discovery = NacosDiscovery(settings)


@asynccontextmanager
async def lifespan(_: FastAPI):
    discovery.start()
    try:
        yield
    finally:
        discovery.stop()


app = FastAPI(
    title="Smart Product Python Agent",
    version=__version__,
    lifespan=lifespan,
)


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


def verify_internal_token(supplied_token: str) -> None:
    expected = settings.internal_service_token
    if not expected or not supplied_token or not hmac.compare_digest(expected, supplied_token):
        raise HTTPException(status_code=401, detail="内部服务身份验证失败")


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
