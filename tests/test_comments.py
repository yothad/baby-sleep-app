"""Comments by parents and the consultant."""

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.models import Comment, SleepSession


def _sleep(client, world) -> str:
    body = {"start_at": "2026-10-01T10:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"}
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
    return r.json()["id"]


def test_consultant_and_parents_comment_on_a_sleep(client, world):
    sid = _sleep(client, world)
    url = f"/api/babies/{world.baby_id}/comments"
    r = client.post(
        url, json={"body": "  Great long nap!  ", "sleep_session_id": sid}, headers=world.consultant
    )
    assert r.status_code == 201
    c = r.json()
    assert (c["body"], c["author_role"], c["is_mine"]) == ("Great long nap!", "consultant", True)
    client.post(url, json={"body": "Thanks!", "sleep_session_id": sid}, headers=world.dad)

    thread = client.get(url, params={"sleep_session_id": sid}, headers=world.mom).json()
    assert [(t["author_name"], t["author_role"], t["is_mine"]) for t in thread] == [
        ("consultant", "consultant", False),
        ("dad", "parent", False),
    ]
    # The log shows how many comments each sleep has.
    log = client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.mom).json()
    assert log[0]["comment_count"] == 2


def test_general_notes_vs_sleep_comments(client, world):
    sid = _sleep(client, world)
    url = f"/api/babies/{world.baby_id}/comments"
    client.post(url, json={"body": "Plan: bedtime 19:00"}, headers=world.consultant)
    client.post(url, json={"body": "on a sleep", "sleep_session_id": sid}, headers=world.mom)
    general = client.get(url, params={"general": True}, headers=world.dad).json()
    assert [c["body"] for c in general] == ["Plan: bedtime 19:00"]
    assert len(client.get(url, headers=world.dad).json()) == 2


def test_comment_validation_and_isolation(client, world):
    url = f"/api/babies/{world.baby_id}/comments"
    assert client.post(url, json={"body": ""}, headers=world.mom).status_code == 422
    assert client.post(url, json={"body": "x" * 4001}, headers=world.mom).status_code == 422
    # A sleep from another baby can't be commented through this baby.
    other = client.post(
        f"/api/babies/{world.other_baby_id}/sleep",
        json={"start_at": "2026-10-01T10:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"},
        headers=world.stranger,
    ).json()["id"]
    r = client.post(url, json={"body": "sneaky", "sleep_session_id": other}, headers=world.mom)
    assert r.status_code == 404
    assert client.get(url, headers=world.stranger).status_code == 404


def test_only_author_deletes(client, world):
    url = f"/api/babies/{world.baby_id}/comments"
    cid = client.post(url, json={"body": "hi"}, headers=world.consultant).json()["id"]
    assert client.delete(f"{url}/{cid}", headers=world.mom).status_code == 403
    assert client.delete(f"{url}/{cid}", headers=world.consultant).status_code == 204
    assert client.get(url, headers=world.mom).json() == []


def test_deleting_sleep_deletes_its_comments(client, world, db_session_factory):
    sid = _sleep(client, world)
    url = f"/api/babies/{world.baby_id}/comments"
    client.post(url, json={"body": "x", "sleep_session_id": sid}, headers=world.mom)
    client.delete(f"/api/babies/{world.baby_id}/sleep/{sid}", headers=world.mom)
    assert client.get(url, headers=world.mom).json() == []


def test_author_whose_account_is_gone_shows_as_former_member(client, world, db_session_factory):
    """``comment_out`` (shared by this screen and the weekly summary, #23): a comment whose
    author's account was deleted (``author_id`` set to NULL) keeps its text, by "Former
    member", with no role."""
    url = f"/api/babies/{world.baby_id}/comments"
    cid = client.post(url, json={"body": "old note"}, headers=world.dad).json()["id"]
    with db_session_factory() as db:
        c = db.get(Comment, uuid.UUID(cid))
        assert c is not None
        c.author_id = None
        db.commit()
    [c] = client.get(url, headers=world.mom).json()
    assert (c["body"], c["author_name"], c["author_role"], c["is_mine"]) == (
        "old note",
        "Former member",
        None,
        False,
    )


def test_comment_on_a_sleep_deleted_mid_request_gets_404(
    client, world, db_session_factory, monkeypatch: pytest.MonkeyPatch
):
    """#121: the sleep is deleted (by the other parent, or an Undo) after ``add_comment``
    has checked it exists but before the comment is saved. The insert then fails on the
    foreign key; the writer gets 404 "Sleep entry not found", not a 500, and no comment
    row is left. Deterministic: the delete runs from a second session right after the
    router's ``db.get`` of the sleep."""
    sid = _sleep(client, world)
    real_get = Session.get

    def get_then_delete(self, entity, ident, **kw):  # type: ignore[no-untyped-def]
        found = real_get(self, entity, ident, **kw)
        if entity is SleepSession:
            with db_session_factory() as other:  # the other parent's request
                row = real_get(other, SleepSession, ident)
                assert row is not None
                other.delete(row)
                other.commit()
        return found

    monkeypatch.setattr(Session, "get", get_then_delete)
    r = client.post(
        f"/api/babies/{world.baby_id}/comments",
        json={"body": "lovely nap", "sleep_session_id": sid},
        headers=world.mom,
    )
    monkeypatch.undo()

    assert r.status_code == 404
    assert r.json()["detail"] == "Sleep entry not found"
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(Comment)) == 0
        assert db.get(SleepSession, uuid.UUID(sid)) is None


def test_general_note_database_error_is_not_turned_into_sleep_404(
    client, world, monkeypatch: pytest.MonkeyPatch
):
    """Review on #327: the 404 catch is only for a comment on a sleep. A general note has
    no sleep to have vanished, so a database error on it is a real error, not "Sleep
    entry not found"."""

    def failing_commit(self):  # type: ignore[no-untyped-def]
        raise IntegrityError("INSERT INTO comments", None, Exception("simulated"))

    monkeypatch.setattr(Session, "commit", failing_commit)
    with pytest.raises(IntegrityError):
        client.post(
            f"/api/babies/{world.baby_id}/comments",
            json={"body": "a general note"},
            headers=world.mom,
        )


def _write_notes(client, world, n: int, sid: str | None = None) -> None:
    """``n`` comments by the consultant, "n0" … "n{n-1}", in that order (general notes, or
    on the sleep ``sid``)."""
    url = f"/api/babies/{world.baby_id}/comments"
    for i in range(n):
        body = {"body": f"n{i}", **({"sleep_session_id": sid} if sid else {})}
        assert client.post(url, json=body, headers=world.consultant).status_code == 201


def test_a_long_thread_shows_its_newest_comments(client, world):
    """#232: a thread longer than ``limit`` (default 200) gives its newest comments, still
    oldest first, so the newest one is at the bottom of the sheet. It used to give the
    oldest 200 and hide n200 … n204."""
    sid = _sleep(client, world)
    _write_notes(client, world, 205)
    _write_notes(client, world, 205, sid)
    url = f"/api/babies/{world.baby_id}/comments"
    for params in ({"general": True}, {"sleep_session_id": sid}):
        bodies = [c["body"] for c in client.get(url, params=params, headers=world.mom).json()]
        assert bodies == [f"n{i}" for i in range(5, 205)], params
        newest = client.get(url, params={**params, "limit": 1}, headers=world.mom).json()
        assert [c["body"] for c in newest] == ["n204"], params
        three = client.get(url, params={**params, "limit": 3}, headers=world.mom).json()
        assert [c["body"] for c in three] == ["n202", "n203", "n204"], params


def test_a_short_thread_is_whole_and_oldest_first(client, world):
    """#232: a thread of ``limit`` comments or fewer comes whole, in the order it always did."""
    _write_notes(client, world, 200)
    url = f"/api/babies/{world.baby_id}/comments"
    bodies = [
        c["body"] for c in client.get(url, params={"general": True}, headers=world.dad).json()
    ]
    assert bodies == [f"n{i}" for i in range(200)]
