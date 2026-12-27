"""Genie streaming chat REST endpoints (G1)."""
from __future__ import annotations

from collections.abc import AsyncGenerator

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.agent.runner import (
    format_sse,
    get_session_messages,
    list_sessions,
    run_genie_turn_stream,
)
from app.db import get_db
from app.models import User
from app.rest.deps import get_current_user, get_raw_token

router = APIRouter(prefix="/api/chat", tags=["chat"])


class ChatRequest(BaseModel):
    message: str
    session_id: str | None = None


@router.get("/sessions")
def get_sessions(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return {"sessions": list_sessions(db, user)}


@router.get("/sessions/{session_id}/messages")
def get_messages(
    session_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    return {"messages": get_session_messages(db, user, session_id)}


@router.post("/stream")
async def chat_stream(
    payload: ChatRequest,
    user: User = Depends(get_current_user),
    raw_token: str = Depends(get_raw_token),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    async def event_gen() -> AsyncGenerator[str, None]:
        async for evt in run_genie_turn_stream(
            db,
            user,
            raw_token,
            message=payload.message,
            session_id=payload.session_id,
        ):
            yield format_sse(evt)

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
