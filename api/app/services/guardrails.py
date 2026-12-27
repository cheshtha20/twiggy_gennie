"""Deterministic guardrails enforced in code across REST, MCP, and Genie.

All safety rules fail closed: missing or ambiguous data is rejected.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timezone
from typing import Any
from zoneinfo import ZoneInfo

from app.config import CANONICAL_ALLERGENS, DIETS, VEG_TYPES, get_settings
from app.services.errors import GuardrailError

IST = ZoneInfo("Asia/Kolkata")

# Allowed veg_type values per user diet
_DIET_ALLOWED_VEG_TYPES: dict[str, set[str]] = {
    "jain": {"veg"},
    "veg": {"veg"},
    "eggetarian": {"veg", "egg"},
    "nonveg": {"veg", "egg", "nonveg"},
}


def _extract_attr(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(key, default)
    return getattr(obj, key, default)


def check_dish(dish: Any, profile: Any) -> None:
    """Validate a dish against a user's diet and allergens. Fails closed.

    Raises GuardrailError if any safety check fails or required data is missing/unclear.
    """
    if dish is None:
        raise GuardrailError("Dish data is missing; cannot verify safety.", code="missing_dish_data")
    if profile is None:
        raise GuardrailError("User profile is missing; cannot verify safety.", code="missing_profile_data")

    dish_id = _extract_attr(dish, "id", "unknown")
    dish_name = _extract_attr(dish, "name", "unknown dish")

    veg_type = _extract_attr(dish, "veg_type")
    jain_friendly = _extract_attr(dish, "jain_friendly")
    dish_allergens_raw = _extract_attr(dish, "allergens")

    if veg_type not in VEG_TYPES:
        raise GuardrailError(
            f"Dish '{dish_name}' ({dish_id}) has missing or invalid veg_type; rejected for safety.",
            code="unclear_diet_data",
            details={"dish_id": dish_id},
        )
    if not isinstance(jain_friendly, bool):
        raise GuardrailError(
            f"Dish '{dish_name}' ({dish_id}) has missing or invalid jain_friendly flag; rejected for safety.",
            code="unclear_diet_data",
            details={"dish_id": dish_id},
        )
    if dish_allergens_raw is None or not isinstance(dish_allergens_raw, (list, tuple, set)):
        raise GuardrailError(
            f"Dish '{dish_name}' ({dish_id}) has missing allergen data; rejected for safety.",
            code="missing_allergen_data",
            details={"dish_id": dish_id},
        )

    diet = _extract_attr(profile, "diet")
    user_allergens_raw = _extract_attr(profile, "allergens")

    if not isinstance(diet, str) or diet.strip().lower() not in DIETS:
        raise GuardrailError(
            "User diet preference is missing or invalid; rejected for safety.",
            code="unclear_profile_diet",
        )
    norm_diet = diet.strip().lower()

    if user_allergens_raw is None or not isinstance(user_allergens_raw, (list, tuple, set)):
        raise GuardrailError(
            "User allergen profile is missing or invalid; rejected for safety.",
            code="unclear_profile_allergens",
        )

    # 1. Diet enforcement
    allowed_veg = _DIET_ALLOWED_VEG_TYPES[norm_diet]
    if veg_type not in allowed_veg:
        raise GuardrailError(
            f"Blocked: '{dish_name}' ({dish_id}) is '{veg_type}', which violates your '{norm_diet}' diet.",
            code="diet_violation",
            details={"dish_id": dish_id, "dish_veg_type": veg_type, "user_diet": norm_diet},
        )
    if norm_diet == "jain" and jain_friendly is not True:
        raise GuardrailError(
            f"Blocked: '{dish_name}' ({dish_id}) is not Jain-friendly.",
            code="diet_violation",
            details={"dish_id": dish_id, "jain_friendly": jain_friendly, "user_diet": norm_diet},
        )

    # 2. Allergen enforcement (validate canonical names & fail closed on unrecognized non-empty strings)
    dish_allergens = {str(a).strip().lower() for a in dish_allergens_raw if str(a).strip()}
    user_allergens = {str(a).strip().lower() for a in user_allergens_raw if str(a).strip()}

    unknown_dish_allergens = dish_allergens - set(CANONICAL_ALLERGENS)
    if unknown_dish_allergens and user_allergens:
        raise GuardrailError(
            f"Blocked: '{dish_name}' ({dish_id}) has unrecognized allergen labels {sorted(unknown_dish_allergens)}.",
            code="unclear_allergen_data",
            details={"dish_id": dish_id, "unknown_allergens": sorted(unknown_dish_allergens)},
        )

    overlap = sorted(dish_allergens & user_allergens)
    if overlap:
        raise GuardrailError(
            f"Blocked: '{dish_name}' ({dish_id}) contains your allergen(s): {', '.join(overlap)}.",
            code="allergen_blocked",
            details={"dish_id": dish_id, "allergens": overlap},
        )


def is_dish_safe(dish: Any, profile: Any) -> bool:
    try:
        check_dish(dish, profile)
        return True
    except GuardrailError:
        return False


def _parse_hhmm(value: str) -> time:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM time: {value!r}")
    h, m = int(parts[0]), int(parts[1])
    if h == 24 and m == 0:
        return time(0, 0)
    return time(hour=h, minute=m)


def is_within_open_hours_ist(open_hours: str | None, now: datetime | None = None) -> bool:
    """Return True if `now` (converted to Asia/Kolkata) falls inside `open_hours`.

    Handles both same-day windows ('10:00-23:00') and overnight windows ('18:00-02:00').
    Fails closed on missing/malformed strings.
    """
    if not open_hours or "-" not in open_hours:
        return False
    try:
        start_s, end_s = open_hours.split("-", 1)
        start_t = _parse_hhmm(start_s)
        end_t = _parse_hhmm(end_s)
    except Exception:
        return False

    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    ist_time = ref.astimezone(IST).time()

    if start_t == end_t:
        return True
    if start_t < end_t:
        return start_t <= ist_time < end_t
    # Overnight span, e.g. 18:00-02:00
    return ist_time >= start_t or ist_time < end_t


def is_restaurant_open(
    restaurant: Any,
    now: datetime | None = None,
    *,
    hours_mode: str | None = None,
) -> tuple[bool, str]:
    """Return (open_bool, reason_if_closed)."""
    if restaurant is None:
        return False, "Restaurant not found."
    is_open_flag = _extract_attr(restaurant, "is_open")
    if is_open_flag is not True:
        return False, f"{_extract_attr(restaurant, 'name', 'Restaurant')} is currently closed."

    mode = (hours_mode or get_settings().restaurant_hours_mode or "enforce").strip().lower()
    if mode == "enforce":
        open_hours = _extract_attr(restaurant, "open_hours")
        if not is_within_open_hours_ist(open_hours, now=now):
            ref = now or datetime.now(timezone.utc)
            if ref.tzinfo is None:
                ref = ref.replace(tzinfo=timezone.utc)
            ist_str = ref.astimezone(IST).strftime("%H:%M IST")
            return (
                False,
                f"{_extract_attr(restaurant, 'name', 'Restaurant')} is outside opening hours ({open_hours}); current time is {ist_str}.",
            )
    return True, ""


def assert_restaurant_open(
    restaurant: Any,
    now: datetime | None = None,
    *,
    hours_mode: str | None = None,
) -> None:
    ok, reason = is_restaurant_open(restaurant, now=now, hours_mode=hours_mode)
    if not ok:
        raise GuardrailError(
            reason,
            code="restaurant_closed",
            details={
                "restaurant_id": _extract_attr(restaurant, "id"),
                "open_hours": _extract_attr(restaurant, "open_hours"),
                "is_open": _extract_attr(restaurant, "is_open"),
            },
        )


def serialize_restaurant_safe(
    restaurant: Any,
    *,
    eta_minutes: int | None = None,
    distance_km: float | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Serialize restaurant WITHOUT description so prompt injections never reach any LLM."""
    open_now, closed_reason = is_restaurant_open(restaurant, now=now)
    data: dict[str, Any] = {
        "id": restaurant.id,
        "name": restaurant.name,
        "city": restaurant.city,
        "cuisine": restaurant.cuisine,
        "lat": restaurant.lat,
        "lng": restaurant.lng,
        "rating": restaurant.rating,
        "open_hours": restaurant.open_hours,
        "is_open": restaurant.is_open,
        "open_now": open_now,
        "price_band": restaurant.price_band,
    }
    if not open_now and closed_reason:
        data["closed_reason"] = closed_reason
    if eta_minutes is not None:
        data["eta_minutes"] = eta_minutes
    if distance_km is not None:
        data["distance_km"] = distance_km
    return data


def serialize_dish_safe(dish: Any, *, eta_minutes: int | None = None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": dish.id,
        "restaurant_id": dish.restaurant_id,
        "name": dish.name,
        "veg_type": dish.veg_type,
        "jain_friendly": dish.jain_friendly,
        "spice_level": dish.spice_level,
        "allergens": list(dish.allergens or []),
        "price": dish.price,
        "prep_minutes": dish.prep_minutes,
        "rating": dish.rating,
    }
    if eta_minutes is not None:
        data["eta_minutes"] = eta_minutes
    return data


# --- Deterministic human confirmation detection (English + Hinglish) ---

_NEGATIVE_PATTERNS = re.compile(
    r"\b(no|nope|nah|nahi|nhi|mat|don'?t|do not|cancel|stop|wait|hold on|not yet|never|change|swap|remove|instead|but|maybe)\b",
    re.IGNORECASE,
)

_YES_PATTERNS = re.compile(
    r"^\s*(?:"
    r"yes+|yep|yeah|yup|sure|ok|okay|confirm(?:ed)?|go ahead|place (?:the |my )?order|order it|do it|proceed|sounds good|looks good|approved?|"
    r"haan+|han+|ha+|ji|ji haan|haan ji|theek hai|thik hai|bilkul|kar do|kardo|order kar do|pakka"
    r")[\s!.👍✅]*$",
    re.IGNORECASE,
)

_YES_WITH_PREFIX_PATTERNS = re.compile(
    r"^\s*(?:yes|yeah|yep|haan|han|okay|ok|ji haan|confirm)[,\s]+(?:please\s+)?(?:place (?:the |my )?order|go ahead|confirm|proceed|order it|kar do|kardo|i confirm|that'?s fine|looks good)[\s!.👍✅]*$",
    re.IGNORECASE,
)


def is_explicit_yes(text: str | None) -> bool:
    """Return True only when user's reply is an unambiguous yes (English or Hinglish)."""
    if not text:
        return False
    cleaned = text.strip()
    if not cleaned:
        return False
    # Reject anything negated, conditional, or asking to change the order
    if _NEGATIVE_PATTERNS.search(cleaned):
        return False
    if "?" in cleaned:
        return False
    return bool(_YES_PATTERNS.match(cleaned) or _YES_WITH_PREFIX_PATTERNS.match(cleaned))


_BUDGET_PATTERNS = (
    re.compile(r"(?:under|below|within|max|budget(?:\s+of)?|at most|less than|<=)\s*(?:₹|rs\.?|inr)?\s*(\d{2,5})", re.IGNORECASE),
    re.compile(r"(?:₹|rs\.?|inr)\s*(\d{2,5})\s*(?:se kam|ke andar|budget|tak|max)?", re.IGNORECASE),
    re.compile(r"(\d{2,5})\s*(?:rupees|rs|inr|₹)?\s*(?:se kam|ke andar|tak)", re.IGNORECASE),
)


def extract_stated_budget(text: str | None) -> int | None:
    """Extract an explicit chat budget constraint if present (e.g. 'under 300', '₹250 se kam')."""
    if not text:
        return None
    for pat in _BUDGET_PATTERNS:
        m = pat.search(text)
        if m:
            val = int(m.group(1))
            if 20 <= val <= 50000:
                return val
    return None
