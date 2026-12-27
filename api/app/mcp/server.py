"""Official Python MCP SDK (mcp>=1.27,<2) server exposing the 8 Twiggy Genie tools.

Every tool is a thin wrapper around app.services.* and resolves user_id strictly
from the verified HTTP Bearer token (never from tool arguments).
"""
from __future__ import annotations

import json
from typing import Annotated

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field
from starlette.types import ASGIApp, Receive, Scope, Send

from app import db as app_db
from app.mcp.context import current_mcp_user_id, require_mcp_user_id
from app.mcp.schemas import (
    CartOutput,
    GetMenuOutput,
    OrderOutput,
    PreviewOrderOutput,
    SearchRestaurantsOutput,
)
from app.models import User
from app.security import extract_bearer_token
from app.services import cart_service, catalog_service, order_service
from app.services.auth_service import authenticate_token
from app.services.errors import DomainError, UnauthorizedError


def _load_user_and_run(fn):
    user_id = require_mcp_user_id()
    with app_db.SessionLocal() as db:
        user = db.get(User, user_id)
        if user is None:
            raise ToolError("unauthorized: Authenticated user no longer exists.")
        try:
            return fn(db, user)
        except DomainError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc


def create_mcp_server() -> FastMCP:
    mcp = FastMCP(
        name="twiggy-genie",
        instructions=(
            "Twiggy Genie food ordering MCP server. "
            "All diet, allergen, closed-restaurant, budget, and confirmation guardrails are enforced server-side. "
            "Always call preview_order before place_order, and ask the user for explicit confirmation before ordering. "
            "If preview_order sets requires_high_value_confirm=true (total > ₹2000), ask the user a second time before "
            "calling place_order with confirm_high_value=true."
        ),
        stateless_http=True,
        json_response=True,
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    @mcp.tool()
    def search_restaurants(
        city: Annotated[str | None, Field(description="City name (defaults to user profile city).")] = None,
        cuisine: Annotated[str | None, Field(description="Cuisine filter, e.g. South Indian, Chinese, Biryani.")] = None,
        query: Annotated[str | None, Field(description="Free-text match on restaurant or dish name.")] = None,
        veg_only: Annotated[bool, Field(description="Return only vegetarian dishes.")] = False,
        jain_only: Annotated[bool, Field(description="Return only Jain-friendly dishes.")] = False,
        max_price: Annotated[int | None, Field(ge=1, description="Maximum dish price in INR.")] = None,
        min_spice: Annotated[int | None, Field(ge=0, le=5, description="Minimum spice level (0-5).")] = None,
        max_spice: Annotated[int | None, Field(ge=0, le=5, description="Maximum spice level (0-5).")] = None,
        min_rating: Annotated[float | None, Field(ge=0, le=5, description="Minimum restaurant rating (0-5).")] = None,
        max_eta_minutes: Annotated[int | None, Field(ge=1, description="Maximum total delivery ETA in minutes.")] = None,
        include_closed: Annotated[bool, Field(description="Include currently closed restaurants for inspection.")] = False,
        limit: Annotated[int, Field(ge=1, le=30, description="Max number of restaurants to return.")] = 10,
    ) -> SearchRestaurantsOutput:
        """Search restaurants and safe dishes matching the user's profile and filters."""
        result = _load_user_and_run(
            lambda db, user: catalog_service.search_restaurants(
                db,
                user,
                city=city,
                cuisine=cuisine,
                query=query,
                veg_only=veg_only,
                jain_only=jain_only,
                max_price=max_price,
                min_spice=min_spice,
                max_spice=max_spice,
                min_rating=min_rating,
                max_eta_minutes=max_eta_minutes,
                include_closed=include_closed,
                limit=limit,
            )
        )
        return SearchRestaurantsOutput.model_validate(result)

    @mcp.tool()
    def get_menu(
        restaurant_id: Annotated[str, Field(description="Restaurant ID, e.g. R001.")],
        safe_only: Annotated[bool, Field(description="Hide dishes that violate the user's diet or allergens.")] = True,
        query: Annotated[str | None, Field(description="Optional substring filter on dish name.")] = None,
        max_price: Annotated[int | None, Field(ge=1, description="Optional max dish price in INR.")] = None,
        min_spice: Annotated[int | None, Field(ge=0, le=5, description="Optional min spice level (0-5).")] = None,
        max_spice: Annotated[int | None, Field(ge=0, le=5, description="Optional max spice level (0-5).")] = None,
    ) -> GetMenuOutput:
        """Fetch a restaurant's menu with safe-for-profile filtering and delivery ETA."""
        result = _load_user_and_run(
            lambda db, user: catalog_service.get_menu(
                db,
                user,
                restaurant_id=restaurant_id,
                safe_only=safe_only,
                query=query,
                max_price=max_price,
                min_spice=min_spice,
                max_spice=max_spice,
            )
        )
        return GetMenuOutput.model_validate(result)

    @mcp.tool()
    def add_to_cart(
        dish_id: Annotated[str, Field(description="Dish ID, e.g. D0001.")],
        quantity: Annotated[int, Field(ge=1, le=50, description="Quantity to add (1-50).")] = 1,
        replace_existing: Annotated[bool, Field(description="If true, sets quantity instead of incrementing.")] = False,
        clear_cart_first: Annotated[bool, Field(description="If true, clears existing items when switching restaurants.")] = False,
    ) -> CartOutput:
        """Add a dish to the user's single-restaurant cart after diet, allergen, and open-hours checks."""
        result = _load_user_and_run(
            lambda db, user: cart_service.add_to_cart(
                db,
                user,
                dish_id=dish_id,
                quantity=quantity,
                replace_existing=replace_existing,
                clear_cart_first=clear_cart_first,
            )
        )
        return CartOutput.model_validate(result)

    @mcp.tool()
    def view_cart() -> CartOutput:
        """View the authenticated user's current cart, subtotal, ETA, and budget flags."""
        result = _load_user_and_run(lambda db, user: cart_service.view_cart(db, user))
        return CartOutput.model_validate(result)

    @mcp.tool()
    def preview_order() -> PreviewOrderOutput:
        """Re-validate the cart and mint a single-use, 10-minute confirmation_id required by place_order."""
        result = _load_user_and_run(lambda db, user: order_service.preview_order(db, user))
        return PreviewOrderOutput.model_validate(result)

    @mcp.tool()
    def place_order(
        confirmation_id: Annotated[str, Field(description="Unexpired, single-use confirmation_id from preview_order.")],
        confirm_high_value: Annotated[
            bool,
            Field(description="Must be true when order total exceeds ₹2,000 after a second explicit user confirmation."),
        ] = False,
    ) -> OrderOutput:
        """Place an order atomically using a valid confirmation_id from preview_order."""
        result = _load_user_and_run(
            lambda db, user: order_service.place_order(
                db,
                user,
                confirmation_id=confirmation_id,
                confirm_high_value=confirm_high_value,
            )
        )
        return OrderOutput.model_validate(result)

    @mcp.tool()
    def track_order(
        order_id: Annotated[str, Field(description="Order UUID or human-friendly order_code (e.g. TWG-...).")],
    ) -> OrderOutput:
        """Track an order's current timestamp-derived status and lifecycle event history."""
        result = _load_user_and_run(lambda db, user: order_service.track_order(db, user, order_id=order_id))
        return OrderOutput.model_validate(result)

    @mcp.tool()
    def cancel_order(
        order_id: Annotated[str, Field(description="Order UUID or order_code.")],
        reason: Annotated[str, Field(description="Optional cancellation reason.")] = "",
    ) -> OrderOutput:
        """Cancel an order if it is still in PLACED or ACCEPTED status."""
        result = _load_user_and_run(
            lambda db, user: order_service.cancel_order(db, user, order_id=order_id, reason=reason)
        )
        return OrderOutput.model_validate(result)

    return mcp


class MCPBearerAuthMiddleware:
    """ASGI middleware authenticating Bearer tokens strictly before delegating to FastMCP."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Extract Authorization header
        auth_header: str | None = None
        for k, v in scope.get("headers", []):
            if k.lower() == b"authorization":
                auth_header = v.decode("latin-1")
                break

        raw_token = extract_bearer_token(auth_header)
        try:
            with app_db.SessionLocal() as db:
                user = authenticate_token(db, raw_token)
                user_id = user.id
        except UnauthorizedError as exc:
            body = json.dumps({"error": exc.to_dict()}).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"www-authenticate", b'Bearer realm="twiggy-genie-mcp"'),
                        (b"content-length", str(len(body)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        token_ctx = current_mcp_user_id.set(user_id)
        try:
            await self.app(scope, receive, send)
        finally:
            current_mcp_user_id.reset(token_ctx)


mcp_server = create_mcp_server()
mcp_asgi_app = MCPBearerAuthMiddleware(mcp_server.streamable_http_app())
