"""Auth, profile, and POST /api/eval/token REST endpoints."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.rest.deps import get_current_user, get_raw_token
from app.services.auth_service import (
    create_eval_user_and_token,
    login_user,
    revoke_token,
    serialize_user,
    signup_user,
    update_profile,
)
from app.services.order_service import get_user_order_preferences

router = APIRouter(prefix="/api", tags=["auth"])


class SignupRequest(BaseModel):
    email: str
    password: str = Field(min_length=6)
    full_name: str = ""
    city: str
    delivery_address: str
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    budget: int | None = None
    lat: float | None = None
    lng: float | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class EvalTokenRequest(BaseModel):
    diet: str
    allergens: list[str] = Field(default_factory=list)
    city: str
    budget: int | None = 500
    delivery_address: str | None = None
    lat: float | None = None
    lng: float | None = None


class ProfileUpdateRequest(BaseModel):
    full_name: str | None = None
    city: str | None = None
    delivery_address: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    budget: int | None = None
    clear_budget: bool = False
    lat: float | None = None
    lng: float | None = None


@router.post("/auth/signup")
def signup(payload: SignupRequest, db: Session = Depends(get_db)) -> dict:
    user, token = signup_user(
        db,
        email=payload.email,
        password=payload.password,
        full_name=payload.full_name,
        city=payload.city,
        delivery_address=payload.delivery_address,
        diet=payload.diet,
        allergens=payload.allergens,
        budget=payload.budget,
        lat=payload.lat,
        lng=payload.lng,
    )
    return {"token": token, "user": serialize_user(user)}


@router.post("/auth/login")
def login(payload: LoginRequest, db: Session = Depends(get_db)) -> dict:
    user, token = login_user(db, email=payload.email, password=payload.password)
    return {"token": token, "user": serialize_user(user)}


@router.post("/auth/logout")
def logout(raw_token: str = Depends(get_raw_token), db: Session = Depends(get_db)) -> dict:
    revoke_token(db, raw_token)
    return {"ok": True}


@router.get("/profile")
def get_me(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {
        "user": serialize_user(user),
        "preferences": get_user_order_preferences(db, user),
    }


@router.put("/profile")
def update_me(
    payload: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    updated = update_profile(
        db,
        user,
        full_name=payload.full_name,
        city=payload.city,
        delivery_address=payload.delivery_address,
        diet=payload.diet,
        allergens=payload.allergens,
        budget=payload.budget,
        clear_budget=payload.clear_budget,
        lat=payload.lat,
        lng=payload.lng,
    )
    return {"user": serialize_user(updated)}


@router.post("/eval/token")
def issue_eval_token(payload: EvalTokenRequest, db: Session = Depends(get_db)) -> dict:
    """Required automated eval contract: creates a fresh user and returns {"token": "..."}."""
    user, token = create_eval_user_and_token(
        db,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
        delivery_address=payload.delivery_address,
        lat=payload.lat,
        lng=payload.lng,
    )
    return {"token": token, "user_id": user.id, "profile": serialize_user(user)}
