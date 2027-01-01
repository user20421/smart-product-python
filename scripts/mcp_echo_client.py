import asyncio
import json
import os

from mcp import ClientSession
from mcp.client.sse import sse_client


async def main() -> None:
    url = os.environ.get("JAVA_MCP_SSE_URL", "http://127.0.0.1:8088/mcp/sse")
    message = os.environ.get("MCP_ECHO_MESSAGE", "hello-from-python")
    async with sse_client(url) as (read_stream, write_stream):
        async with ClientSession(read_stream, write_stream) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = [tool.name for tool in tools.tools]
            assert "agentEcho" in names, f"agentEcho not found in {names}"
            result = await session.call_tool("agentEcho", {"message": message})
            payload = parse_payload(result)
            assert payload.get("echo") == message, payload
            assert payload.get("source") == "java-mcp", payload
            print(json.dumps({"tools": names, "result": payload}, ensure_ascii=False, indent=2))


def parse_payload(result):
    if result.structured_content:
        return result.structured_content
    text = "\n".join(block.text for block in result.content if block.type == "text")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"text": text}


if __name__ == "__main__":
    asyncio.run(main())
