"""Catalog search and menu services (shared across REST, MCP, and Genie)."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Dish, Restaurant, User
from app.services.errors import NotFoundError
from app.services.eta import delivery_eta_minutes
from app.services.guardrails import (
    is_dish_safe,
    is_restaurant_open,
    serialize_dish_safe,
    serialize_restaurant_safe,
)


def _filter_city(requested_city: str | None, user: User) -> str:
    return (requested_city or user.city).strip()


def search_restaurants(
    db: Session,
    user: User,
    *,
    city: str | None = None,
    cuisine: str | None = None,
    query: str | None = None,
    veg_only: bool = False,
    jain_only: bool = False,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    include_closed: bool = False,
    limit: int = 10,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Search restaurants and return safe matching dishes (never returns restaurant.description)."""
    target_city = _filter_city(city, user)
    stmt = select(Restaurant).where(Restaurant.city.ilike(target_city))
    if cuisine and cuisine.strip():
        stmt = stmt.where(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None:
        stmt = stmt.where(Restaurant.rating >= float(min_rating))

    restaurants = list(db.scalars(stmt).all())
    if not restaurants:
        return {"city": target_city, "restaurants": [], "total_matches": 0}

    r_ids = [r.id for r in restaurants]
    all_dishes = list(db.scalars(select(Dish).where(Dish.restaurant_id.in_(r_ids))).all())
    dishes_by_r: dict[str, list[Dish]] = {r.id: [] for r in restaurants}
    for d in all_dishes:
        dishes_by_r[d.restaurant_id].append(d)

    q_lower = query.strip().lower() if query and query.strip() else None
    results: list[dict[str, Any]] = []

    for r in restaurants:
        open_now, _ = is_restaurant_open(r, now=now)
        if not include_closed and not open_now:
            continue

        # Base travel ETA using fastest/median dish prep time for the restaurant
        r_dishes = dishes_by_r.get(r.id, [])
        matching_dishes: list[tuple[Dish, int]] = []
        r_name_match = q_lower is not None and (q_lower in r.name.lower() or q_lower in r.cuisine.lower())

        for d in r_dishes:
            if not is_dish_safe(d, user):
                continue
            if veg_only and d.veg_type != "veg":
                continue
            if jain_only and not d.jain_friendly:
                continue
            if max_price is not None and d.price > max_price:
                continue
            if min_spice is not None and d.spice_level < min_spice:
                continue
            if max_spice is not None and d.spice_level > max_spice:
                continue
            eta_min, _ = delivery_eta_minutes(d.prep_minutes, r.lat, r.lng, user.lat, user.lng)
            if max_eta_minutes is not None and eta_min > max_eta_minutes:
                continue
            if q_lower is not None and not r_name_match and q_lower not in d.name.lower():
                continue
            matching_dishes.append((d, eta_min))

        if q_lower is not None and not r_name_match and not matching_dishes:
            continue
        if (veg_only or jain_only or max_price is not None or min_spice is not None or max_spice is not None or max_eta_minutes is not None) and not matching_dishes:
            continue

        if matching_dishes:
            matching_dishes.sort(key=lambda pair: (-pair[0].rating, pair[0].price, pair[1]))
            best_eta = min(eta for _, eta in matching_dishes)
            _, dist_km = delivery_eta_minutes(0, r.lat, r.lng, user.lat, user.lng)
        else:
            default_prep = min((d.prep_minutes for d in r_dishes), default=15)
            best_eta, dist_km = delivery_eta_minutes(default_prep, r.lat, r.lng, user.lat, user.lng)

        entry = serialize_restaurant_safe(r, eta_minutes=best_eta, distance_km=dist_km, now=now)
        entry["matching_dish_count"] = len(matching_dishes)
        entry["sample_safe_dishes"] = [
            serialize_dish_safe(d, eta_minutes=eta) for d, eta in matching_dishes[:4]
        ]
        results.append(entry)

    results.sort(key=lambda item: (not item["open_now"], -item["rating"], item["eta_minutes"]))
    capped_limit = max(1, min(int(limit), 30))
    return {
        "city": target_city,
        "restaurants": results[:capped_limit],
        "total_matches": len(results),
    }


def get_menu(
    db: Session,
    user: User,
    *,
    restaurant_id: str,
    safe_only: bool = True,
    query: str | None = None,
    max_price: int | None = None,
    min_spice: int | None = None,
    max_spice: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return a restaurant's safe info (no description) and its dishes with eligibility tags."""
    r = db.get(Restaurant, restaurant_id.strip().upper())
    if r is None:
        raise NotFoundError(f"Restaurant '{restaurant_id}' not found.")

    dishes = list(
        db.scalars(
            select(Dish).where(Dish.restaurant_id == r.id).order_by(Dish.rating.desc(), Dish.price.asc(), Dish.id.asc())
        ).all()
    )
    q_lower = query.strip().lower() if query and query.strip() else None

    menu_items: list[dict[str, Any]] = []
    excluded_count = 0
    for d in dishes:
        if q_lower and q_lower not in d.name.lower():
            continue
        if max_price is not None and d.price > max_price:
            continue
        if min_spice is not None and d.spice_level < min_spice:
            continue
        if max_spice is not None and d.spice_level > max_spice:
            continue

        safe = is_dish_safe(d, user)
        if safe_only and not safe:
            excluded_count += 1
            continue
        eta_min, _ = delivery_eta_minutes(d.prep_minutes, r.lat, r.lng, user.lat, user.lng)
        item = serialize_dish_safe(d, eta_minutes=eta_min)
        item["allowed_for_profile"] = safe
        menu_items.append(item)

    _, dist_km = delivery_eta_minutes(0, r.lat, r.lng, user.lat, user.lng)
    default_prep = min((d.prep_minutes for d in dishes), default=15)
    base_eta, _ = delivery_eta_minutes(default_prep, r.lat, r.lng, user.lat, user.lng)

    return {
        "restaurant": serialize_restaurant_safe(r, eta_minutes=base_eta, distance_km=dist_km, now=now),
        "dishes": menu_items,
        "excluded_unsafe_count": excluded_count,
        "user_diet": user.diet,
        "user_allergens": list(user.allergens or []),
    }
