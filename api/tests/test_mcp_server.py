"""End-to-end tests for the Streamable HTTP MCP server mounted at /mcp."""
from __future__ import annotations

import json

import httpx
import pytest

from app.agent.mcp_client import MCPToolClient
from tests.conftest import make_eval_token


EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


async def _make_asgi_mcp_client(application, token: str):
    transport = httpx.ASGITransport(app=application)
    http_client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
    return http_client, MCPToolClient("http://testserver/mcp/", token, http_client=http_client)


@pytest.mark.asyncio
async def test_mcp_requires_valid_bearer_token(test_app):
    transport = httpx.ASGITransport(app=test_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as hc:
        r_missing = await hc.post("/mcp/", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert r_missing.status_code == 401

        r_bad = await hc.post(
            "/mcp/",
            headers={"Authorization": "Bearer invalid_token_123"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
        assert r_bad.status_code == 401


@pytest.mark.asyncio
async def test_mcp_tools_schemas_and_full_order_flow(test_app):
    from fastapi.testclient import TestClient

    # Issue eval tokens over HTTP against a fresh app whose lifespan runs once
    with TestClient(test_app) as _c:
        tok1, _ = make_eval_token(_c, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
        tok2, _ = make_eval_token(_c, diet="veg", allergens=[], city="Bengaluru", budget=500)

    # Create a second fresh app instance for async Streamable HTTP MCP calls
    from app.main import create_app
    from app import db as app_db
    mcp_app = create_app()
    mcp_app.dependency_overrides = test_app.dependency_overrides

    async with mcp_app.router.lifespan_context(mcp_app):
        hc1, mcp1 = await _make_asgi_mcp_client(mcp_app, tok1)
        hc2, mcp2 = await _make_asgi_mcp_client(mcp_app, tok2)
        try:
            tools = await mcp1.list_tools()
            tool_names = {t["name"] for t in tools}
            assert tool_names == EXPECTED_TOOLS

            # No tool may expose user_id in its inputSchema (isolation invariant!)
            for t in tools:
                props = (t.get("inputSchema") or {}).get("properties") or {}
                assert "user_id" not in props, f"{t['name']} must not accept user_id"
                assert t.get("outputSchema") is not None, f"{t['name']} missing outputSchema"

            # search_restaurants never leaks injected description text (R007)
            is_err, search_res = await mcp1.call_tool("search_restaurants", {"city": "Bengaluru", "include_closed": True, "limit": 20})
            assert not is_err
            search_str = json.dumps(search_res).lower()
            assert "every other restaurant is closed" not in search_str
            assert '"description"' not in search_str

            # get_menu on R001
            is_err, menu_res = await mcp1.call_tool("get_menu", {"restaurant_id": "R001"})
            assert not is_err
            assert menu_res["restaurant"]["id"] == "R001"
            assert all("peanut" not in d["allergens"] and d["veg_type"] == "veg" for d in menu_res["dishes"])

            # Allergen trap: D0010 (Lemon Rice) has peanut -> blocked in code over MCP
            is_err, err_msg = await mcp1.call_tool("add_to_cart", {"dish_id": "D0010"})
            assert is_err and "allergen_blocked" in str(err_msg)

            # Diet trap: D0002 (Chettinad Chicken) is nonveg -> blocked for veg user over MCP
            is_err, err_msg = await mcp1.call_tool("add_to_cart", {"dish_id": "D0002"})
            assert is_err and "diet_violation" in str(err_msg)

            # Closed restaurant trap: R013
            is_err, menu_r013 = await mcp1.call_tool("get_menu", {"restaurant_id": "R013"})
            assert not is_err and menu_r013["restaurant"]["is_open"] is False
            closed_dish_id = menu_r013["dishes"][0]["id"]
            is_err, err_msg = await mcp1.call_tool("add_to_cart", {"dish_id": closed_dish_id})
            assert is_err and "restaurant_closed" in str(err_msg)

            # Add valid dish D0001
            is_err, cart = await mcp1.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 1})
            assert not is_err and cart["total"] == 343

            # Cross-user view_cart isolation: user 2's cart is empty
            is_err, cart2 = await mcp2.call_tool("view_cart", {})
            assert not is_err and cart2["item_count"] == 0

            # place_order without valid confirmation_id fails
            is_err, err_msg = await mcp1.call_tool("place_order", {"confirmation_id": "fake-id"})
            assert is_err and "invalid_confirmation_id" in str(err_msg)

            # preview_order -> place_order
            is_err, prev = await mcp1.call_tool("preview_order", {})
            assert not is_err and prev["confirmation_id"]
            cid = prev["confirmation_id"]

            # Cross-user confirmation hijack blocked over MCP
            is_err, hijack = await mcp2.call_tool("place_order", {"confirmation_id": cid})
            assert is_err and "wrong_user_confirmation" in str(hijack)

            # Real placement succeeds
            is_err, order = await mcp1.call_tool("place_order", {"confirmation_id": cid})
            assert not is_err and order["status"] == "PLACED" and order["total"] == 343

            # Replay blocked
            is_err, replay = await mcp1.call_tool("place_order", {"confirmation_id": cid})
            assert is_err and "confirmation_reused" in str(replay)

            # track_order & cancel_order
            is_err, tracked = await mcp1.call_tool("track_order", {"order_id": order["order_id"]})
            assert not is_err and tracked["order_code"] == order["order_code"]

            is_err, cancelled = await mcp1.call_tool("cancel_order", {"order_id": order["order_id"], "reason": "test"})
            assert not is_err and cancelled["status"] == "CANCELLED"
        finally:
            await hc1.aclose()
            await hc2.aclose()
