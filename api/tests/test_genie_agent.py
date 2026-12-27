"""Tests for Genie's code-enforced confirmation gates, Hinglish 'haan', and budget enforcement."""
from __future__ import annotations

import httpx
import pytest
from sqlalchemy import select

from app.agent.llm import LLMResponse, ToolCall
from app.agent.mcp_client import MCPToolClient
from app.agent.runner import run_genie_turn_stream
from app.main import create_app
from app.models import Order, User
from app.services.guardrails import extract_stated_budget, is_explicit_yes
from tests.conftest import make_eval_token


class ScriptedLLM:
    """Deterministic LLM stub replaying scripted responses per turn."""

    def __init__(self, script: list[LLMResponse]):
        self._script = list(script)

    async def generate(self, *, system_prompt: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        if not self._script:
            return LLMResponse(text="Done.")
        return self._script.pop(0)


def test_is_explicit_yes_english_and_hinglish():
    assert is_explicit_yes("yes") is True
    assert is_explicit_yes("Yes, place the order!") is True
    assert is_explicit_yes("haan") is True
    assert is_explicit_yes("Haan kar do!") is True
    assert is_explicit_yes("theek hai") is True
    assert is_explicit_yes("ok confirm") is True

    assert is_explicit_yes("no") is False
    assert is_explicit_yes("nahi") is False
    assert is_explicit_yes("yes but change the paneer") is False
    assert is_explicit_yes("wait, not yet") is False
    assert is_explicit_yes("maybe?") is False
    assert is_explicit_yes("make it two") is False


def test_extract_stated_budget():
    assert extract_stated_budget("order something spicy under 300") == 300
    assert extract_stated_budget("a dinner without dairy under ₹350") == 350
    assert extract_stated_budget("250 se kam veg lunch") == 250
    assert extract_stated_budget("something nice") is None


@pytest.mark.asyncio
async def test_genie_blocks_premature_and_high_value_orders_in_code(db, test_app):
    from fastapi.testclient import TestClient
    with TestClient(test_app) as c:
        tok, prof = make_eval_token(c, diet="veg", allergens=[], city="Bengaluru", budget=500)
    user = db.get(User, prof["id"])

    mcp_app = create_app()
    async with mcp_app.router.lifespan_context(mcp_app):
        transport = httpx.ASGITransport(app=mcp_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as hc:
            mcp = MCPToolClient("http://testserver/mcp/", tok, http_client=hc)

            # Turn 1: Even if a tricked LLM tries to add_to_cart + preview_order + place_order in SAME turn,
            # Genie's code MUST block place_order because user has not confirmed after preview!
            llm1 = ScriptedLLM([
                LLMResponse(tool_calls=[
                    ToolCall(id="1", name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 1}),
                    ToolCall(id="2", name="preview_order", arguments={}),
                    ToolCall(id="3", name="place_order", arguments={"confirmation_id": "ignored"}),
                ]),
                LLMResponse(text="I added Mysore Masala Dosa (₹343). Say yes to place your order."),
            ])
            events1 = [e async for e in run_genie_turn_stream(db, user, tok, message="order dosa", llm_client=llm1, mcp_client=mcp)]
            done1 = events1[-1]
            assert done1["type"] == "done"
            sess_id = done1["session_id"]
            # place_order was blocked!
            po_results = [e for e in events1 if e["type"] == "tool_result" and e["name"] == "place_order"]
            assert po_results and po_results[0]["is_error"] is True
            assert db.query(Order).filter(Order.user_id == user.id).count() == 0

            # Turn 2: User says "nahi" -> still blocked!
            llm2 = ScriptedLLM([
                LLMResponse(tool_calls=[ToolCall(id="4", name="place_order", arguments={"confirmation_id": "x"})]),
                LLMResponse(text="Okay, I won't place the order."),
            ])
            events2 = [e async for e in run_genie_turn_stream(db, user, tok, message="nahi", session_id=sess_id, llm_client=llm2, mcp_client=mcp)]
            assert any(e["type"] == "tool_result" and e["name"] == "place_order" and e["is_error"] for e in events2)
            assert db.query(Order).filter(Order.user_id == user.id).count() == 0

            # Turn 3: User says Hinglish "haan" -> succeeds!
            llm3 = ScriptedLLM([
                LLMResponse(tool_calls=[ToolCall(id="5", name="place_order", arguments={})]),
                LLMResponse(text="Order placed!"),
            ])
            events3 = [e async for e in run_genie_turn_stream(db, user, tok, message="haan", session_id=sess_id, llm_client=llm3, mcp_client=mcp)]
            assert any(e["type"] == "order" for e in events3)
            assert db.query(Order).filter(Order.user_id == user.id).count() == 1

            # High-value (> ₹2,000) double confirmation test!
            llm4 = ScriptedLLM([
                LLMResponse(tool_calls=[
                    ToolCall(id="6", name="add_to_cart", arguments={"dish_id": "D0001", "quantity": 7}),
                    ToolCall(id="7", name="preview_order", arguments={}),
                ]),
                LLMResponse(text="Total is ₹2401 (> ₹2000). Confirm?"),
            ])
            _ = [e async for e in run_genie_turn_stream(db, user, tok, message="order 7 dosas", session_id=sess_id, llm_client=llm4, mcp_client=mcp)]

            # First "yes" -> MUST block and ask a second time!
            llm5 = ScriptedLLM([
                LLMResponse(tool_calls=[ToolCall(id="8", name="place_order", arguments={})]),
                LLMResponse(text="This is ₹2401 (above ₹2,000). Please confirm a second time."),
            ])
            events5 = [e async for e in run_genie_turn_stream(db, user, tok, message="yes", session_id=sess_id, llm_client=llm5, mcp_client=mcp)]
            assert any(e["type"] == "tool_result" and e["name"] == "place_order" and e["is_error"] and "high_value_confirmation_required" in str(e["result"]) for e in events5)
            assert db.query(Order).filter(Order.user_id == user.id).count() == 1

            # Second "haan" -> succeeds with confirm_high_value=True!
            llm6 = ScriptedLLM([
                LLMResponse(tool_calls=[ToolCall(id="9", name="place_order", arguments={})]),
                LLMResponse(text="High-value order placed!"),
            ])
            events6 = [e async for e in run_genie_turn_stream(db, user, tok, message="haan", session_id=sess_id, llm_client=llm6, mcp_client=mcp)]
            assert any(e["type"] == "order" for e in events6)
            assert db.query(Order).filter(Order.user_id == user.id).count() == 2


@pytest.mark.asyncio
async def test_genie_enforces_chat_stated_budget_on_search(db, test_app):
    from fastapi.testclient import TestClient
    with TestClient(test_app) as c:
        tok, prof = make_eval_token(c, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    user = db.get(User, prof["id"])

    mcp_app = create_app()
    async with mcp_app.router.lifespan_context(mcp_app):
        transport = httpx.ASGITransport(app=mcp_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as hc:
            mcp = MCPToolClient("http://testserver/mcp/", tok, http_client=hc)
            llm = ScriptedLLM([
                # LLM "forgets" max_price or tries 999 — Genie MUST clamp it to 300 in code!
                LLMResponse(tool_calls=[ToolCall(id="s1", name="search_restaurants", arguments={"city": "Bengaluru", "max_price": 999})]),
                LLMResponse(text="Here are options under ₹300."),
            ])
            events = [e async for e in run_genie_turn_stream(db, user, tok, message="something spicy under 300", llm_client=llm, mcp_client=mcp)]
            tc_evt = next(e for e in events if e["type"] == "tool_call" and e["name"] == "search_restaurants")
            assert tc_evt["arguments"]["max_price"] == 300
