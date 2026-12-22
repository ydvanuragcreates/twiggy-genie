"""The Genie agent's connection to the Twiggy MCP server.

The agent uses exactly the tools external MCP clients use: it connects to /mcp with
the signed-in user's bearer token. By default the connection goes through the real
Streamable HTTP stack in-process (ASGI transport into this same app); with
AGENT_MCP_URL set it goes over the network instead.
"""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


@dataclass
class ToolOutcome:
    ok: bool
    data: dict[str, Any] | None  # structured result (ok) or None
    error_code: str | None = None
    error_message: str | None = None
    error_details: dict[str, Any] | None = None

    def for_llm(self) -> dict[str, Any]:
        if self.ok:
            return {"ok": True, "result": self.data}
        error: dict[str, Any] = {"code": self.error_code, "message": self.error_message}
        if self.error_details:
            error["details"] = self.error_details
        return {"ok": False, "error": error}


def _parse_error(text: str) -> tuple[str, str, dict[str, Any] | None]:
    """Tool errors carry {"error": {"code", "message", "details"}} after an SDK prefix."""
    try:
        err = json.loads(text[text.index("{") :])["error"]
        details = err.get("details")
        return err.get("code", "tool_error"), err.get("message", text), details if isinstance(details, dict) else None
    except (ValueError, KeyError, TypeError):
        return "tool_error", text[:500], None


class McpToolbox:
    def __init__(self, client: Client):
        self._client = client
        self.tools: list[dict[str, Any]] = []

    async def load(self) -> None:
        self.tools = [
            {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
            for t in (await self._client.list_tools()).tools
        ]

    def openai_specs(self) -> list[dict[str, Any]]:
        """Tool definitions in the OpenAI function-calling format (what OpenRouter expects)."""
        return [
            {
                "type": "function",
                "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]},
            }
            for t in self.tools
        ]

    async def call(self, name: str, args: dict[str, Any]) -> ToolOutcome:
        result = await self._client.call_tool(name, args)
        if result.is_error:
            text = result.content[0].text if result.content else "Tool failed"
            code, message, details = _parse_error(text)
            return ToolOutcome(False, None, code, message, details)
        return ToolOutcome(True, result.structured_content)


@asynccontextmanager
async def connect_toolbox(*, token: str, app=None, url: str | None = None) -> AsyncIterator[McpToolbox]:
    """Open an MCP session as the given user. Pass `app` for in-process, or `url`."""
    headers = {"Authorization": f"Bearer {token}"}
    if url:
        http = httpx2.AsyncClient(headers=headers, timeout=60)
        endpoint = url
    else:
        if app is None:
            raise ValueError("connect_toolbox needs either app (in-process) or url")
        http = httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app), base_url="http://localhost", headers=headers, timeout=60
        )
        endpoint = "http://localhost/mcp"
    async with http, Client(streamable_http_client(endpoint, http_client=http), mode="legacy") as client:
        box = McpToolbox(client)
        await box.load()
        yield box
