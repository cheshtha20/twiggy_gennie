"""FastAPI auth dependencies extracting user strictly from verified bearer token."""
from __future__ import annotations

from fastapi import Depends, Header
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.security import extract_bearer_token
from app.services.auth_service import authenticate_token
from app.services.errors import UnauthorizedError


def get_raw_token(authorization: str | None = Header(default=None)) -> str:
    token = extract_bearer_token(authorization)
    if not token:
        raise UnauthorizedError("Missing or malformed Authorization: Bearer <token> header.")
    return token


def get_current_user(
    raw_token: str = Depends(get_raw_token),
    db: Session = Depends(get_db),
) -> User:
    return authenticate_token(db, raw_token)
