import json
from typing import Any

from mcp import ClientSession
from mcp.client.sse import sse_client

from app.config import Settings


class McpInspectionClient:

    def __init__(self, settings: Settings, admin_id: int):
        self.settings = settings
        self.admin_id = admin_id

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "X-Internal-Token": self.settings.internal_service_token,
            "X-Internal-Service": self.settings.app_name,
            "X-Admin-Id": str(self.admin_id),
        }
        async with sse_client(self.settings.java_mcp_sse_url, headers=headers) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                result = await session.call_tool(name, arguments)
                if result.structured_content:
                    return result.structured_content
                text = "\n".join(block.text for block in result.content if block.type == "text")
                return json.loads(text)
