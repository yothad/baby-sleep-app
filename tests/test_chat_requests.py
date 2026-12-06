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

import uuid
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import Any

import pytest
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
from baby_sleep.services.chat_requests import (
    STALE_AFTER,
    ChatRequestError,
    ChatRequestService,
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


def test_a_request_stuck_in_progress_can_be_retried_after_a_while(
    client, world, chat, db_session_factory
) -> None:  # type: ignore[no-untyped-def]
    """A request whose server died mid-answer (a restart) stays "in progress". Once it is
    clearly dead (STALE_AFTER), the same id may be asked again instead of 409 forever."""
    fake = chat(REPLY)
    mom = _user_id(db_session_factory, "mom@x.com")
    fresh, stale = uuid.uuid4(), uuid.uuid4()
    with db_session_factory() as db:
        for rid, age in (
            (fresh, timedelta(seconds=30)),
            (stale, STALE_AFTER + timedelta(minutes=1)),
        ):
            db.add(
                ChatRequest(
                    user_id=mom,
                    baby_id=uuid.UUID(world.baby_id),
                    request_id=rid,
                    question_hash=question_hash("q"),
                    status=ChatRequestStatus.IN_PROGRESS,
                    created_at=utcnow() - age,
                )
            )
        db.commit()
    assert _ask(client, world, "q", fresh).status_code == 409
    assert _ask(client, world, "q", stale).status_code == 200
    assert len(fake.calls) == 1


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
        "6ba7b810-9dad-11d1-80b4-00c04fd430c8",  # a version 1 (time-based) UUID
    ],
)
def test_request_id_must_be_a_random_uuid(client, world, chat, bad: str) -> None:  # type: ignore[no-untyped-def]
    fake = chat(REPLY)
    r = client.post(
        _url(world.baby_id), headers=world.mom, json={"message": "hi", "request_id": bad}
    )
    assert r.status_code == 422, r.text
    assert fake.calls == []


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
