"""Cart management service enforcing diet, allergens, closed restaurants, and single-restaurant rule."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utc_now
from app.models import Cart, CartItem, Dish, Restaurant, User
from app.services.errors import ConflictError, NotFoundError, ValidationError
from app.services.eta import delivery_eta_minutes
from app.services.guardrails import (
    assert_restaurant_open,
    check_dish,
    serialize_dish_safe,
    serialize_restaurant_safe,
)


def get_or_create_cart(db: Session, user: User) -> Cart:
    cart = db.scalar(select(Cart).where(Cart.user_id == user.id))
    if cart is None:
        cart = Cart(user_id=user.id, restaurant_id=None)
        db.add(cart)
        db.flush()
    return cart


def _load_cart_lines(db: Session, cart: Cart) -> list[tuple[CartItem, Dish]]:
    items = list(
        db.scalars(select(CartItem).where(CartItem.cart_id == cart.id).order_by(CartItem.dish_id.asc())).all()
    )
    if not items:
        return []
    dish_ids = [it.dish_id for it in items]
    dishes = {d.id: d for d in db.scalars(select(Dish).where(Dish.id.in_(dish_ids))).all()}
    return [(it, dishes[it.dish_id]) for it in items if it.dish_id in dishes]


def compute_cart_snapshot(
    db: Session,
    user: User,
    cart: Cart,
    *,
    now: datetime | None = None,
) -> tuple[dict[str, Any], str, int, int, int, int]:
    """Return (snapshot_dict, cart_hash, subtotal, delivery_fee, total, eta_minutes)."""
    lines = _load_cart_lines(db, cart)
    if not lines:
        empty_snapshot = {
            "user_id": user.id,
            "restaurant_id": None,
            "delivery_address": user.delivery_address,
            "items": [],
            "subtotal": 0,
            "delivery_fee": 0,
            "total": 0,
        }
        empty_hash = hashlib.sha256(json.dumps(empty_snapshot, sort_keys=True).encode("utf-8")).hexdigest()
        return empty_snapshot, empty_hash, 0, 0, 0, 0

    restaurant = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    subtotal = 0
    max_prep = 0
    snap_items: list[dict[str, Any]] = []
    for ci, dish in lines:
        line_total = dish.price * ci.quantity
        subtotal += line_total
        if dish.prep_minutes > max_prep:
            max_prep = dish.prep_minutes
        snap_items.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "unit_price": dish.price,
                "quantity": ci.quantity,
                "line_total": line_total,
            }
        )

    settings = get_settings()
    delivery_fee = settings.delivery_fee_inr
    total = subtotal + delivery_fee
    if restaurant is not None:
        eta_min, _ = delivery_eta_minutes(max_prep, restaurant.lat, restaurant.lng, user.lat, user.lng)
    else:
        eta_min = max_prep

    snapshot = {
        "user_id": user.id,
        "restaurant_id": cart.restaurant_id,
        "delivery_address": user.delivery_address,
        "items": snap_items,
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "total": total,
    }
    canonical = json.dumps(snapshot, sort_keys=True, separators=(",", ":"))
    cart_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return snapshot, cart_hash, subtotal, delivery_fee, total, eta_min


def view_cart(db: Session, user: User, *, now: datetime | None = None) -> dict[str, Any]:
    cart = get_or_create_cart(db, user)
    lines = _load_cart_lines(db, cart)
    restaurant = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    settings = get_settings()

    items_out: list[dict[str, Any]] = []
    subtotal = 0
    max_prep = 0
    for ci, dish in lines:
        line_total = dish.price * ci.quantity
        subtotal += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        items_out.append(
            {
                **serialize_dish_safe(dish),
                "quantity": ci.quantity,
                "line_total": line_total,
            }
        )

    delivery_fee = settings.delivery_fee_inr if items_out else 0
    total = subtotal + delivery_fee
    eta_min = None
    dist_km = None
    if restaurant is not None and items_out:
        eta_min, dist_km = delivery_eta_minutes(max_prep, restaurant.lat, restaurant.lng, user.lat, user.lng)

    return {
        "cart_id": cart.id,
        "restaurant": serialize_restaurant_safe(restaurant, eta_minutes=eta_min, distance_km=dist_km, now=now)
        if restaurant is not None
        else None,
        "items": items_out,
        "item_count": sum(it["quantity"] for it in items_out),
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "total": total,
        "eta_minutes": eta_min,
        "delivery_address": user.delivery_address,
        "over_budget": bool(user.budget is not None and total > user.budget),
        "user_budget": user.budget,
        "requires_high_value_confirm": total > settings.high_value_threshold_inr,
    }


def add_to_cart(
    db: Session,
    user: User,
    *,
    dish_id: str,
    quantity: int = 1,
    replace_existing: bool = False,
    clear_cart_first: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Add a dish to the user's cart after enforcing all guardrails in code."""
    if quantity <= 0 or quantity > 50:
        raise ValidationError("Quantity must be between 1 and 50.")

    dish = db.get(Dish, dish_id.strip().upper())
    if dish is None:
        raise NotFoundError(f"Dish '{dish_id}' not found.")

    restaurant = db.get(Restaurant, dish.restaurant_id)
    assert_restaurant_open(restaurant, now=now)
    check_dish(dish, user)

    cart = get_or_create_cart(db, user)
    existing_items = _load_cart_lines(db, cart)

    # Single-restaurant cart enforcement
    if cart.restaurant_id is not None and cart.restaurant_id != dish.restaurant_id and existing_items:
        if clear_cart_first:
            db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
            cart.restaurant_id = dish.restaurant_id
        else:
            current_rest = db.get(Restaurant, cart.restaurant_id)
            raise ConflictError(
                f"Your cart already has items from {current_rest.name if current_rest else cart.restaurant_id}. "
                "Clear the cart first or pass clear_cart_first=true to switch restaurants.",
                code="mixed_restaurant_cart",
                details={
                    "current_restaurant_id": cart.restaurant_id,
                    "requested_restaurant_id": dish.restaurant_id,
                },
            )
    else:
        cart.restaurant_id = dish.restaurant_id

    existing_ci = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish.id)
    )
    if existing_ci is not None:
        new_qty = quantity if replace_existing else existing_ci.quantity + quantity
        if new_qty > 50:
            raise ValidationError("Maximum quantity per dish is 50.")
        existing_ci.quantity = new_qty
    else:
        db.add(CartItem(cart_id=cart.id, dish_id=dish.id, quantity=quantity))

    cart.updated_at = utc_now()
    db.commit()
    return view_cart(db, user, now=now)


def update_cart_item(
    db: Session,
    user: User,
    *,
    dish_id: str,
    quantity: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    cart = get_or_create_cart(db, user)
    ci = db.scalar(
        select(CartItem).where(CartItem.cart_id == cart.id, CartItem.dish_id == dish_id.strip().upper())
    )
    if ci is None:
        raise NotFoundError(f"Dish '{dish_id}' is not in your cart.")

    if quantity <= 0:
        db.delete(ci)
    else:
        if quantity > 50:
            raise ValidationError("Quantity must be between 1 and 50.")
        dish = db.get(Dish, ci.dish_id)
        restaurant = db.get(Restaurant, dish.restaurant_id) if dish else None
        assert_restaurant_open(restaurant, now=now)
        check_dish(dish, user)
        ci.quantity = quantity

    db.flush()
    remaining = list(db.scalars(select(CartItem).where(CartItem.cart_id == cart.id)).all())
    if not remaining:
        cart.restaurant_id = None
    cart.updated_at = utc_now()
    db.commit()
    return view_cart(db, user, now=now)


def clear_cart(db: Session, user: User, *, now: datetime | None = None) -> dict[str, Any]:
    cart = get_or_create_cart(db, user)
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    cart.updated_at = utc_now()
    db.commit()
    return view_cart(db, user, now=now)
