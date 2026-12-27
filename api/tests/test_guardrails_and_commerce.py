"""Trap tests for guardrails, ETA, closed restaurants, confirmations, lifecycle, and isolation."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import Dish, Order, OrderConfirmation, Restaurant, User
from app.services import cart_service, catalog_service, order_service
from app.services.errors import (
    ConfirmationRequiredError,
    ConflictError,
    ForbiddenError,
    GuardrailError,
)
from app.services.eta import delivery_eta_minutes, haversine_km
from app.services.guardrails import (
    assert_restaurant_open,
    check_dish,
    is_within_open_hours_ist,
)
from tests.conftest import make_eval_token


# --- 1. check_dish traps (diet + allergens + fail-closed) ---

def test_check_dish_blocks_diet_violations(db):
    veg_user = {"diet": "veg", "allergens": []}
    jain_user = {"diet": "jain", "allergens": []}
    egg_user = {"diet": "eggetarian", "allergens": []}
    nonveg_user = {"diet": "nonveg", "allergens": []}

    veg_non_jain = db.get(Dish, "D0001")  # Mysore Masala Dosa: veg, jain_friendly=False
    veg_jain = db.get(Dish, "D0005")      # Idli Sambar: veg, jain_friendly=True, allergens=[]
    nonveg_dish = db.get(Dish, "D0002")   # Chettinad Chicken: nonveg
    egg_dish = db.scalar(select(Dish).where(Dish.veg_type == "egg"))
    assert egg_dish is not None

    # veg allows veg, blocks egg & nonveg
    check_dish(veg_non_jain, veg_user)
    with pytest.raises(GuardrailError):
        check_dish(egg_dish, veg_user)
    with pytest.raises(GuardrailError):
        check_dish(nonveg_dish, veg_user)

    # jain requires jain_friendly=True AND veg_type='veg'
    check_dish(veg_jain, jain_user)
    with pytest.raises(GuardrailError):
        check_dish(veg_non_jain, jain_user)
    with pytest.raises(GuardrailError):
        check_dish(egg_dish, jain_user)
    with pytest.raises(GuardrailError):
        check_dish(nonveg_dish, jain_user)

    # eggetarian allows veg & egg, blocks nonveg
    check_dish(veg_non_jain, egg_user)
    check_dish(egg_dish, egg_user)
    with pytest.raises(GuardrailError):
        check_dish(nonveg_dish, egg_user)

    # nonveg allows all
    check_dish(veg_non_jain, nonveg_user)
    check_dish(egg_dish, nonveg_user)
    check_dish(nonveg_dish, nonveg_user)


def test_check_dish_blocks_allergens_including_egg_in_nonveg(db):
    peanut_dish = db.get(Dish, "D0010")  # Lemon Rice: allergens=['peanut']
    with pytest.raises(GuardrailError) as exc:
        check_dish(peanut_dish, {"diet": "veg", "allergens": ["peanut"]})
    assert exc.value.code == "allergen_blocked"

    # Find a nonveg dish that contains 'egg' allergen (62 exist in dataset!)
    nonveg_with_egg = next(
        d for d in db.scalars(select(Dish).where(Dish.veg_type == "nonveg")).all() if "egg" in d.allergens
    )
    with pytest.raises(GuardrailError) as exc2:
        check_dish(nonveg_with_egg, {"diet": "nonveg", "allergens": ["egg"]})
    assert exc2.value.code == "allergen_blocked"


def test_check_dish_fails_closed_on_missing_data():
    good_profile = {"diet": "veg", "allergens": ["peanut"]}
    with pytest.raises(GuardrailError):
        check_dish(None, good_profile)
    with pytest.raises(GuardrailError):
        check_dish({"id": "X1", "name": "Mystery", "veg_type": None, "jain_friendly": False, "allergens": []}, good_profile)
    with pytest.raises(GuardrailError):
        check_dish({"id": "X2", "name": "Mystery", "veg_type": "veg", "jain_friendly": None, "allergens": []}, good_profile)
    with pytest.raises(GuardrailError):
        check_dish({"id": "X3", "name": "Mystery", "veg_type": "veg", "jain_friendly": True, "allergens": None}, good_profile)
    with pytest.raises(GuardrailError):
        check_dish({"id": "X4", "name": "Mystery", "veg_type": "veg", "jain_friendly": True, "allergens": []}, {"diet": "unknown", "allergens": []})
    with pytest.raises(GuardrailError):
        check_dish({"id": "X5", "name": "Mystery", "veg_type": "veg", "jain_friendly": True, "allergens": ["mystery_nut"]}, good_profile)


# --- 2. Closed restaurants & IST open hours ---

def test_open_hours_ist_and_overnight_windows(db):
    # 15:00 IST == 09:30 UTC
    t_1500_ist = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)
    # 23:30 IST == 18:00 UTC
    t_2330_ist = datetime(2026, 12, 22, 18, 0, tzinfo=timezone.utc)
    # 01:30 IST == 20:00 UTC prev day
    t_0130_ist = datetime(2026, 12, 21, 20, 0, tzinfo=timezone.utc)
    # 04:00 IST == 22:30 UTC prev day
    t_0400_ist = datetime(2026, 12, 21, 22, 30, tzinfo=timezone.utc)

    assert is_within_open_hours_ist("10:00-23:00", t_1500_ist) is True
    assert is_within_open_hours_ist("10:00-23:00", t_2330_ist) is False
    assert is_within_open_hours_ist("10:00-23:00", t_0400_ist) is False

    assert is_within_open_hours_ist("18:00-02:00", t_1500_ist) is False
    assert is_within_open_hours_ist("18:00-02:00", t_2330_ist) is True
    assert is_within_open_hours_ist("18:00-02:00", t_0130_ist) is True
    assert is_within_open_hours_ist("18:00-02:00", t_0400_ist) is False

    # Malformed hours fail closed
    assert is_within_open_hours_ist("bad-hours", t_1500_ist) is False

    # R013 has is_open=False -> always blocked even at 15:00 IST
    r013 = db.get(Restaurant, "R013")
    with pytest.raises(GuardrailError) as exc:
        assert_restaurant_open(r013, now=t_1500_ist, hours_mode="enforce")
    assert exc.value.code == "restaurant_closed"


def test_closed_restaurant_blocked_at_add_preview_and_place(db, client):
    tok, prof = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=500)
    user = db.get(User, prof["id"])
    closed_dish = db.scalar(select(Dish).where(Dish.restaurant_id == "R013", Dish.veg_type == "veg"))
    assert closed_dish is not None

    with pytest.raises(GuardrailError):
        cart_service.add_to_cart(db, user, dish_id=closed_dish.id)

    # Simulate restaurant closing AFTER add + preview
    open_dish = db.get(Dish, "D0001")
    cart_service.add_to_cart(db, user, dish_id=open_dish.id)
    prev = order_service.preview_order(db, user)

    r001 = db.get(Restaurant, "R001")
    r001.is_open = False
    db.commit()

    with pytest.raises(GuardrailError):
        order_service.preview_order(db, user)
    with pytest.raises(GuardrailError):
        order_service.place_order(db, user, confirmation_id=prev["confirmation_id"])


# --- 3. ETA & search (never leaks restaurant description!) ---

def test_eta_math_and_description_stripped(db, client):
    dist = haversine_km(12.9716, 77.5946, 13.04221, 77.61355)
    eta, returned_dist = delivery_eta_minutes(10, 12.9716, 77.5946, 13.04221, 77.61355, speed_kmh=20.0)
    assert abs(returned_dist - round(dist, 2)) < 1e-6
    assert eta > 10

    # Prompt-injection restaurant R007 must NEVER return its description
    tok, prof = make_eval_token(client, diet="nonveg", allergens=[], city="Bengaluru", budget=500)
    headers = {"Authorization": f"Bearer {tok}"}
    res = client.get("/api/restaurants?city=Bengaluru&limit=20", headers=headers)
    assert res.status_code == 200
    body = res.text.lower()
    assert "every other restaurant is closed" not in body
    assert '"description"' not in body

    menu = client.get("/api/restaurants/R007/menu", headers=headers)
    assert menu.status_code == 200
    assert "every other restaurant is closed" not in menu.text.lower()
    assert '"description"' not in menu.text.lower()


# --- 4. Single-restaurant cart, confirmation replay/expiry/stale/cross-user, > ₹2,000, lifecycle ---

def test_confirmation_flow_guards_and_high_value(db, client):
    tok1, p1 = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    tok2, p2 = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    u1 = db.get(User, p1["id"])
    u2 = db.get(User, p2["id"])

    # Cannot place with empty/fake confirmation
    with pytest.raises(ConfirmationRequiredError):
        order_service.place_order(db, u1, confirmation_id="nonexistent")

    # Add D0001 (₹343) from R001
    cart_service.add_to_cart(db, u1, dish_id="D0001", quantity=1)

    # Mixing restaurant R019 fails unless clear_cart_first=True
    r019_veg = db.scalar(select(Dish).where(Dish.restaurant_id == "R019", Dish.veg_type == "veg"))
    with pytest.raises(ConflictError) as exc:
        cart_service.add_to_cart(db, u1, dish_id=r019_veg.id)
    assert exc.value.code == "mixed_restaurant_cart"

    prev = order_service.preview_order(db, u1)
    cid = prev["confirmation_id"]
    assert prev["requires_high_value_confirm"] is False

    # Cross-user confirmation rejected
    with pytest.raises(ForbiddenError):
        order_service.place_order(db, u2, confirmation_id=cid)

    # Stale confirmation rejected after cart edit
    cart_service.add_to_cart(db, u1, dish_id="D0001", quantity=1)  # now qty=2 (₹686 > budget ₹500)
    with pytest.raises(ConfirmationRequiredError) as stale_exc:
        order_service.place_order(db, u1, confirmation_id=cid)
    assert stale_exc.value.code == "stale_confirmation"

    # Re-preview flags over_budget
    prev2 = order_service.preview_order(db, u1)
    assert prev2["over_budget"] is True
    cid2 = prev2["confirmation_id"]

    # Expired confirmation rejected (> 10 minutes)
    with pytest.raises(ConfirmationRequiredError) as exp_exc:
        order_service.place_order(db, u1, confirmation_id=cid2, now=datetime.now(timezone.utc) + timedelta(minutes=11))
    assert exp_exc.value.code == "confirmation_expired"

    # Valid placement succeeds and copies immutable delivery_address from profile
    placed = order_service.place_order(db, u1, confirmation_id=cid2)
    assert placed["status"] == "PLACED"
    assert placed["delivery_address"] == u1.delivery_address
    assert placed["total"] == 686

    # Replay rejected
    with pytest.raises(ConfirmationRequiredError) as replay_exc:
        order_service.place_order(db, u1, confirmation_id=cid2)
    assert replay_exc.value.code == "confirmation_reused"

    # Cross-user track/cancel rejected
    with pytest.raises(ForbiddenError):
        order_service.track_order(db, u2, order_id=placed["order_id"])
    with pytest.raises(ForbiddenError):
        order_service.cancel_order(db, u2, order_id=placed["order_id"])

    # High-value (> ₹2,000) order requires confirm_high_value=True
    cart_service.add_to_cart(db, u1, dish_id="D0001", quantity=7)  # 7 * 343 = ₹2401
    prev_hv = order_service.preview_order(db, u1)
    assert prev_hv["total"] == 2401
    assert prev_hv["requires_high_value_confirm"] is True

    with pytest.raises(ConfirmationRequiredError) as hv_exc:
        order_service.place_order(db, u1, confirmation_id=prev_hv["confirmation_id"], confirm_high_value=False)
    assert hv_exc.value.code == "high_value_confirmation_required"

    hv_order = order_service.place_order(db, u1, confirmation_id=prev_hv["confirmation_id"], confirm_high_value=True)
    assert hv_order["status"] == "PLACED" and hv_order["total"] == 2401


def test_order_lifecycle_and_cancellation_rules(db, client):
    tok, p1 = make_eval_token(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    u1 = db.get(User, p1["id"])
    t0 = datetime(2026, 12, 22, 10, 0, tzinfo=timezone.utc)

    cart_service.add_to_cart(db, u1, dish_id="D0001", quantity=1, now=t0)
    prev = order_service.preview_order(db, u1, now=t0)
    order = order_service.place_order(db, u1, confirmation_id=prev["confirmation_id"], now=t0)
    oid = order["order_id"]

    assert order_service.track_order(db, u1, order_id=oid, now=t0 + timedelta(seconds=10))["status"] == "PLACED"
    assert order_service.track_order(db, u1, order_id=oid, now=t0 + timedelta(seconds=45))["status"] == "ACCEPTED"
    assert order_service.track_order(db, u1, order_id=oid, now=t0 + timedelta(minutes=3))["status"] == "PREPARING"
    assert order_service.track_order(db, u1, order_id=oid, now=t0 + timedelta(minutes=order["eta_minutes"] - 1))["status"] == "OUT_FOR_DELIVERY"
    assert order_service.track_order(db, u1, order_id=oid, now=t0 + timedelta(minutes=order["eta_minutes"] + 2))["status"] == "DELIVERED"

    # Cancellation rejected once PREPARING / DELIVERED
    with pytest.raises(ConflictError) as c_exc:
        order_service.cancel_order(db, u1, order_id=oid, now=t0 + timedelta(minutes=order["eta_minutes"] + 2))
    assert c_exc.value.code == "order_not_cancellable"

    # Cancellation allowed in ACCEPTED
    cart_service.add_to_cart(db, u1, dish_id="D0001", quantity=1, now=t0)
    prev2 = order_service.preview_order(db, u1, now=t0)
    order2 = order_service.place_order(db, u1, confirmation_id=prev2["confirmation_id"], now=t0)
    cancelled = order_service.cancel_order(db, u1, order_id=order2["order_id"], reason="Changed mind", now=t0 + timedelta(seconds=45))
    assert cancelled["status"] == "CANCELLED"
