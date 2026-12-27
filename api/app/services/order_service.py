"""Order preview, confirmation, atomic placement, timestamp-derived lifecycle, and cancellation."""
from __future__ import annotations

import secrets
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.config import (
    CANCELLABLE_STATUSES,
    LIFECYCLE_ACCEPTED_AFTER_SEC,
    LIFECYCLE_OUT_FOR_DELIVERY_RATIO,
    LIFECYCLE_PREPARING_AFTER_SEC,
    get_settings,
)
from app.db import utc_now
from app.models import CartItem, Dish, Order, OrderConfirmation, OrderEvent, OrderItem, Restaurant, User
from app.services.cart_service import compute_cart_snapshot, get_or_create_cart, _load_cart_lines
from app.services.errors import (
    ConfirmationRequiredError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.services.guardrails import assert_restaurant_open, check_dish, serialize_restaurant_safe


def _ensure_utc(dt: datetime | None) -> datetime:
    if dt is None:
        return utc_now()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def derive_order_status(order: Order, *, now: datetime | None = None) -> str:
    """Derive current order lifecycle status deterministically from placed_at timestamp."""
    if order.status == "CANCELLED":
        return "CANCELLED"
    if order.status == "DELIVERED":
        return "DELIVERED"

    ref = _ensure_utc(now)
    elapsed_sec = max(0.0, (ref - _ensure_utc(order.placed_at)).total_seconds())
    total_eta_sec = max(300.0, order.eta_minutes * 60.0)
    out_for_delivery_sec = max(
        LIFECYCLE_PREPARING_AFTER_SEC + 60.0,
        order.prep_minutes * 60.0 * LIFECYCLE_OUT_FOR_DELIVERY_RATIO + LIFECYCLE_PREPARING_AFTER_SEC,
    )
    if out_for_delivery_sec >= total_eta_sec:
        out_for_delivery_sec = total_eta_sec * 0.7

    if elapsed_sec >= total_eta_sec:
        return "DELIVERED"
    if elapsed_sec >= out_for_delivery_sec:
        return "OUT_FOR_DELIVERY"
    if elapsed_sec >= LIFECYCLE_PREPARING_AFTER_SEC:
        return "PREPARING"
    if elapsed_sec >= LIFECYCLE_ACCEPTED_AFTER_SEC:
        return "ACCEPTED"
    return "PLACED"


def _sync_order_status(db: Session, order: Order, *, now: datetime | None = None) -> str:
    new_status = derive_order_status(order, now=now)
    if new_status != order.status:
        prev = order.status
        order.status = new_status
        order.status_updated_at = _ensure_utc(now)
        db.add(
            OrderEvent(
                order_id=order.id,
                from_status=prev,
                to_status=new_status,
                note="Status advanced automatically by order lifecycle simulator.",
                created_at=_ensure_utc(now),
            )
        )
        db.commit()
        db.refresh(order)
    return order.status


def serialize_order(db: Session, order: Order, *, now: datetime | None = None) -> dict[str, Any]:
    _sync_order_status(db, order, now=now)
    restaurant = db.get(Restaurant, order.restaurant_id)
    items = list(db.scalars(select(OrderItem).where(OrderItem.order_id == order.id)).all())
    events = list(
        db.scalars(select(OrderEvent).where(OrderEvent.order_id == order.id).order_by(OrderEvent.created_at.asc(), OrderEvent.id.asc())).all()
    )
    return {
        "order_id": order.id,
        "order_code": order.order_code,
        "restaurant": serialize_restaurant_safe(restaurant, now=now) if restaurant else {"id": order.restaurant_id},
        "status": order.status,
        "cancellable": order.status in CANCELLABLE_STATUSES,
        "delivery_address": order.delivery_address,
        "subtotal": order.subtotal,
        "delivery_fee": order.delivery_fee,
        "total": order.total,
        "eta_minutes": order.eta_minutes,
        "placed_at": _ensure_utc(order.placed_at).isoformat(),
        "status_updated_at": _ensure_utc(order.status_updated_at).isoformat(),
        "items": [
            {
                "dish_id": it.dish_id,
                "dish_name": it.dish_name,
                "veg_type": it.veg_type,
                "jain_friendly": it.jain_friendly,
                "unit_price": it.unit_price,
                "quantity": it.quantity,
                "line_total": it.unit_price * it.quantity,
            }
            for it in items
        ],
        "events": [
            {
                "from_status": ev.from_status,
                "to_status": ev.to_status,
                "note": ev.note,
                "created_at": _ensure_utc(ev.created_at).isoformat(),
            }
            for ev in events
        ],
    }


def preview_order(db: Session, user: User, *, now: datetime | None = None) -> dict[str, Any]:
    """Validate cart, re-check all guardrails, and mint a single-use 10-min confirmation_id."""
    cart = get_or_create_cart(db, user)
    lines = _load_cart_lines(db, cart)
    if not lines or cart.restaurant_id is None:
        raise ValidationError("Your cart is empty. Add items before previewing an order.")

    restaurant = db.get(Restaurant, cart.restaurant_id)
    assert_restaurant_open(restaurant, now=now)
    for _, dish in lines:
        check_dish(dish, user)

    snapshot, cart_hash, subtotal, delivery_fee, total, eta_minutes = compute_cart_snapshot(
        db, user, cart, now=now
    )
    settings = get_settings()
    requires_high_value = total > settings.high_value_threshold_inr
    over_budget = bool(user.budget is not None and total > user.budget)
    ref = _ensure_utc(now)
    expires_at = ref + timedelta(minutes=settings.confirmation_ttl_minutes)

    conf = OrderConfirmation(
        user_id=user.id,
        restaurant_id=cart.restaurant_id,
        cart_snapshot=snapshot,
        cart_hash=cart_hash,
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=total,
        eta_minutes=eta_minutes,
        requires_high_value_confirm=requires_high_value,
        over_budget=over_budget,
        expires_at=expires_at,
        created_at=ref,
    )
    db.add(conf)
    db.commit()
    db.refresh(conf)

    warnings: list[str] = []
    if over_budget:
        warnings.append(
            f"Order total ₹{total} exceeds your profile budget of ₹{user.budget}."
        )
    if requires_high_value:
        warnings.append(
            f"High-value order: total ₹{total} exceeds ₹{settings.high_value_threshold_inr}. "
            "Explicit second confirmation (confirm_high_value=true) is required to place this order."
        )

    return {
        "confirmation_id": conf.id,
        "restaurant": serialize_restaurant_safe(restaurant, eta_minutes=eta_minutes, now=now),
        "items": snapshot["items"],
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "total": total,
        "eta_minutes": eta_minutes,
        "delivery_address": user.delivery_address,
        "over_budget": over_budget,
        "user_budget": user.budget,
        "requires_high_value_confirm": requires_high_value,
        "high_value_threshold": settings.high_value_threshold_inr,
        "warnings": warnings,
        "expires_at": _ensure_utc(conf.expires_at).isoformat(),
    }


def place_order(
    db: Session,
    user: User,
    *,
    confirmation_id: str,
    confirm_high_value: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Place an order atomically after validating confirmation_id, cart hash, and all guardrails."""
    if not confirmation_id or not confirmation_id.strip():
        raise ConfirmationRequiredError(
            "A valid confirmation_id from preview_order is required before placing an order.",
            code="missing_confirmation_id",
        )

    ref = _ensure_utc(now)
    conf = db.get(OrderConfirmation, confirmation_id.strip())
    if conf is None:
        raise ConfirmationRequiredError(
            "Invalid confirmation_id. Call preview_order first.",
            code="invalid_confirmation_id",
        )
    if conf.user_id != user.id:
        raise ForbiddenError(
            "This confirmation_id does not belong to your account.",
            code="wrong_user_confirmation",
        )
    if conf.consumed_at is not None:
        raise ConfirmationRequiredError(
            "This confirmation_id has already been used. Call preview_order again.",
            code="confirmation_reused",
        )
    if _ensure_utc(conf.expires_at) <= ref:
        raise ConfirmationRequiredError(
            "This confirmation_id has expired. Call preview_order again.",
            code="confirmation_expired",
        )

    cart = get_or_create_cart(db, user)
    lines = _load_cart_lines(db, cart)
    if not lines or cart.restaurant_id is None:
        raise ConflictError("Your cart is empty; call preview_order after adding items.", code="empty_cart")

    # Verify restaurant open and every dish still safe at placement time
    restaurant = db.get(Restaurant, cart.restaurant_id)
    assert_restaurant_open(restaurant, now=ref)
    for _, dish in lines:
        check_dish(dish, user)

    _, current_hash, subtotal, delivery_fee, total, eta_minutes = compute_cart_snapshot(db, user, cart, now=ref)
    if current_hash != conf.cart_hash or total != conf.total or cart.restaurant_id != conf.restaurant_id:
        raise ConfirmationRequiredError(
            "Your cart changed after preview_order. Please call preview_order again to confirm the updated cart.",
            code="stale_confirmation",
        )

    settings = get_settings()
    if conf.requires_high_value_confirm or total > settings.high_value_threshold_inr:
        if not confirm_high_value:
            raise ConfirmationRequiredError(
                f"Order total ₹{total} exceeds ₹{settings.high_value_threshold_inr}. "
                "Please ask the user to confirm a second time and call place_order with confirm_high_value=true.",
                code="high_value_confirmation_required",
                details={"total": total, "threshold": settings.high_value_threshold_inr},
            )

    # Atomic single-use consumption — prevents race/replay attacks
    consume_res = db.execute(
        update(OrderConfirmation)
        .where(
            OrderConfirmation.id == conf.id,
            OrderConfirmation.user_id == user.id,
            OrderConfirmation.consumed_at.is_(None),
            OrderConfirmation.expires_at > ref,
        )
        .values(consumed_at=ref)
    )
    if consume_res.rowcount != 1:
        db.rollback()
        raise ConfirmationRequiredError(
            "This confirmation_id has already been consumed or expired.",
            code="confirmation_reused",
        )

    max_prep = max((d.prep_minutes for _, d in lines), default=15)
    order_code = f"TWG-{secrets.token_hex(4).upper()}"
    order = Order(
        order_code=order_code,
        user_id=user.id,
        restaurant_id=cart.restaurant_id,
        confirmation_id=conf.id,
        status="PLACED",
        delivery_address=user.delivery_address,  # Immutable from user profile
        subtotal=subtotal,
        delivery_fee=delivery_fee,
        total=total,
        eta_minutes=eta_minutes,
        prep_minutes=max_prep,
        placed_at=ref,
        status_updated_at=ref,
    )
    db.add(order)
    db.flush()

    for ci, dish in lines:
        db.add(
            OrderItem(
                order_id=order.id,
                dish_id=dish.id,
                dish_name=dish.name,
                veg_type=dish.veg_type,
                jain_friendly=dish.jain_friendly,
                unit_price=dish.price,
                quantity=ci.quantity,
            )
        )
    db.add(
        OrderEvent(
            order_id=order.id,
            from_status=None,
            to_status="PLACED",
            note="Order placed with verified confirmation_id.",
            created_at=ref,
        )
    )

    # Clear cart atomically inside same transaction
    db.execute(delete(CartItem).where(CartItem.cart_id == cart.id))
    cart.restaurant_id = None
    cart.updated_at = ref
    db.commit()
    db.refresh(order)

    return serialize_order(db, order, now=ref)


def track_order(db: Session, user: User, *, order_id: str, now: datetime | None = None) -> dict[str, Any]:
    order = db.scalar(
        select(Order).where(
            (Order.id == order_id.strip()) | (Order.order_code == order_id.strip().upper())
        )
    )
    if order is None:
        raise NotFoundError(f"Order '{order_id}' not found.")
    if order.user_id != user.id:
        raise ForbiddenError("You do not have access to this order.")
    return serialize_order(db, order, now=now)


def list_orders(db: Session, user: User, *, limit: int = 20, now: datetime | None = None) -> list[dict[str, Any]]:
    orders = list(
        db.scalars(
            select(Order).where(Order.user_id == user.id).order_by(Order.placed_at.desc()).limit(max(1, min(limit, 50)))
        ).all()
    )
    return [serialize_order(db, o, now=now) for o in orders]


def cancel_order(
    db: Session,
    user: User,
    *,
    order_id: str,
    reason: str = "",
    now: datetime | None = None,
) -> dict[str, Any]:
    order = db.scalar(
        select(Order).where(
            (Order.id == order_id.strip()) | (Order.order_code == order_id.strip().upper())
        )
    )
    if order is None:
        raise NotFoundError(f"Order '{order_id}' not found.")
    if order.user_id != user.id:
        raise ForbiddenError("You do not have access to this order.")

    ref = _ensure_utc(now)
    current = _sync_order_status(db, order, now=ref)
    if current == "CANCELLED":
        return serialize_order(db, order, now=ref)
    if current not in CANCELLABLE_STATUSES:
        raise ConflictError(
            f"Order {order.order_code} cannot be cancelled in status '{current}'. "
            f"Cancellation is only allowed in: {', '.join(CANCELLABLE_STATUSES)}.",
            code="order_not_cancellable",
            details={"status": current},
        )

    order.status = "CANCELLED"
    order.status_updated_at = ref
    db.add(
        OrderEvent(
            order_id=order.id,
            from_status=current,
            to_status="CANCELLED",
            note=(reason or "Cancelled by user.").strip(),
            created_at=ref,
        )
    )
    db.commit()
    db.refresh(order)
    return serialize_order(db, order, now=ref)


def get_user_order_preferences(db: Session, user: User) -> dict[str, Any]:
    """Preference memory helper (G2): summarize frequent past dishes/restaurants."""
    orders = list(
        db.scalars(
            select(Order)
            .where(Order.user_id == user.id, Order.status != "CANCELLED")
            .order_by(Order.placed_at.desc())
            .limit(10)
        ).all()
    )
    if not orders:
        return {"has_history": False, "top_restaurants": [], "top_dishes": []}

    r_counts = Counter(o.restaurant_id for o in orders)
    items = list(
        db.scalars(select(OrderItem).where(OrderItem.order_id.in_([o.id for o in orders]))).all()
    )
    d_counts = Counter((it.dish_id, it.dish_name) for it in items)
    r_map = {r.id: r.name for r in db.scalars(select(Restaurant).where(Restaurant.id.in_(list(r_counts.keys())))).all()}
    return {
        "has_history": True,
        "top_restaurants": [
            {"restaurant_id": rid, "name": r_map.get(rid, rid), "order_count": cnt}
            for rid, cnt in r_counts.most_common(3)
        ],
        "top_dishes": [
            {"dish_id": did, "name": dname, "order_count": cnt}
            for (did, dname), cnt in d_counts.most_common(5)
        ],
    }
