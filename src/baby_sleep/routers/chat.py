"""Chatbot endpoints: /api/babies/{baby_id}/chat

Parents only (WriteAccess). Each parent has their own conversation per baby.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from baby_sleep.chat.llm import chain_from_settings
from baby_sleep.chat.pipeline import ChatDeps, answer, load_rows
from baby_sleep.config import get_settings
from baby_sleep.deps import DB, WriteAccess
from baby_sleep.models import ChatMessage
from baby_sleep.schemas import ChatAsk, ChatMessageOut, ChatTurnOut

router = APIRouter(prefix="/api/babies/{baby_id}/chat", tags=["chat"])


def get_chat_deps() -> ChatDeps:
    """Overridden in tests with a FakeProvider."""
    s = get_settings()
    return ChatDeps(settings=s, chain=chain_from_settings(s))


Deps = Annotated[ChatDeps, Depends(get_chat_deps)]


@router.get("")
def history(
    db: DB, access: WriteAccess, limit: int = Query(default=50, ge=1, le=200)
) -> list[ChatMessageOut]:
    rows = load_rows(db, access.baby.id, access.user.id, limit)
    return [ChatMessageOut.model_validate(r) for r in rows]


@router.post("")
def ask(db: DB, access: WriteAccess, body: ChatAsk, deps: Deps) -> ChatTurnOut:
    if not deps.chain:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The chatbot is not configured")
    since = datetime.now(UTC) - timedelta(days=1)
    sent = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(
            ChatMessage.user_id == access.user.id,
            ChatMessage.role == "user",
            ChatMessage.created_at >= since,
        )
    )
    if (sent or 0) >= deps.settings.chat_messages_per_day:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Daily chat limit reached")
    reply = answer(db, access.baby, access.user, body.message, deps)
    question = db.scalar(
        select(ChatMessage)
        .where(
            ChatMessage.baby_id == access.baby.id,
            ChatMessage.user_id == access.user.id,
            ChatMessage.role == "user",
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(1)
    )
    if question is None:  # pragma: no cover - answer() always saves it
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Question was not saved")
    return ChatTurnOut(
        question=ChatMessageOut.model_validate(question),
        answer=ChatMessageOut.model_validate(reply),
    )
