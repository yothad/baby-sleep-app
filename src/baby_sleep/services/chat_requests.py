"""Chat request ids: ask each question once, however many times the phone sends it (#71).

Why: when the connection drops or a gateway times out (502/504) while the server is still
answering, the phone can't know whether the question arrived. "Try again" used to send it
a second time, so the server answered it twice (two saved questions, two LLM calls, two
counts against the daily limit). The phone now sends a random id with each question
(``crypto.randomUUID()``) and reuses it on every retry of that question, and this service
remembers each id in ``chat_requests``:

* no row yet: the request goes ahead ("in progress" until the chatbot answers);
* done: the saved question and answer are returned, without asking again;
* in progress: 409 "still answering"; the phone waits and sends again (from
  ``STALE_AFTER`` = 3 minutes on, a stuck one may be asked again);
* failed (the chatbot crashed): it goes ahead again. When the LLM providers fail, the
  chatbot still saves its fallback answer ("please try again later"), so that request
  is done, not failed: the same id gets that fallback back; a new question gets a new id;
* the same id with another baby or question: 422, and nothing about the other question.

Ids are per user (a unique constraint on user + request id). Rows older than a day are
ignored, so an id starts afresh after that (plan agreed on #71, point 5).

The chatbot itself (``chat/``) knows nothing of this: the chat router calls ``claim()``
before ``chat.pipeline.answer()`` and ``finish()`` / ``fail()`` after it.
"""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.models import ChatMessage, ChatRequest, ChatRequestStatus, utcnow

# Rows older than this are ignored: the same id is treated as a new request.
FORGET_AFTER = timedelta(days=1)
# An "in progress" row this old belongs to a request whose server died mid-answer (a
# restart or deploy), so it can never finish. Answering takes at most about 2 minutes
# (a 30 s timeout per LLM call, a fallback provider and one retry); from 3 minutes on
# (Yotam, 6 Dec) the same id may be sent again, instead of getting 409 until the row is
# forgotten a day later. The phone's 409 wait (CHAT_ANSWERING_MAX_WAIT_MS in app.js) gives
# up after 2 minutes, before this, so a "Try again" between 2 and 3 minutes still gets
# 409 (and waits), and one from 3 minutes on asks again.
STALE_AFTER = timedelta(minutes=3)


def question_hash(question: str) -> str:
    """SHA-256 (hex, 64 characters) of the question as the chatbot sees it (stripped).

    Only the hash is stored, so the table never holds the parent's text."""
    return hashlib.sha256(question.strip().encode("utf-8")).hexdigest()


class ChatRequestError(Exception):
    """A request id that can't be used now. ``status`` is the HTTP code to answer with."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class SavedTurn:
    """A question and its answer, both already saved."""

    question: ChatMessage
    answer: ChatMessage


def question_for(db: Session, answer: ChatMessage) -> ChatMessage | None:
    """The parent's question that ``answer`` replies to.

    The chatbot saves both together, the question 1 ms before its answer
    (``chat.pipeline._finish``), so it is that parent's latest question for this baby
    up to the answer's time."""
    return db.scalar(
        select(ChatMessage)
        .where(
            ChatMessage.baby_id == answer.baby_id,
            ChatMessage.user_id == answer.user_id,
            ChatMessage.role == "user",
            ChatMessage.created_at <= answer.created_at,
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(1)
    )


class ChatRequestService:
    """Tracks chat request ids for one database session (one HTTP request)."""

    def __init__(self, db: Session) -> None:
        self.db = db

    def saved_turn(
        self, user_id: uuid.UUID, baby_id: uuid.UUID, request_id: uuid.UUID, question: str
    ) -> SavedTurn | None:
        """The saved turn if this request was already answered, else None (ask it now).

        Raises ChatRequestError: 422 if the id was used for another baby or question,
        409 if that request is still being answered."""
        row = self._row(user_id, request_id)
        if row is None or self._may_start(row, baby_id, question, utcnow()):
            return None
        # Only a done row with its answer gets here (see _may_start).
        answer = self.db.get(ChatMessage, row.message_id)
        q = question_for(self.db, answer) if answer else None
        if answer is None or q is None:  # pragma: no cover - deleted only with the baby
            return None
        return SavedTurn(question=q, answer=answer)

    def claim(
        self, user_id: uuid.UUID, baby_id: uuid.UUID, request_id: uuid.UUID, question: str
    ) -> ChatRequest:
        """Mark this request as being answered now, and commit, so a second request with the
        same id (another server worker) sees it. Call after ``saved_turn()`` returned None.

        Raises ChatRequestError 409 if another request with this id got there first, and
        the same errors as ``saved_turn()``."""
        now = utcnow()
        digest = question_hash(question)
        row = self._row(user_id, request_id)
        if row is None:
            row = ChatRequest(
                user_id=user_id,
                baby_id=baby_id,
                request_id=request_id,
                question_hash=digest,
                status=ChatRequestStatus.IN_PROGRESS,
                created_at=now,
            )
            self.db.add(row)
            try:
                self.db.commit()
            except IntegrityError:  # the same id arrived twice at the same moment
                self.db.rollback()
                raise ChatRequestError("Still answering this question", 409) from None
            return row
        if not self._may_start(row, baby_id, question, now):  # pragma: no cover - done now
            raise ChatRequestError("Still answering this question", 409)
        # Start again (a failed, stuck or forgotten request). Only if the row is unchanged
        # since we read it: two retries at the same moment must not both go ahead.
        result = self.db.execute(
            update(ChatRequest)
            .where(
                ChatRequest.id == row.id,
                ChatRequest.status == row.status,
                ChatRequest.created_at == row.created_at,
            )
            .values(
                baby_id=baby_id,
                question_hash=digest,
                status=ChatRequestStatus.IN_PROGRESS,
                message_id=None,
                created_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        self.db.commit()
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise ChatRequestError("Still answering this question", 409)
        self.db.refresh(row)
        return row

    def finish(self, row: ChatRequest, answer: ChatMessage) -> None:
        """The chatbot answered (and saved the turn): later requests with this id get it."""
        row.status = ChatRequestStatus.DONE
        row.message_id = answer.id
        self.db.commit()

    def fail(self, row: ChatRequest) -> None:
        """The chatbot crashed: undo anything half-saved and allow the id to be sent again."""
        self.db.rollback()
        row.status = ChatRequestStatus.FAILED
        self.db.commit()

    # ---------- helpers ----------

    def _row(self, user_id: uuid.UUID, request_id: uuid.UUID) -> ChatRequest | None:
        return self.db.scalar(
            select(ChatRequest).where(
                ChatRequest.user_id == user_id, ChatRequest.request_id == request_id
            )
        )

    @staticmethod
    def _may_start(row: ChatRequest, baby_id: uuid.UUID, question: str, now: datetime) -> bool:
        """True if a request may be answered now despite ``row`` (its earlier use of the id);
        False if ``row`` is done and its saved turn should be returned instead.

        Raises ChatRequestError for an id used for another question, or still in progress."""
        age = now - row.created_at
        if age > FORGET_AFTER:
            return True  # too old to matter: a new request (plan point 5)
        if row.baby_id != baby_id or row.question_hash != question_hash(question):
            # Yotam's rule: one id, one question. Never answer with another question's turn.
            raise ChatRequestError("This request id was already used for a different question", 422)
        if row.status == ChatRequestStatus.FAILED:
            return True
        if row.status == ChatRequestStatus.IN_PROGRESS:
            if age >= STALE_AFTER:  # its server died mid-answer: ask again
                return True
            raise ChatRequestError("Still answering this question", 409)
        return row.message_id is None  # done; no answer only if it was deleted
