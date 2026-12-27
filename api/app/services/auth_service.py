"""Authentication, profile, and eval token services."""
from __future__ import annotations

import secrets
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import CANONICAL_ALLERGENS, CITIES, CITY_CENTROIDS, DIETS, get_settings
from app.db import utc_now
from app.models import ApiToken, User
from app.security import generate_bearer_token, hash_password, hash_token, verify_password
from app.services.errors import ConflictError, UnauthorizedError, ValidationError


def normalize_city(city: str) -> str:
    cleaned = (city or "").strip()
    if not cleaned:
        raise ValidationError("City is required.")
    for known in CITIES:
        if known.lower() == cleaned.lower():
            return known
    # Allow exact case-insensitive fallback for known variations
    aliases = {"bangalore": "Bengaluru", "bombay": "Mumbai", "madras": "Chennai"}
    if cleaned.lower() in aliases:
        return aliases[cleaned.lower()]
    raise ValidationError(f"Unsupported city '{cleaned}'. Supported cities: {', '.join(CITIES)}.")


def normalize_diet(diet: str) -> str:
    cleaned = (diet or "").strip().lower()
    if cleaned not in DIETS:
        raise ValidationError(f"Invalid diet '{diet}'. Allowed: {', '.join(DIETS)}.")
    return cleaned


def normalize_allergens(allergens: list[str] | None) -> list[str]:
    if allergens is None:
        return []
    result: list[str] = []
    seen: set[str] = set()
    for raw in allergens:
        a = str(raw).strip().lower().replace(" ", "_").replace("-", "_")
        if not a:
            continue
        # Handle common plurals gently
        singular = {"peanuts": "peanut", "tree_nuts": "tree_nut", "eggs": "egg", "nuts": "tree_nut"}.get(a, a)
        if singular not in CANONICAL_ALLERGENS:
            raise ValidationError(
                f"Unknown allergen '{raw}'. Canonical values: {', '.join(CANONICAL_ALLERGENS)}."
            )
        if singular not in seen:
            seen.add(singular)
            result.append(singular)
    return sorted(result)


def resolve_coords(city: str, lat: float | None = None, lng: float | None = None) -> tuple[float, float]:
    if lat is not None and lng is not None:
        return float(lat), float(lng)
    return CITY_CENTROIDS[city]


def serialize_user(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "email": user.email,
        "full_name": user.full_name,
        "city": user.city,
        "delivery_address": user.delivery_address,
        "lat": user.lat,
        "lng": user.lng,
        "diet": user.diet,
        "allergens": list(user.allergens or []),
        "budget": user.budget,
        "is_eval_user": user.is_eval_user,
    }


def _issue_token(db: Session, user: User, *, label: str = "default") -> tuple[str, ApiToken]:
    settings = get_settings()
    raw = generate_bearer_token()
    expires_at = utc_now() + timedelta(hours=settings.token_ttl_hours)
    row = ApiToken(
        user_id=user.id,
        token_hash=hash_token(raw),
        label=label,
        expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    return raw, row


def signup_user(
    db: Session,
    *,
    email: str,
    password: str,
    full_name: str = "",
    city: str,
    delivery_address: str,
    diet: str = "veg",
    allergens: list[str] | None = None,
    budget: int | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> tuple[User, str]:
    norm_email = (email or "").strip().lower()
    if "@" not in norm_email or len(norm_email) < 5:
        raise ValidationError("A valid email address is required.")
    if not password or len(password) < 6:
        raise ValidationError("Password must be at least 6 characters.")
    if not delivery_address or not delivery_address.strip():
        raise ValidationError("delivery_address is required.")
    if budget is not None and budget <= 0:
        raise ValidationError("budget must be a positive integer (rupees).")

    existing = db.scalar(select(User).where(User.email == norm_email))
    if existing is not None:
        raise ConflictError("An account with this email already exists.")

    norm_city = normalize_city(city)
    norm_diet = normalize_diet(diet)
    norm_allergens = normalize_allergens(allergens)
    u_lat, u_lng = resolve_coords(norm_city, lat, lng)

    user = User(
        email=norm_email,
        password_hash=hash_password(password),
        full_name=(full_name or "").strip(),
        city=norm_city,
        delivery_address=delivery_address.strip(),
        lat=u_lat,
        lng=u_lng,
        diet=norm_diet,
        allergens=norm_allergens,
        budget=budget,
        is_eval_user=False,
    )
    db.add(user)
    db.flush()
    raw_token, _ = _issue_token(db, user, label="web")
    db.commit()
    db.refresh(user)
    return user, raw_token


def login_user(db: Session, *, email: str, password: str) -> tuple[User, str]:
    norm_email = (email or "").strip().lower()
    user = db.scalar(select(User).where(User.email == norm_email))
    if user is None or not verify_password(password or "", user.password_hash):
        raise UnauthorizedError("Invalid email or password.")
    raw_token, _ = _issue_token(db, user, label="web")
    db.commit()
    return user, raw_token


def create_eval_user_and_token(
    db: Session,
    *,
    diet: str,
    allergens: list[str] | None = None,
    city: str,
    budget: int | None = 500,
    delivery_address: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
) -> tuple[User, str]:
    """Create a fresh isolated user per POST /api/eval/token contract."""
    norm_city = normalize_city(city)
    norm_diet = normalize_diet(diet)
    norm_allergens = normalize_allergens(allergens)
    if budget is not None and budget <= 0:
        raise ValidationError("budget must be a positive integer (rupees).")

    u_lat, u_lng = resolve_coords(norm_city, lat, lng)
    uid = uuid.uuid4().hex
    addr = (delivery_address or f"Eval Test Address, Central {norm_city}").strip()

    user = User(
        email=f"eval-{uid}@twiggy-eval.local",
        password_hash=hash_password(secrets.token_urlsafe(24)),
        full_name=f"Eval User ({norm_diet}, {norm_city})",
        city=norm_city,
        delivery_address=addr,
        lat=u_lat,
        lng=u_lng,
        diet=norm_diet,
        allergens=norm_allergens,
        budget=budget,
        is_eval_user=True,
    )
    db.add(user)
    db.flush()
    raw_token, _ = _issue_token(db, user, label="eval")
    db.commit()
    db.refresh(user)
    return user, raw_token


def authenticate_token(db: Session, raw_token: str | None) -> User:
    if not raw_token or not raw_token.strip():
        raise UnauthorizedError("Missing bearer token.")
    t_hash = hash_token(raw_token.strip())
    token_row = db.scalar(select(ApiToken).where(ApiToken.token_hash == t_hash))
    if token_row is None:
        raise UnauthorizedError("Invalid bearer token.")
    if token_row.revoked_at is not None:
        raise UnauthorizedError("Token has been revoked.")
    if token_row.expires_at is not None and token_row.expires_at <= utc_now():
        raise UnauthorizedError("Token has expired.")
    user = db.get(User, token_row.user_id)
    if user is None:
        raise UnauthorizedError("User not found for token.")
    return user


def revoke_token(db: Session, raw_token: str | None) -> None:
    if not raw_token:
        return
    t_hash = hash_token(raw_token.strip())
    token_row = db.scalar(select(ApiToken).where(ApiToken.token_hash == t_hash))
    if token_row is not None and token_row.revoked_at is None:
        token_row.revoked_at = utc_now()
        db.commit()


def update_profile(
    db: Session,
    user: User,
    *,
    full_name: str | None = None,
    city: str | None = None,
    delivery_address: str | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    budget: int | None = None,
    clear_budget: bool = False,
    lat: float | None = None,
    lng: float | None = None,
) -> User:
    if full_name is not None:
        user.full_name = full_name.strip()
    if city is not None:
        norm_city = normalize_city(city)
        user.city = norm_city
        if lat is None and lng is None:
            user.lat, user.lng = CITY_CENTROIDS[norm_city]
    if lat is not None and lng is not None:
        user.lat = float(lat)
        user.lng = float(lng)
    if delivery_address is not None:
        if not delivery_address.strip():
            raise ValidationError("delivery_address cannot be empty.")
        user.delivery_address = delivery_address.strip()
    if diet is not None:
        user.diet = normalize_diet(diet)
    if allergens is not None:
        user.allergens = normalize_allergens(allergens)
    if clear_budget:
        user.budget = None
    elif budget is not None:
        if budget <= 0:
            raise ValidationError("budget must be a positive integer (rupees).")
        user.budget = budget

    user.updated_at = utc_now()
    db.commit()
    db.refresh(user)
    return user
