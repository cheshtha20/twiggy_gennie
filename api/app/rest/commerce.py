"""Commerce REST endpoints (catalog, cart, orders, SSE tracking) calling shared services."""
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import SessionLocal, get_db
from app.models import User
from app.rest.deps import get_current_user
from app.services import cart_service, catalog_service, order_service

router = APIRouter(prefix="/api", tags=["commerce"])


class AddToCartRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=50)
    replace_existing: bool = False
    clear_cart_first: bool = False


class UpdateCartItemRequest(BaseModel):
    quantity: int = Field(ge=0, le=50)


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False


class CancelOrderRequest(BaseModel):
    reason: str = ""


@router.get("/restaurants")
def list_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    veg_only: bool = False,
    jain_only: bool = False,
    max_price: int | None = Query(default=None, ge=1),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1),
    include_closed: bool = False,
    limit: int = Query(default=10, ge=1, le=30),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return catalog_service.search_restaurants(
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


@router.get("/restaurants/{restaurant_id}/menu")
def get_restaurant_menu(
    restaurant_id: str,
    safe_only: bool = True,
    query: str | None = None,
    max_price: int | None = Query(default=None, ge=1),
    min_spice: int | None = Query(default=None, ge=0, le=5),
    max_spice: int | None = Query(default=None, ge=0, le=5),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return catalog_service.get_menu(
        db,
        user,
        restaurant_id=restaurant_id,
        safe_only=safe_only,
        query=query,
        max_price=max_price,
        min_spice=min_spice,
        max_spice=max_spice,
    )


@router.get("/cart")
def get_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return cart_service.view_cart(db, user)


@router.post("/cart/items")
def add_cart_item(
    payload: AddToCartRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return cart_service.add_to_cart(
        db,
        user,
        dish_id=payload.dish_id,
        quantity=payload.quantity,
        replace_existing=payload.replace_existing,
        clear_cart_first=payload.clear_cart_first,
    )


@router.patch("/cart/items/{dish_id}")
def patch_cart_item(
    dish_id: str,
    payload: UpdateCartItemRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return cart_service.update_cart_item(db, user, dish_id=dish_id, quantity=payload.quantity)


@router.delete("/cart")
def empty_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return cart_service.clear_cart(db, user)


@router.post("/orders/preview")
def create_order_preview(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return order_service.preview_order(db, user)


@router.post("/orders")
def submit_order(
    payload: PlaceOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return order_service.place_order(
        db,
        user,
        confirmation_id=payload.confirmation_id,
        confirm_high_value=payload.confirm_high_value,
    )


@router.get("/orders")
def get_my_orders(
    limit: int = Query(default=20, ge=1, le=50),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return {"orders": order_service.list_orders(db, user, limit=limit)}


@router.get("/orders/{order_id}")
def get_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return order_service.track_order(db, user, order_id=order_id)


@router.post("/orders/{order_id}/cancel")
def cancel_my_order(
    order_id: str,
    payload: CancelOrderRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return order_service.cancel_order(db, user, order_id=order_id, reason=payload.reason)


@router.get("/orders/{order_id}/events")
async def stream_order_events(
    order_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """SSE live order tracking stream (G3)."""
    # Validate ownership immediately before opening stream
    initial = order_service.track_order(db, user, order_id=order_id)
    user_id = user.id

    async def event_generator() -> AsyncGenerator[str, None]:
        last_status = None
        yield f"data: {json.dumps(initial)}\n\n"
        last_status = initial["status"]
        if last_status in ("DELIVERED", "CANCELLED"):
            return

        for _ in range(180):  # up to ~15 minutes at 5s interval
            await asyncio.sleep(5)
            with SessionLocal() as poll_db:
                poll_user = poll_db.get(User, user_id)
                if poll_user is None:
                    return
                snapshot = order_service.track_order(poll_db, poll_user, order_id=order_id)
            if snapshot["status"] != last_status:
                last_status = snapshot["status"]
                yield f"data: {json.dumps(snapshot)}\n\n"
                if last_status in ("DELIVERED", "CANCELLED"):
                    return
            else:
                yield ": keepalive\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
