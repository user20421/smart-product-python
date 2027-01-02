import asyncio
import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp import ClientSession
from mcp.client.sse import sse_client

from app.config import Settings


class McpToolError(RuntimeError):
    pass


class McpToolClient:

    def __init__(self, settings: Settings, admin_id: int):
        self.settings = settings
        self.admin_id = admin_id
        self.session: ClientSession | None = None

    @asynccontextmanager
    async def connection(self) -> AsyncIterator["McpToolClient"]:
        if self.session is not None:
            yield self
            return
        headers = {
            "X-Internal-Token": self.settings.internal_service_token,
            "X-Internal-Service": self.settings.app_name,
            "X-Admin-Id": str(self.admin_id),
        }
        try:
            async with sse_client(self.settings.java_mcp_sse_url, headers=headers) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self.session = session
                    try:
                        yield self
                    finally:
                        self.session = None
        except Exception as error:
            raise McpToolError from error

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if self.session is not None:
            return await self.call_in_session(self.session, name, arguments)
        async with self.connection():
            assert self.session is not None
            return await self.call_in_session(self.session, name, arguments)

    async def call_in_session(self, session: ClientSession, name: str, arguments: dict[str, Any]) -> Any:
        timeout = (
            self.settings.mcp_after_sale_write_timeout_seconds
            if name in {"executeAfterSaleReview", "recordAfterSaleReview"}
            else self.settings.mcp_tool_timeout_seconds
        )
        try:
            async with asyncio.timeout(timeout):
                result = await session.call_tool(name, arguments)
        except Exception as error:
            raise McpToolError from error
        if getattr(result, "isError", False) or getattr(result, "is_error", False):
            raise McpToolError("MCP tool returned an error")
        if result.structured_content is not None:
            return result.structured_content
        text = "\n".join(block.text for block in result.content if block.type == "text")
        try:
            return json.loads(text)
        except (ValueError, TypeError) as error:
            raise McpToolError from error
