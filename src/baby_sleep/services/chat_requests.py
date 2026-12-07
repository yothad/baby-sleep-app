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

A done row keeps both the answer's and the question's message ids (#93), so the replay
returns exactly that pair. Rows from before #93 have no question id; for them the
question is found from the answer by time (``question_for``).

The chatbot itself (``chat/``) knows nothing of this: the chat router calls ``claim()``
before ``chat.pipeline.answer()`` and ``finish()`` / ``fail()`` after it.
``chat.pipeline.answer()`` returns only the answer, so the router finds out which question
it saved with ``QuestionWatch`` (it sees the question being written to the database).
If the watch ever sees no question, or several, the time-based lookup is used instead.
"""

import hashlib
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import TracebackType

from sqlalchemy import event, inspect, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, UOWTransaction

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
    """The parent's question that ``answer`` replies to, found by time.

    Only a fallback since #93, for rows saved before the question's id was stored. The
    chatbot saves both together, the question 1 ms before its answer
    (``chat.pipeline._finish``), so it is that parent's latest question for this baby up
    to the answer's time."""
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


# The key under which a running QuestionWatch sits in ``Session.info``.
_WATCH_KEY = "baby_sleep.question_watch"


class QuestionWatch:
    """Notes the parent's question saved through one database session inside a ``with``.

    Why: ``chat.pipeline.answer()`` saves the question and its answer but returns only the
    answer, and the chatbot's code is Track B's (not changed here). Watching the session's
    writes gives the exact question row it saved, so the router can return and store that
    one (#93) instead of guessing it by time.

    Remove this class when ``chat.pipeline.answer()`` returns the question too (Track B):
    the router can then take the question from it.

    How: one ``after_flush`` listener for all sessions is registered once, below (SQLAlchemy
    advises against adding and removing listeners per request). It does nothing unless the
    session has a watch in ``session.info``, which only this ``with`` puts there, so each
    request sees only its own session's writes. Only this parent's questions for this baby
    count.

    Usage::

        with QuestionWatch(db, user.id, baby.id) as watch:
            reply = answer(db, baby, user, text, deps)
        question = watch.question_for(reply)
    """

    def __init__(self, db: Session, user_id: uuid.UUID, baby_id: uuid.UUID) -> None:
        self.db = db
        self.user_id = user_id
        self.baby_id = baby_id
        self.saved: list[ChatMessage] = []

    def __enter__(self) -> "QuestionWatch":
        self.db.info[_WATCH_KEY] = self
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.db.info.pop(_WATCH_KEY, None)

    def collect(self, inserted: Iterable[object]) -> None:
        """Keep the rows of one flush that are this parent's questions for this baby."""
        self.saved.extend(
            obj
            for obj in inserted
            if isinstance(obj, ChatMessage)
            and obj.role == "user"
            and obj.user_id == self.user_id
            and obj.baby_id == self.baby_id
        )

    def question_for(self, answer: ChatMessage) -> ChatMessage | None:
        """The question saved with ``answer`` inside the ``with``.

        A row that was flushed and then rolled back is no longer persistent, and is skipped.
        ``answer()`` saves exactly one question; if that ever changed (none, or several),
        fall back to the time-based lookup rather than guess between them."""
        kept = [q for q in self.saved if inspect(q).persistent]
        if len(kept) == 1:
            return kept[0]
        return question_for(self.db, answer)


@event.listens_for(Session, "after_flush")
def _collect_questions(session: Session, _flush: UOWTransaction) -> None:
    """The one listener behind QuestionWatch. ``session.new`` still lists the rows this
    flush inserted."""
    watch = session.info.get(_WATCH_KEY)
    if isinstance(watch, QuestionWatch):
        watch.collect(session.new)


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
        q = None
        if row.question_message_id is not None:  # exactly the question asked (#93)
            q = self.db.get(ChatMessage, row.question_message_id)
        if q is None and answer is not None:  # a row from before #93: find it by time
            q = question_for(self.db, answer)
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
                question_message_id=None,
                created_at=now,
            )
            .execution_options(synchronize_session=False)
        )
        self.db.commit()
        if result.rowcount != 1:  # type: ignore[attr-defined]
            raise ChatRequestError("Still answering this question", 409)
        self.db.refresh(row)
        return row

    def finish(self, row: ChatRequest, question: ChatMessage | None, answer: ChatMessage) -> None:
        """The chatbot answered (and saved the turn): later requests with this id get
        exactly this question and answer back. Without a question (never expected) the
        replay finds it by time, like a row from before #93."""
        self._mark_done(row, answer, question)
        try:
            self.db.commit()
        except IntegrityError:
            # The question is not in the database after all (never expected: QuestionWatch
            # keeps only saved rows). Don't leave the row "in progress": store the answer
            # alone, and the replay finds the question by time.
            self.db.rollback()
            self._mark_done(row, answer, None)
            self.db.commit()

    def fail(self, row: ChatRequest) -> None:
        """The chatbot crashed: undo anything half-saved and allow the id to be sent again."""
        self.db.rollback()
        row.status = ChatRequestStatus.FAILED
        self.db.commit()

    # ---------- helpers ----------

    @staticmethod
    def _mark_done(row: ChatRequest, answer: ChatMessage, question: ChatMessage | None) -> None:
        row.status = ChatRequestStatus.DONE
        row.message_id = answer.id
        row.question_message_id = question.id if question is not None else None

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
