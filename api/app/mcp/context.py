"""Request-scoped authenticated user context for MCP tool calls."""
from __future__ import annotations

from contextvars import ContextVar

from app.services.errors import UnauthorizedError

current_mcp_user_id: ContextVar[str | None] = ContextVar("current_mcp_user_id", default=None)


def require_mcp_user_id() -> str:
    uid = current_mcp_user_id.get()
    if not uid:
        raise UnauthorizedError("Missing authenticated MCP user context.")
    return uid
