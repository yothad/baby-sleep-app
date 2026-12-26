"""Chatbot endpoints: /api/babies/{baby_id}/chat

Parents only (WriteAccess). Each parent has their own conversation per baby.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select

from baby_sleep.chat.llm import chain_from_settings
from baby_sleep.chat.pipeline import ChatDeps, answer, load_rows
from baby_sleep.chat.safety import check_emergency
from baby_sleep.chat.sources import age_months
from baby_sleep.config import get_settings
from baby_sleep.deps import DB, WriteAccess
from baby_sleep.models import ChatMessage, ChatTrace
from baby_sleep.schemas import ChatAsk, ChatMessageOut, ChatTurnOut
from baby_sleep.services.chat_requests import ChatRequestError, ChatRequestService, QuestionWatch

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


def _over_daily_limit(db: DB, user_id: uuid.UUID, deps: ChatDeps) -> bool:
    """True once the parent has asked ``chat_messages_per_day`` questions in 24 hours.

    Counts saved questions, so a request id sent again (#71) never counts twice: its
    question is saved once. Questions that got the fixed emergency reply don't count: they
    cost no LLM call, and an emergency must not use up the questions left."""
    since = datetime.now(UTC) - timedelta(days=1)
    sent = db.scalar(
        select(func.count())
        .select_from(ChatMessage)
        .where(
            ChatMessage.user_id == user_id,
            ChatMessage.role == "user",
            ChatMessage.created_at >= since,
        )
    )
    emergencies = db.scalar(
        select(func.count())
        .select_from(ChatTrace)
        .where(
            ChatTrace.user_id == user_id,
            ChatTrace.kind == "emergency",
            ChatTrace.created_at >= since,
        )
    )
    return (sent or 0) - (emergencies or 0) >= deps.settings.chat_messages_per_day


def _turn(question: ChatMessage | None, reply: ChatMessage) -> ChatTurnOut:
    if question is None:  # never expected: answer() always saves it
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Question was not saved")
    return ChatTurnOut(
        question=ChatMessageOut.model_validate(question),
        answer=ChatMessageOut.model_validate(reply),
    )


@router.post("")
def ask(db: DB, access: WriteAccess, body: ChatAsk, deps: Deps) -> ChatTurnOut:
    """Ask the chatbot a question and return the saved question and answer.

    With a ``request_id`` (#71), the same question sent again (an automatic retry or
    "Try again") is answered once: a finished one returns its saved turn, one still being
    answered gets 409, and the id can't be reused for another question (422). Without one
    (older app versions), every request is a new question."""
    if not deps.chain:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The chatbot is not configured")
    user, baby, rid = access.user, access.baby, body.request_id
    requests = ChatRequestService(db)
    tracked = None
    try:
        if rid is not None:
            saved = requests.saved_turn(user.id, baby.id, rid, body.message)
            if saved is not None:  # already answered: no second LLM call, no second count
                return _turn(saved.question, saved.answer)
        # With the age, as in answer(): a fever is an alarm only for a young baby.
        today = datetime.now(ZoneInfo(baby.timezone)).date()
        emergency = check_emergency(body.message, deps.safety, age_months(baby, today))
        over_limit = _over_daily_limit(db, user.id, deps)
        if over_limit and emergency is None:  # a possible emergency is never refused
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Daily chat limit reached")
        if rid is not None:
            tracked = requests.claim(user.id, baby.id, rid, body.message)
    except ChatRequestError as e:
        raise HTTPException(e.status, str(e)) from None
    try:
        with QuestionWatch(db, user.id, baby.id) as watch:  # the question answer() saves (#93)
            reply = answer(db, baby, user, body.message, deps, over_limit=over_limit)
    except Exception:
        if tracked is not None:
            requests.fail(tracked)  # so the same id may be sent again
        raise
    question = watch.question_for(reply)
    if tracked is not None:
        # False (a newer attempt owns the row) still returns this attempt's own saved turn: it
        # is already in the chat history; the newer attempt's turn is the one replayed (#94).
        requests.finish(tracked, question, reply)
    return _turn(question, reply)
