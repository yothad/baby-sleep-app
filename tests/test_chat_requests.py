"""Chat request ids: one question is asked once, however many times the phone sends it (#71).

The phone gives every question a random id (``crypto.randomUUID()``) and sends the same id
again on an automatic retry or "Try again". The chat router records each id in
``chat_requests`` before calling the chatbot, so a second request with that id:

* gets the saved turn back when the first one finished (no second LLM call, no second
  count against the daily limit);
* gets 409 "still answering" while the first one is still running;
* is refused (422) when it carries a different question or baby, and never sees the other
  question's answer;
* is answered normally when the first one failed.

Requests without an id (older app versions) work as before.
"""

import re
import uuid
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.config import get_settings
from baby_sleep.llm.provider import FakeProvider, LLMResult, Message
from baby_sleep.models import (
    Baby,
    BabyMember,
    ChatMessage,
    ChatRequest,
    ChatRequestStatus,
    Role,
    User,
    utcnow,
)
from baby_sleep.routers.chat import _turn
from baby_sleep.services.chat_requests import (
    STALE_AFTER,
    ChatRequestError,
    ChatRequestService,
    QuestionWatch,
    question_hash,
)

REPLY = "Keep the routine calm.\n<summary>Calm routine.</summary>"


def _url(baby_id: str) -> str:
    return f"/api/babies/{baby_id}/chat"


def _ask(client: TestClient, world: Any, text: str, rid: object = None, **kw: Any) -> Any:
    """POST a question as mom (or ``headers=``), with ``rid`` as its request id if given."""
    body: dict[str, object] = {"message": text}
    if rid is not None:
        body["request_id"] = str(rid)
    return client.post(
        _url(kw.pop("baby_id", world.baby_id)), headers=kw.pop("headers", world.mom), json=body
    )


def _count(factory: sessionmaker[Session], model: type, **where: object) -> int:
    with factory() as db:
        q = select(func.count()).select_from(model)
        for col, value in where.items():
            q = q.where(getattr(model, col) == value)
        return db.scalar(q) or 0


def _user_id(factory: sessionmaker[Session], email: str) -> uuid.UUID:
    with factory() as db:
        return db.scalars(select(User.id).where(User.email == email)).one()


# ---------------- the same id twice ----------------


def test_same_request_id_twice_saves_once(client, world, chat, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    rid = uuid.uuid4()
    first = _ask(client, world, "Any tips for bedtime?", rid)
    again = _ask(client, world, "Any tips for bedtime?", rid)
    assert first.status_code == 200 and again.status_code == 200, again.text
    assert again.json() == first.json()  # the same saved turn, ids included
    assert len(fake.calls) == 1  # one LLM call
    assert _count(db_session_factory, ChatMessage) == 2  # one question + one answer
    with db_session_factory() as db:
        row = db.scalars(select(ChatRequest)).one()
        assert row.status == ChatRequestStatus.DONE
        assert str(row.message_id) == first.json()["answer"]["id"]
        assert row.question_hash == question_hash("Any tips for bedtime?")
        assert "bedtime" not in row.question_hash  # a hash, never the text


def test_replayed_request_id_counts_once_against_the_daily_limit(
    client, world, chat, monkeypatch, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    chat(REPLY)
    monkeypatch.setattr(get_settings(), "chat_messages_per_day", 1)
    rid = uuid.uuid4()
    assert _ask(client, world, "a", rid).status_code == 200
    # The same question again is not a new question: no 429, the saved answer comes back.
    assert _ask(client, world, "a", rid).status_code == 200
    # A new question is over the limit, and leaves no request row behind.
    assert _ask(client, world, "b", uuid.uuid4()).status_code == 429
    assert _count(db_session_factory, ChatRequest) == 1


def test_whitespace_around_the_question_is_the_same_question(client, world, chat) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    rid = uuid.uuid4()
    assert _ask(client, world, "hello", rid).status_code == 200
    assert _ask(client, world, "  hello \n", rid).status_code == 200
    assert len(fake.calls) == 1


# ---------------- the replay returns exactly its own question (#93) ----------------


def _turn_ids(r: Any) -> tuple[str, str]:
    return r.json()["question"]["id"], r.json()["answer"]["id"]


def test_the_question_id_is_stored_with_the_answer(client, world, chat, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    chat(REPLY)
    first = _ask(client, world, "Any tips for bedtime?", uuid.uuid4())
    assert first.status_code == 200, first.text
    q_id, a_id = _turn_ids(first)
    with db_session_factory() as db:
        row = db.scalars(select(ChatRequest)).one()
        assert (str(row.question_message_id), str(row.message_id)) == (q_id, a_id)
        assert db.get(ChatMessage, row.question_message_id).role == "user"  # type: ignore[union-attr]


def test_replay_returns_the_exact_pair_after_the_co_parent_asked(client, world, chat) -> None:  # type: ignore[no-untyped-def]
    """Dad asks his own question between mom's first try and her retry: mom still gets her
    own question and answer back, not dad's."""
    fake = chat(REPLY)
    rid = uuid.uuid4()
    first = _ask(client, world, "Any tips for bedtime?", rid)
    dad = _ask(client, world, "When does she wake?", uuid.uuid4(), headers=world.dad)
    assert dad.status_code == 200, dad.text
    again = _ask(client, world, "Any tips for bedtime?", rid)
    assert again.status_code == 200, again.text
    assert _turn_ids(again) == _turn_ids(first)
    assert again.json()["question"]["content"] == "Any tips for bedtime?"
    assert len(fake.calls) == 2  # mom's question and dad's, nothing asked twice


def test_replay_returns_the_exact_pair_when_another_question_is_saved_in_between(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """Another question of mom's saved between her question and its answer (another phone,
    or two workers' clocks a little apart) used to be paired with the answer by time. With
    the question's id stored, the replay is exact."""
    chat(REPLY)
    rid = uuid.uuid4()
    first = _ask(client, world, "Any tips for bedtime?", rid)
    q_id, a_id = _turn_ids(first)
    with db_session_factory() as db:
        q, a = db.get(ChatMessage, uuid.UUID(q_id)), db.get(ChatMessage, uuid.UUID(a_id))
        assert q is not None and a is not None
        between = q.created_at + (a.created_at - q.created_at) / 2
        db.add(
            ChatMessage(
                baby_id=q.baby_id,
                user_id=q.user_id,
                role="user",
                content="A question from her other phone",
                created_at=between,
            )
        )
        db.commit()
    again = _ask(client, world, "Any tips for bedtime?", rid)
    assert again.status_code == 200, again.text
    assert _turn_ids(again) == (q_id, a_id)
    assert again.json()["question"]["content"] == "Any tips for bedtime?"


def test_the_question_saved_by_this_request_is_used_not_the_latest_by_time(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """Another question of mom's saved between this question's time and its answer's time
    (her other phone, or two workers' clocks a little apart) must not be taken for this
    request's question. Finding the question by time would pick that one; the request
    takes the question it saved itself (QuestionWatch, #93)."""
    # The chatbot saves the question at t, the answer at t + 1 ms.
    t = utcnow() + timedelta(seconds=5)
    chat(REPLY, now=t)
    mom_id = _user_id(db_session_factory, "mom@x.com")
    with db_session_factory() as db:
        other = ChatMessage(
            baby_id=uuid.UUID(world.baby_id),
            user_id=mom_id,
            role="user",
            content="A question from her other phone",
            created_at=t + timedelta(microseconds=500),
        )
        db.add(other)
        db.commit()
        other_id = str(other.id)
    r = _ask(client, world, "Any tips for bedtime?", uuid.uuid4())
    assert r.status_code == 200, r.text
    assert r.json()["question"]["content"] == "Any tips for bedtime?"
    q_id = r.json()["question"]["id"]
    assert q_id != other_id
    with db_session_factory() as db:
        row = db.scalars(select(ChatRequest)).one()
        assert str(row.question_message_id) == q_id


def test_a_row_from_before_93_falls_back_to_finding_the_question_by_time(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """Rows saved before the column existed have no question id (nothing was backfilled):
    their replay finds the question from the answer by time, as before #93."""
    fake = chat(REPLY)
    rid = uuid.uuid4()
    first = _ask(client, world, "Any tips for bedtime?", rid)
    with db_session_factory() as db:
        row = db.scalars(select(ChatRequest)).one()
        row.question_message_id = None  # what an old row looks like
        db.commit()
    again = _ask(client, world, "Any tips for bedtime?", rid)
    assert again.status_code == 200, again.text
    assert again.json() == first.json()
    assert len(fake.calls) == 1


def test_a_retried_failed_request_stores_the_new_question_id(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """A failed request asked again stores the question saved by the attempt that worked."""
    chat(provider=BrokenOnce())
    rid = uuid.uuid4()
    with pytest.raises(RuntimeError):
        _ask(client, world, "Any tips?", rid)
    with db_session_factory() as db:
        assert db.scalars(select(ChatRequest.question_message_id)).one() is None
    r = _ask(client, world, "Any tips?", rid)
    assert r.status_code == 200, r.text
    with db_session_factory() as db:
        assert str(db.scalars(select(ChatRequest.question_message_id)).one()) == _turn_ids(r)[0]


# ---------------- QuestionWatch on its own (#93) ----------------


class Ids:
    """Mom's and dad's user ids and the two babies' ids, for building messages."""

    def __init__(self, factory: sessionmaker[Session], world: Any) -> None:
        self.mom = _user_id(factory, "mom@x.com")
        self.dad = _user_id(factory, "dad@x.com")
        self.baby = uuid.UUID(world.baby_id)
        self.other_baby = uuid.UUID(world.other_baby_id)


def _msg(
    user_id: uuid.UUID, baby_id: uuid.UUID, at: datetime, role: str = "user", text: str = "Q?"
) -> ChatMessage:
    return ChatMessage(baby_id=baby_id, user_id=user_id, role=role, content=text, created_at=at)


def test_watch_returns_the_one_question_saved_inside_it(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    ids, t = Ids(db_session_factory, world), utcnow()
    with db_session_factory() as db:
        later = _msg(ids.mom, ids.baby, t + timedelta(microseconds=500), text="Later, by time")
        db.add(later)
        db.commit()
        with QuestionWatch(db, ids.mom, ids.baby) as watch:
            q = _msg(ids.mom, ids.baby, t, text="Mine")
            db.add(q)
            db.flush()
            a = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=1), role="assistant")
            db.add(a)
            db.commit()
        assert watch.question_for(a) is q  # by time it would be ``later``


def test_a_watch_cannot_be_nested_on_the_same_session(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """An inner watch would replace the outer one and remove it on exit, so the outer one
    would silently miss the question (review of PR #101). It is refused instead."""
    ids = Ids(db_session_factory, world)
    with db_session_factory() as db, QuestionWatch(db, ids.mom, ids.baby) as outer:
        with pytest.raises(RuntimeError, match="already"), QuestionWatch(db, ids.mom, ids.baby):
            pass
        q = _msg(ids.mom, ids.baby, utcnow())
        db.add(q)
        db.flush()
        assert outer.saved == [q]  # the outer watch still works


def test_watch_ignores_other_parents_and_other_babies(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """Only this parent's question for this baby counts: other rows flushed through the same
    session don't turn "exactly one" into "several"."""
    ids, t = Ids(db_session_factory, world), utcnow()
    with db_session_factory() as db, QuestionWatch(db, ids.mom, ids.baby) as watch:
        q = _msg(ids.mom, ids.baby, t)
        db.add_all([q, _msg(ids.dad, ids.baby, t), _msg(ids.mom, ids.other_baby, t)])
        a = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=1), role="assistant")
        db.add(a)
        db.commit()
        assert watch.saved == [q]
        assert watch.question_for(a) is q


def test_watch_with_no_question_falls_back_to_finding_it_by_time(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    ids, t = Ids(db_session_factory, world), utcnow()
    with db_session_factory() as db:
        q = _msg(ids.mom, ids.baby, t)
        db.add(q)
        db.commit()
        with QuestionWatch(db, ids.mom, ids.baby) as watch:
            a = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=1), role="assistant")
            db.add(a)
            db.commit()
        assert watch.saved == []
        assert watch.question_for(a) is q


def test_watch_with_two_questions_falls_back_to_finding_it_by_time(
    world, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """If the chatbot ever saved two questions, the watch doesn't guess between them."""
    ids, t = Ids(db_session_factory, world), utcnow()
    with db_session_factory() as db, QuestionWatch(db, ids.mom, ids.baby) as watch:
        first, second = (
            _msg(ids.mom, ids.baby, t),
            _msg(ids.mom, ids.baby, t + timedelta(microseconds=10)),
        )
        db.add(first)
        db.flush()
        db.add(second)
        a = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=1), role="assistant")
        db.add(a)
        db.commit()
        assert watch.saved == [first, second]
        assert watch.question_for(a) is second  # the latest up to the answer, by time


def test_watch_skips_a_question_that_was_rolled_back(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """A question flushed and then rolled back was never saved: it's not returned (storing
    its id would fail on the foreign key). The one saved afterwards is."""
    ids, t = Ids(db_session_factory, world), utcnow()
    with db_session_factory() as db:  # what finding it by time would pick instead
        db.add(_msg(ids.mom, ids.baby, t + timedelta(microseconds=500), text="Later, by time"))
        db.commit()
    with db_session_factory() as db, QuestionWatch(db, ids.mom, ids.baby) as watch:
        gone = _msg(ids.mom, ids.baby, t, text="Rolled back")
        db.add(gone)
        db.flush()
        db.rollback()
        q = _msg(ids.mom, ids.baby, t, text="Saved")
        a = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=1), role="assistant")
        db.add_all([q, a])
        db.commit()
        assert watch.saved == [gone, q]
        assert watch.question_for(a) is q


def test_watch_stops_at_the_end_of_the_with_even_after_an_error(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    ids, t = Ids(db_session_factory, world), utcnow()
    with db_session_factory() as db:
        with pytest.raises(RuntimeError), QuestionWatch(db, ids.mom, ids.baby) as watch:
            raise RuntimeError("the chatbot crashed")
        assert db.info == {}
        db.add(_msg(ids.mom, ids.baby, t))
        db.commit()
        assert watch.saved == []


def test_finish_with_a_question_that_is_not_saved_still_marks_the_request_done(
    world, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """If the question's id ever pointed nowhere, the foreign key refuses it: the request is
    still marked done (with the answer alone, so a replay finds the question by time)
    instead of staying "in progress" for 3 minutes."""
    ids, t, rid = Ids(db_session_factory, world), utcnow(), uuid.uuid4()
    with db_session_factory() as db:
        service = ChatRequestService(db)
        attempt = service.claim(ids.mom, ids.baby, rid, "Any tips?")
        q = _msg(ids.mom, ids.baby, t, text="Any tips?")
        a = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=1), role="assistant")
        db.add_all([q, a])
        db.commit()
        never_saved = _msg(ids.mom, ids.baby, t)
        never_saved.id = uuid.uuid4()
        q_id, a_id = q.id, a.id
        assert service.finish(attempt, never_saved, a) is True
    with db_session_factory() as db:
        row = db.scalars(select(ChatRequest)).one()
        assert (row.status, row.message_id, row.question_message_id) == (
            ChatRequestStatus.DONE,
            a_id,
            None,
        )
        saved = ChatRequestService(db).saved_turn(ids.mom, ids.baby, rid, "Any tips?")
        assert saved is not None and (saved.question.id, saved.answer.id) == (q_id, a_id)


def test_a_turn_without_its_question_is_a_server_error() -> None:
    """The router never answers with half a turn (answer() always saves the question)."""
    reply = ChatMessage(id=uuid.uuid4(), role="assistant", content="Hi", created_at=utcnow())
    with pytest.raises(HTTPException) as e:
        _turn(None, reply)
    assert e.value.status_code == 500


# ---------------- while the first request is still answering ----------------


class AsksAgainWhileAnswering:
    """An LLM that, while it is answering, makes the phone send the same request again
    (what "Try again" does after a 504 while the server is still working)."""

    def __init__(self, resend: Callable[[], Any]) -> None:
        self.resend = resend
        self.responses: list[Any] = []
        self.calls = 0

    def complete(
        self,
        messages: Sequence[Message],
        model: str,
        max_tokens: int = 400,
        temperature: float = 0.2,
    ) -> LLMResult:
        self.calls += 1
        if self.calls == 1:
            self.responses.append(self.resend())
        return FakeProvider(REPLY).complete(messages, model, max_tokens, temperature)


def test_same_request_id_while_still_answering_gets_409(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    rid = uuid.uuid4()
    llm = AsksAgainWhileAnswering(lambda: _ask(client, world, "Any tips?", rid))
    chat(provider=llm)
    first = _ask(client, world, "Any tips?", rid)
    assert first.status_code == 200, first.text
    [during] = llm.responses
    assert during.status_code == 409, during.text
    assert "still answering" in during.json()["detail"].lower()
    assert llm.calls == 1  # the 409 never reached the LLM
    assert _count(db_session_factory, ChatMessage) == 2
    # Checking again once it has finished returns the saved turn.
    after = _ask(client, world, "Any tips?", rid)
    assert after.status_code == 200 and after.json() == first.json()
    assert llm.calls == 1


def _stuck_row(factory: sessionmaker[Session], world: Any, rid: uuid.UUID, age: timedelta) -> None:
    """Mom's request ``rid`` for "q", left "in progress" ``age`` ago (its server died)."""
    with factory() as db:
        db.add(
            ChatRequest(
                user_id=_user_id(factory, "mom@x.com"),
                baby_id=uuid.UUID(world.baby_id),
                request_id=rid,
                question_hash=question_hash("q"),
                status=ChatRequestStatus.IN_PROGRESS,
                created_at=utcnow() - age,
            )
        )
        db.commit()


def test_a_stuck_request_may_be_asked_again_after_3_minutes() -> None:
    """Yotam (6 Dec): 3 minutes, as an answer takes at most ~2 (not the 10 first built)."""
    assert timedelta(minutes=3) == STALE_AFTER


@pytest.mark.parametrize(
    ("age", "status"),
    [
        (timedelta(seconds=30), 409),
        (timedelta(minutes=2), 409),  # the phone gives up waiting here; Try again still waits
        (timedelta(minutes=2, seconds=59), 409),
        (timedelta(minutes=3, seconds=1), 200),
        (timedelta(minutes=10), 200),
    ],
)
def test_a_request_stuck_in_progress_can_be_retried_after_3_minutes(
    client, world, chat, db_session_factory, age: timedelta, status: int
) -> None:  # type: ignore[no-untyped-def]
    """A request whose server died mid-answer (a restart) stays "in progress". Once it is
    clearly dead (STALE_AFTER, 3 minutes), the same id may be asked again instead of 409."""
    fake = chat(REPLY)
    rid = uuid.uuid4()
    _stuck_row(db_session_factory, world, rid, age)
    r = _ask(client, world, "q", rid)
    assert r.status_code == status, r.text
    assert len(fake.calls) == (1 if status == 200 else 0)
    if status == 200:  # asked once, and now done: the same id replays it
        assert _ask(client, world, "q", rid).json() == r.json()
        assert len(fake.calls) == 1
    else:
        assert "still answering" in r.json()["detail"].lower()


@pytest.mark.parametrize(
    ("age", "may_start"),
    [
        (STALE_AFTER - timedelta(seconds=1), False),  # 2:59
        (STALE_AFTER - timedelta(microseconds=1), False),
        (STALE_AFTER, True),  # exactly 3:00
        (STALE_AFTER + timedelta(seconds=1), True),  # 3:01
    ],
)
def test_the_3_minute_edge_exactly(age: timedelta, may_start: bool) -> None:
    """At exactly 3:00 the stuck request may be asked again; a moment before, 409."""
    baby = uuid.uuid4()
    now = utcnow()
    row = ChatRequest(
        user_id=uuid.uuid4(),
        baby_id=baby,
        request_id=uuid.uuid4(),
        question_hash=question_hash("q"),
        status=ChatRequestStatus.IN_PROGRESS,
        created_at=now - age,
    )
    if may_start:
        assert ChatRequestService._may_start(row, baby, "q", now) is True
    else:
        with pytest.raises(ChatRequestError) as err:
            ChatRequestService._may_start(row, baby, "q", now)
        assert err.value.status == 409


def test_the_phone_stops_waiting_before_the_server_allows_a_retry() -> None:
    """app.js polls a 409 for 2 minutes; the server lets a stuck id ask again at 3.

    This is only about what the parent sees: the wait ends and "Try again" appears. It is
    not what prevents a double answer, as the phone counts its 2 minutes from its first
    409, not from when the server started answering. A double answer is prevented by an
    answer never taking 3 minutes and, should one ever run longer, by its late finish()
    or fail() not overwriting the retry's row (#94, tests below)."""
    js = (Path(__file__).resolve().parents[1] / "src/baby_sleep/static/app.js").read_text("utf-8")
    poll = re.search(r"const CHAT_ANSWERING_POLL_MS = (\d+);", js)
    wait = re.search(r"const CHAT_ANSWERING_MAX_WAIT_MS = (\d+);", js)
    assert poll and wait
    assert int(poll.group(1)) == 3000
    assert int(wait.group(1)) == 120000
    assert timedelta(milliseconds=int(wait.group(1))) < STALE_AFTER


# ---------------- a late attempt after a retry took over (#94) ----------------


class LateAttempt:
    """Two overlapping attempts of mom's request "q" (#94), each with its own database
    session, like two server workers.

    The first attempt claimed the id ``STALE_AFTER`` + 1 minute ago and is still answering
    (an answer that took too long). A retry with the same id has reclaimed the row (the
    second attempt). Each attempt saved its own question and answer, as ``answer()`` does."""

    def __init__(self, factory: sessionmaker[Session], world: Any, monkeypatch: Any) -> None:
        self.ids, self.rid, now = Ids(factory, world), uuid.uuid4(), utcnow()
        self.old_db, self.new_db = factory(), factory()
        self.old, self.new = ChatRequestService(self.old_db), ChatRequestService(self.new_db)
        started = now - STALE_AFTER - timedelta(minutes=1)
        monkeypatch.setattr("baby_sleep.services.chat_requests.utcnow", lambda: started)
        self.old_attempt = self.old.claim(self.ids.mom, self.ids.baby, self.rid, "q")
        monkeypatch.setattr("baby_sleep.services.chat_requests.utcnow", lambda: now)
        self.new_attempt = self.new.claim(self.ids.mom, self.ids.baby, self.rid, "q")
        self.old_q, self.old_a = self._turn(self.old_db, started, "old")
        self.new_q, self.new_a = self._turn(self.new_db, now, "new")

    def _turn(self, db: Session, at: datetime, label: str) -> tuple[uuid.UUID, uuid.UUID]:
        q = _msg(self.ids.mom, self.ids.baby, at, text="q")
        a = _msg(self.ids.mom, self.ids.baby, at + timedelta(milliseconds=1), "assistant", label)
        db.add_all([q, a])
        db.commit()
        return q.id, a.id

    def finish_old(self) -> bool:
        return self.old.finish(
            self.old_attempt,
            self.old_db.get(ChatMessage, self.old_q),
            self.old_db.get_one(ChatMessage, self.old_a),
        )

    def finish_new(self) -> bool:
        return self.new.finish(
            self.new_attempt,
            self.new_db.get(ChatMessage, self.new_q),
            self.new_db.get_one(ChatMessage, self.new_a),
        )

    def row(self, factory: sessionmaker[Session]) -> tuple[str, uuid.UUID | None, uuid.UUID | None]:
        with factory() as db:
            row = db.scalars(select(ChatRequest)).one()
            return row.status, row.message_id, row.question_message_id

    def close(self) -> None:
        self.old_db.close()
        self.new_db.close()


@pytest.fixture
def late(world, db_session_factory, monkeypatch) -> Any:  # type: ignore[no-untyped-def]
    attempts = LateAttempt(db_session_factory, world, monkeypatch)
    yield attempts
    attempts.close()


def test_a_late_finish_does_not_overwrite_the_newer_attempt(late, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """The first attempt finishes after the retry took over: the row stays the retry's
    ("in progress"), and the retry then records its own question and answer."""
    assert late.finish_old() is False
    assert late.row(db_session_factory) == (ChatRequestStatus.IN_PROGRESS, None, None)
    assert late.finish_new() is True
    assert late.row(db_session_factory) == (ChatRequestStatus.DONE, late.new_a, late.new_q)


def test_a_late_finish_after_the_newer_attempt_finished_changes_nothing(
    late, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """The replay keeps returning the retry's turn, not the late one's."""
    assert late.finish_new() is True
    assert late.finish_old() is False
    assert late.row(db_session_factory) == (ChatRequestStatus.DONE, late.new_a, late.new_q)
    with db_session_factory() as db:
        saved = ChatRequestService(db).saved_turn(late.ids.mom, late.ids.baby, late.rid, "q")
        assert saved is not None
        assert (saved.question.id, saved.answer.id) == (late.new_q, late.new_a)


def test_a_late_fail_does_not_mark_the_newer_attempt_failed(late, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """The first attempt crashes after the retry took over: the retry is still answering,
    so the id must not become "failed" (that would let a third attempt start at once)."""
    assert late.old.fail(late.old_attempt) is False
    assert late.row(db_session_factory) == (ChatRequestStatus.IN_PROGRESS, None, None)
    with db_session_factory() as db, pytest.raises(ChatRequestError) as err:
        ChatRequestService(db).claim(late.ids.mom, late.ids.baby, late.rid, "q")
    assert err.value.status == 409
    assert late.finish_new() is True
    assert late.row(db_session_factory) == (ChatRequestStatus.DONE, late.new_a, late.new_q)


def test_a_late_attempt_logs_one_warning_with_only_the_row_id(late, caplog) -> None:  # type: ignore[no-untyped-def]
    """The late attempt leaves a trace for whoever reads the logs, but never chat content
    (rule 4; review of PR #111): one warning, naming only the chat request row."""
    with caplog.at_level("WARNING", logger="baby_sleep.services.chat_requests"):
        assert late.finish_old() is False
    warnings = [r for r in caplog.records if r.name == "baby_sleep.services.chat_requests"]
    assert len(warnings) == 1
    # The whole text is pinned, so no question, answer, user, baby or request id is in it.
    assert warnings[0].getMessage() == (
        f"Chat request {late.old_attempt.row_id}: no longer this attempt's or not in"
        " progress; left unchanged"
    )


def test_a_late_fail_after_the_newer_attempt_finished_changes_nothing(
    late, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    assert late.finish_new() is True
    assert late.old.fail(late.old_attempt) is False
    assert late.row(db_session_factory) == (ChatRequestStatus.DONE, late.new_a, late.new_q)


def test_the_same_attempt_cannot_change_its_row_twice(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """The "still in progress" half of the guard (#94): once an attempt has finished, a
    second finish() or a fail() from that same attempt returns False and changes nothing."""
    ids, t, rid = Ids(db_session_factory, world), utcnow(), uuid.uuid4()
    with db_session_factory() as db:
        service = ChatRequestService(db)
        attempt = service.claim(ids.mom, ids.baby, rid, "q")
        q = _msg(ids.mom, ids.baby, t, text="q")
        a = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=1), role="assistant")
        other = _msg(ids.mom, ids.baby, t + timedelta(milliseconds=2), role="assistant")
        db.add_all([q, a, other])
        db.commit()
        q_id, a_id = q.id, a.id
        assert service.finish(attempt, q, a) is True
        assert service.finish(attempt, None, other) is False
        assert service.fail(attempt) is False
    with db_session_factory() as db:
        row = db.scalars(select(ChatRequest)).one()
        assert (row.status, row.message_id, row.question_message_id) == (
            ChatRequestStatus.DONE,
            a_id,
            q_id,
        )


# ---------------- the same id for a different question ----------------


def test_same_request_id_with_different_text_is_refused(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    rid = uuid.uuid4()
    assert _ask(client, world, "Any tips for bedtime?", rid).status_code == 200
    r = _ask(client, world, "When does she wake?", rid)
    assert r.status_code == 422, r.text
    assert "routine" not in r.text  # never the other question's answer
    assert len(fake.calls) == 1
    assert _count(db_session_factory, ChatMessage) == 2


def test_same_request_id_for_another_baby_is_refused(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    mom = _user_id(db_session_factory, "mom@x.com")
    with db_session_factory() as db:  # mom has a second baby
        second = Baby(name="Second")
        db.add(second)
        db.flush()
        db.add(BabyMember(baby_id=second.id, user_id=mom, role=Role.PARENT))
        db.commit()
        second_id = str(second.id)
    rid = uuid.uuid4()
    assert _ask(client, world, "Any tips?", rid).status_code == 200
    r = _ask(client, world, "Any tips?", rid, baby_id=second_id)
    assert r.status_code == 422, r.text
    assert "routine" not in r.text
    assert len(fake.calls) == 1
    assert _count(db_session_factory, ChatMessage, baby_id=uuid.UUID(second_id)) == 0


def test_a_failed_request_id_cannot_be_reused_for_another_question(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    llm = BrokenOnce()
    chat(provider=llm)
    rid = uuid.uuid4()
    with pytest.raises(RuntimeError):
        _ask(client, world, "first", rid)
    assert _ask(client, world, "second", rid).status_code == 422


def test_another_users_same_request_id_does_not_collide(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    rid = uuid.uuid4()
    mom = _ask(client, world, "Any tips?", rid)
    dad = _ask(client, world, "Any tips?", rid, headers=world.dad)
    assert mom.status_code == 200 and dad.status_code == 200, dad.text
    assert mom.json()["question"]["id"] != dad.json()["question"]["id"]
    assert len(fake.calls) == 2
    assert _count(db_session_factory, ChatRequest, request_id=rid) == 2
    # Each parent still sees only their own conversation.
    dad_hist = client.get(_url(world.baby_id), headers=world.dad).json()
    assert [m["id"] for m in dad_hist] == [dad.json()["question"]["id"], dad.json()["answer"]["id"]]


def test_ids_are_per_user_even_for_a_different_question(client, world, chat) -> None:  # type: ignore[no-untyped-def]
    """Mom's id says nothing about dad's: the same id with other text is fine for him (only
    the same user reusing an id for another question is refused), and he gets his own answer."""
    chat(REPLY)
    rid = uuid.uuid4()
    assert _ask(client, world, "Any tips for bedtime?", rid).status_code == 200
    dad = _ask(client, world, "When does she wake?", rid, headers=world.dad)
    assert dad.status_code == 200, dad.text
    assert dad.json()["question"]["content"] == "When does she wake?"
    # ... but dad reusing his own id for yet another question is refused.
    again = _ask(client, world, "Naps?", rid, headers=world.dad)
    assert again.status_code == 422, again.text


# ---------------- failures ----------------


class BrokenOnce:
    """An LLM that crashes (not an LLMError, so the chatbot can't fall back), then works."""

    def __init__(self) -> None:
        self.calls = 0

    def complete(
        self,
        messages: Sequence[Message],
        model: str,
        max_tokens: int = 400,
        temperature: float = 0.2,
    ) -> LLMResult:
        self.calls += 1
        if self.calls == 1:
            raise RuntimeError("the chatbot crashed")
        return FakeProvider(REPLY).complete(messages, model, max_tokens, temperature)


def test_a_failed_request_can_be_retried(client, world, chat, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    llm = BrokenOnce()
    chat(provider=llm)
    rid = uuid.uuid4()
    with pytest.raises(RuntimeError):  # the test client re-raises the 500's cause
        _ask(client, world, "Any tips?", rid)
    assert _count(db_session_factory, ChatMessage) == 0  # nothing half-saved
    with db_session_factory() as db:
        assert db.scalars(select(ChatRequest.status)).one() == ChatRequestStatus.FAILED
    r = _ask(client, world, "Any tips?", rid)
    assert r.status_code == 200, r.text
    assert llm.calls == 2
    assert _count(db_session_factory, ChatMessage) == 2
    with db_session_factory() as db:
        assert db.scalars(select(ChatRequest.status)).one() == ChatRequestStatus.DONE


# ---------------- old apps and bad ids ----------------


def test_requests_without_an_id_work_as_before(client, world, chat, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    assert _ask(client, world, "Any tips?").status_code == 200
    assert _ask(client, world, "Any tips?").status_code == 200
    assert len(fake.calls) == 2  # no id: nothing to recognise, asked twice like before
    assert _count(db_session_factory, ChatMessage) == 4
    assert _count(db_session_factory, ChatRequest) == 0


@pytest.mark.parametrize(
    "bad",
    [
        "abc",
        "1",
        "",
        "00000000-0000-0000-0000-000000000001",  # a counter, not random
        "00000000-0000-0000-0000-000000000000",  # the nil UUID
        "6ba7b810-9dad-11d1-80b4-00c04fd430c8",  # a version 1 (time-based) UUID
        "a3bb189e-8bf9-3888-9912-ace4e6543002",  # version 3 (made from a name)
        "886313e1-3b8a-5372-9b90-0c9aee199e5d",  # version 5 (made from a name)
        "017f22e2-79b0-7cc3-98c4-dc0c0c07398f",  # version 7 (made from the time)
        "1b4e28ba-2fa1-41d2-883f-0016d3cca42",  # one digit short
        "1b4e28ba-2fa1-41d2-883f-0016d3cca427a",  # one digit too many
        "1b4e28ba-2fa1-41d2-883f-0016d3cca42z",  # not hex
        "Any tips for bedtime?",  # the question text itself
        "2026-12-06T10:00:00Z",  # a time
    ],
)
def test_request_id_must_be_a_random_uuid(client, world, chat, bad: str) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    r = client.post(
        _url(world.baby_id), headers=world.mom, json={"message": "hi", "request_id": bad}
    )
    assert r.status_code == 422, r.text
    assert fake.calls == []


@pytest.mark.parametrize("bad", [12345, 1.5, True, ["1b4e28ba-2fa1-41d2-883f-0016d3cca427"], {}])
def test_request_id_must_be_a_string(client, world, chat, db_session_factory, bad: object) -> None:  # type: ignore[no-untyped-def]
    """A number, a boolean, a list or an object is refused too, and nothing is recorded."""
    fake = chat(REPLY)
    r = client.post(
        _url(world.baby_id), headers=world.mom, json={"message": "hi", "request_id": bad}
    )
    assert r.status_code == 422, r.text
    assert fake.calls == []
    assert _count(db_session_factory, ChatRequest) == 0
    assert _count(db_session_factory, ChatMessage) == 0


def test_an_old_request_id_is_ignored_after_a_day(client, world, chat, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """Rows older than a day are ignored (plan point 5): the id starts afresh."""
    fake = chat(REPLY)
    mom = _user_id(db_session_factory, "mom@x.com")
    rid = uuid.uuid4()
    with db_session_factory() as db:
        db.add(
            ChatRequest(
                user_id=mom,
                baby_id=uuid.UUID(world.baby_id),
                request_id=rid,
                question_hash=question_hash("an old question"),
                status=ChatRequestStatus.DONE,
                created_at=utcnow() - timedelta(days=1, minutes=1),
            )
        )
        db.commit()
    r = _ask(client, world, "a new question", rid)
    assert r.status_code == 200, r.text
    assert r.json()["question"]["content"] == "a new question"
    assert len(fake.calls) == 1
    with db_session_factory() as db:
        row = db.scalars(select(ChatRequest)).one()
        assert row.question_hash == question_hash("a new question")
        assert row.status == ChatRequestStatus.DONE


# ---------------- races (two workers with the same id at the same moment) ----------------


def _failed_row(factory: sessionmaker[Session], world: Any, rid: uuid.UUID, text: str) -> None:
    with factory() as db:
        db.add(
            ChatRequest(
                user_id=_user_id(factory, "mom@x.com"),
                baby_id=uuid.UUID(world.baby_id),
                request_id=rid,
                question_hash=question_hash(text),
                status=ChatRequestStatus.FAILED,
                created_at=utcnow(),
            )
        )
        db.commit()


def test_claim_loses_the_insert_race_with_409(world, db_session_factory, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Both workers saw no row; the second insert hits the unique constraint -> 409."""
    rid = uuid.uuid4()
    _failed_row(db_session_factory, world, rid, "q")  # the other worker's row
    mom, baby = _user_id(db_session_factory, "mom@x.com"), uuid.UUID(world.baby_id)
    monkeypatch.setattr(ChatRequestService, "_row", lambda self, user_id, request_id: None)
    with db_session_factory() as db:
        with pytest.raises(ChatRequestError) as err:
            ChatRequestService(db).claim(mom, baby, rid, "q")
        assert err.value.status == 409
    assert _count(db_session_factory, ChatRequest, request_id=rid) == 1


def test_claim_loses_the_restart_race_with_409(world, db_session_factory) -> None:  # type: ignore[no-untyped-def]
    """Two retries of a failed request: the one whose conditional update matches 0 rows
    (the other already restarted it) gets 409 and does not ask again."""
    rid = uuid.uuid4()
    _failed_row(db_session_factory, world, rid, "q")
    mom, baby = _user_id(db_session_factory, "mom@x.com"), uuid.UUID(world.baby_id)
    with db_session_factory() as mine, db_session_factory() as other:
        stale = mine.scalars(select(ChatRequest)).one()  # this worker reads "failed"
        ChatRequestService(other).claim(mom, baby, rid, "q")  # the other worker restarts it
        assert stale.status == ChatRequestStatus.FAILED  # still the old read
        with pytest.raises(ChatRequestError) as err:
            ChatRequestService(mine).claim(mom, baby, rid, "q")
        assert err.value.status == 409
    with db_session_factory() as db:
        assert db.scalars(select(ChatRequest.status)).one() == ChatRequestStatus.IN_PROGRESS


# ---------------- access ----------------


def test_others_cannot_use_moms_request_id_on_her_baby(client, world, chat) -> None:  # type: ignore[no-untyped-def]
    """Access is checked before the id: a stranger gets 404 and the consultant 403, never
    mom's saved turn. The stranger's own baby with the same id is their own request."""
    fake = chat(REPLY)
    rid = uuid.uuid4()
    assert _ask(client, world, "Any tips?", rid).status_code == 200
    for who, code in ((world.stranger, 404), (world.consultant, 403)):
        r = _ask(client, world, "Any tips?", rid, headers=who)
        assert r.status_code == code, r.text
        assert "routine" not in r.text
    own = _ask(client, world, "Any tips?", rid, headers=world.stranger, baby_id=world.other_baby_id)
    assert own.status_code == 200, own.text
    assert len(fake.calls) == 2
