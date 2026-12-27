"""Streamable HTTP MCP client used by Genie (strictly using the user's bearer token)."""
from __future__ import annotations

import json
import uuid
from typing import Any

import httpx


class MCPClientError(Exception):
    def __init__(self, message: str, *, is_tool_error: bool = False) -> None:
        super().__init__(message)
        self.message = message
        self.is_tool_error = is_tool_error


class MCPToolClient:
    """Thin Streamable HTTP JSON-RPC client for /mcp using the logged-in user's bearer token."""

    def __init__(
        self,
        mcp_url: str,
        bearer_token: str,
        *,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.mcp_url = mcp_url
        self.bearer_token = bearer_token
        self._external_client = http_client

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.bearer_token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }

    @staticmethod
    def _parse_response_payload(resp: httpx.Response) -> dict[str, Any]:
        ctype = resp.headers.get("content-type", "")
        if "text/event-stream" in ctype:
            # Parse last JSON-RPC data line from SSE response
            last_data: dict[str, Any] = {}
            for line in resp.text.splitlines():
                if line.startswith("data:"):
                    raw = line[5:].strip()
                    if raw:
                        last_data = json.loads(raw)
            return last_data
        return resp.json()

    async def _rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": method,
        }
        if params is not None:
            payload["params"] = params

        if self._external_client is not None:
            resp = await self._external_client.post(
                self.mcp_url, json=payload, headers=self._headers(), follow_redirects=True
            )
        else:
            async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
                resp = await client.post(self.mcp_url, json=payload, headers=self._headers())

        if resp.status_code >= 400:
            raise MCPClientError(f"MCP HTTP {resp.status_code}: {resp.text[:300]}")

        try:
            data = self._parse_response_payload(resp)
        except Exception as exc:
            raise MCPClientError(f"Invalid MCP response (HTTP {resp.status_code}): {exc}") from exc
        if "error" in data:
            err = data["error"]
            raise MCPClientError(f"MCP RPC error: {err.get('message', err)}")
        return data.get("result", {})

    async def initialize(self) -> dict[str, Any]:
        return await self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "twiggy-genie-agent", "version": "1.0.0"},
            },
        )

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self._rpc("tools/list", {})
        return list(res.get("tools", []))

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> tuple[bool, Any]:
        """Call an MCP tool. Returns (is_error, parsed_content)."""
        res = await self._rpc("tools/call", {"name": name, "arguments": arguments or {}})
        is_error = bool(res.get("isError", False))

        # Prefer structuredContent when available (FastMCP populates it from Pydantic output)
        structured = res.get("structuredContent")
        if structured is not None and not is_error:
            return False, structured

        content_blocks = res.get("content", [])
        texts = [b.get("text", "") for b in content_blocks if isinstance(b, dict) and b.get("type") == "text"]
        joined = "\n".join(texts).strip()
        if not is_error and joined:
            try:
                return False, json.loads(joined)
            except json.JSONDecodeError:
                return False, joined
        return is_error, joined or res
