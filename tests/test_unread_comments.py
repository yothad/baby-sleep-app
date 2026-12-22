"""Unread comments for parents and the consultant (#20).

Each member has, per baby, a "seen up to" time (``baby_members.comments_seen_at``, set when
they join, so a new member isn't shown the family's whole history as new) and, per thread
(one sleep's comments, or the general notes), the time they last opened it
(``comment_reads``). A comment is unread for a member when someone else wrote it after both.

* GET  /comments/unread: how many, in which threads, by whom (newest thread first);
* POST /comments/seen: opening a thread marks it read (``{}`` = the general notes);
* POST /comments/seen-all: "Mark all as read".

Never one's own comments; never an ended consultant's (their old comments don't trigger
anything), and an ended consultant can't read any of it (404, like every read).
Synthetic families only (``world`` in conftest.py).
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import AccountType, BabyMember, Comment, CommentRead, Role, User
from tests.conftest import World, auth_headers


def _url(world: World, path: str = "") -> str:
    return f"/api/babies/{world.baby_id}/comments{path}"


def _sleep(client: TestClient, world: World, hour: int = 10) -> str:
    body = {
        "start_at": f"2026-10-01T{hour:02d}:00:00+00:00",
        "end_at": f"2026-10-01T{hour:02d}:45:00+00:00",
    }
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _comment(
    client: TestClient, world: World, who: dict[str, str], text: str, sid: str | None = None
) -> None:
    body: dict[str, str] = {"body": text}
    if sid is not None:
        body["sleep_session_id"] = sid
    assert client.post(_url(world), json=body, headers=who).status_code == 201


def _unread(client: TestClient, world: World, who: dict[str, str]) -> dict:  # type: ignore[type-arg]
    r = client.get(_url(world, "/unread"), headers=who)
    assert r.status_code == 200, r.text
    return r.json()  # type: ignore[no-any-return]


def _seen(client: TestClient, world: World, who: dict[str, str], sid: str | None = None) -> None:
    body = {"sleep_session_id": sid} if sid else {}
    r = client.post(_url(world, "/seen"), json=body, headers=who)
    assert r.status_code == 204, r.text


def test_consultant_comment_is_unread_for_each_parent_until_they_open_it(
    client: TestClient, world: World
) -> None:
    sid = _sleep(client, world)
    assert _unread(client, world, world.mom) == {"count": 0, "threads": []}
    _comment(client, world, world.consultant, "Was she fed before this waking?", sid)

    mom = _unread(client, world, world.mom)
    assert mom["count"] == 1
    [thread] = mom["threads"]
    assert thread["sleep_session_id"] == sid
    assert thread["sleep_start_at"].startswith("2026-10-01T10:00:00")
    assert thread["count"] == 1
    assert thread["authors"] == [{"name": "consultant", "role": "consultant"}]
    assert _unread(client, world, world.dad)["count"] == 1
    # No badge for one's own comment.
    assert _unread(client, world, world.consultant)["count"] == 0

    # Mom opens the thread: read for her, still new for dad.
    _seen(client, world, world.mom, sid)
    assert _unread(client, world, world.mom) == {"count": 0, "threads": []}
    assert _unread(client, world, world.dad)["count"] == 1


def test_a_newer_comment_after_opening_is_new_again(client: TestClient, world: World) -> None:
    sid = _sleep(client, world)
    _comment(client, world, world.consultant, "first", sid)
    _seen(client, world, world.mom, sid)
    _seen(client, world, world.mom, sid)  # opening it again is fine (one marker per thread)
    _comment(client, world, world.consultant, "second", sid)
    [thread] = _unread(client, world, world.mom)["threads"]
    assert thread["count"] == 1


def test_general_notes_are_their_own_thread(client: TestClient, world: World) -> None:
    sid = _sleep(client, world)
    _comment(client, world, world.consultant, "Plan: bedtime 19:00")
    _comment(client, world, world.consultant, "Long one!", sid)
    _comment(client, world, world.consultant, "And move the first nap", None)

    mom = _unread(client, world, world.mom)
    assert mom["count"] == 3
    # Newest thread first: the general notes got the last comment.
    assert [(t["sleep_session_id"], t["count"]) for t in mom["threads"]] == [(None, 2), (sid, 1)]
    assert mom["threads"][0]["sleep_start_at"] is None

    _seen(client, world, world.mom)  # {} = the general notes
    mom = _unread(client, world, world.mom)
    assert [(t["sleep_session_id"], t["count"]) for t in mom["threads"]] == [(sid, 1)]


def test_consultant_sees_the_parents_replies(client: TestClient, world: World) -> None:
    sid = _sleep(client, world)
    _comment(client, world, world.consultant, "Was she fed?", sid)
    _comment(client, world, world.mom, "Yes, at 9:40", sid)
    _comment(client, world, world.dad, "And burped", sid)
    cons = _unread(client, world, world.consultant)
    assert cons["count"] == 2
    # Each author once, the latest first.
    assert cons["threads"][0]["authors"] == [
        {"name": "dad", "role": "parent"},
        {"name": "mom", "role": "parent"},
    ]
    # Each parent sees the consultant's question and the other parent's reply, not their own.
    assert _unread(client, world, world.mom)["count"] == 2
    assert _unread(client, world, world.dad)["count"] == 2


def test_mark_all_as_read(client: TestClient, world: World) -> None:
    a, b = _sleep(client, world, 8), _sleep(client, world, 12)
    for sid in (a, b, None):
        _comment(client, world, world.consultant, "note", sid)
    assert _unread(client, world, world.mom)["count"] == 3
    assert client.post(_url(world, "/seen-all"), headers=world.mom).status_code == 204
    assert _unread(client, world, world.mom)["count"] == 0
    assert _unread(client, world, world.dad)["count"] == 3
    _comment(client, world, world.consultant, "later", a)
    assert _unread(client, world, world.mom)["count"] == 1


def _end_consultant(factory: sessionmaker[Session], world: World) -> None:
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()


def test_an_ended_consultants_old_comments_trigger_nothing(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    sid = _sleep(client, world)
    _comment(client, world, world.consultant, "old advice", sid)
    _comment(client, world, world.dad, "a parent's note")
    _end_consultant(db_session_factory, world)
    mom = _unread(client, world, world.mom)
    assert mom["count"] == 1
    assert [t["sleep_session_id"] for t in mom["threads"]] == [None]


def test_an_ended_consultant_reads_nothing(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    sid = _sleep(client, world)
    _comment(client, world, world.mom, "a question for the consultant", sid)
    _end_consultant(db_session_factory, world)
    h = world.consultant
    assert client.get(_url(world, "/unread"), headers=h).status_code == 404
    assert client.post(_url(world, "/seen"), json={}, headers=h).status_code == 404
    seen_sleep = client.post(_url(world, "/seen"), json={"sleep_session_id": sid}, headers=h)
    assert seen_sleep.status_code == 404
    assert client.post(_url(world, "/seen-all"), headers=h).status_code == 404


def test_outsiders_get_404_and_threads_stay_inside_the_baby(
    client: TestClient, world: World
) -> None:
    other_sleep = client.post(
        f"/api/babies/{world.other_baby_id}/sleep",
        json={"start_at": "2026-10-01T10:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"},
        headers=world.stranger,
    ).json()["id"]
    s = world.stranger
    assert client.get(_url(world, "/unread"), headers=s).status_code == 404
    assert client.post(_url(world, "/seen"), json={}, headers=s).status_code == 404
    assert client.post(_url(world, "/seen-all"), headers=s).status_code == 404
    # Another baby's sleep can't be marked through this baby.
    r = client.post(_url(world, "/seen"), json={"sleep_session_id": other_sleep}, headers=world.mom)
    assert r.status_code == 404
    r = client.post(
        _url(world, "/seen"), json={"sleep_session_id": str(uuid.uuid4())}, headers=world.mom
    )
    assert r.status_code == 404


def test_seen_body_is_validated(client: TestClient, world: World) -> None:
    url = _url(world, "/seen")
    assert client.post(url, json={"thread": "all"}, headers=world.mom).status_code == 422
    assert client.post(url, json={"sleep_session_id": "x"}, headers=world.mom).status_code == 422


def test_a_new_member_is_not_shown_the_old_comments_as_new(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    _comment(client, world, world.mom, "from before you joined")
    with db_session_factory() as db:
        u = User(
            auth_id=uuid.uuid4(),
            email="new.consultant@example.com",
            display_name="New",
            account_type=AccountType.CONSULTANT,
        )
        db.add(u)
        db.flush()
        db.add(BabyMember(baby_id=uuid.UUID(world.baby_id), user_id=u.id, role=Role.CONSULTANT))
        db.commit()
        h = auth_headers(str(u.auth_id), u.email)
    assert _unread(client, world, h)["count"] == 0
    _comment(client, world, world.dad, "after")
    assert _unread(client, world, h)["count"] == 1


def test_a_former_members_comment_still_counts(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A comment whose author's account is gone keeps its text, by "Former member" (as on the
    comments screen); it was written by someone else, so it is new until read."""
    _comment(client, world, world.dad, "old note")
    with db_session_factory() as db:
        for c in db.query(Comment).all():
            c.author_id = None
        db.commit()
    [thread] = _unread(client, world, world.mom)["threads"]
    assert thread["authors"] == [{"name": "Former member", "role": None}]


def test_deleting_a_sleep_removes_its_read_markers(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    sid = _sleep(client, world)
    _comment(client, world, world.consultant, "x", sid)
    _seen(client, world, world.mom, sid)
    assert client.delete(f"/api/babies/{world.baby_id}/sleep/{sid}", headers=world.mom).is_success
    with db_session_factory() as db:
        assert db.query(CommentRead).count() == 0


def test_one_marker_per_member_and_thread_in_the_database(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The partial unique indexes: one general-notes marker and one marker per sleep for each
    member (NULL is never equal to NULL in a plain unique constraint, on both databases)."""
    sid = uuid.UUID(_sleep(client, world))
    member = uuid.UUID(world.consultant_member_id)
    now = datetime.now(UTC)
    for thread in (None, sid):
        with db_session_factory() as db:
            db.add(CommentRead(member_id=member, sleep_session_id=thread, seen_at=now))
            db.commit()
        with db_session_factory() as db, pytest.raises(IntegrityError):
            db.add(CommentRead(member_id=member, sleep_session_id=thread, seen_at=now))
            db.commit()


def _set_consultant_until(
    factory: sessionmaker[Session], member_id: str, until: datetime | None
) -> None:
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(member_id))
        assert m is not None
        m.access_until = until
        db.commit()


def test_an_active_consultant_with_an_end_date_counts(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Every real consultant has an end date (family.py refuses one without): until then,
    their comments are new for the parents."""
    _set_consultant_until(
        db_session_factory, world.consultant_member_id, datetime.now(UTC) + timedelta(days=30)
    )
    _comment(client, world, world.consultant, "Was she fed?", _sleep(client, world))
    [thread] = _unread(client, world, world.mom)["threads"]
    assert thread["authors"] == [{"name": "consultant", "role": "consultant"}]


def test_opening_a_thread_again_after_a_new_comment_clears_it(
    client: TestClient, world: World
) -> None:
    """The second open moves the existing marker (the update path), it doesn't add one."""
    for sid in (_sleep(client, world), None):
        _comment(client, world, world.consultant, "first", sid)
        _seen(client, world, world.mom, sid)
        _comment(client, world, world.consultant, "second", sid)
        assert _unread(client, world, world.mom)["count"] == 1
        _seen(client, world, world.mom, sid)
        assert _unread(client, world, world.mom)["count"] == 0


def _consultant_also_in_other_baby(
    factory: sessionmaker[Session], world: World, until: datetime | None
) -> None:
    """The world's consultant also follows the stranger's family (a consultant's usual case)."""
    with factory() as db:
        here = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert here is not None
        db.add(
            BabyMember(
                baby_id=uuid.UUID(world.other_baby_id),
                user_id=here.user_id,
                role=Role.CONSULTANT,
                access_until=until,
            )
        )
        db.commit()


def test_a_consultant_in_several_families_is_judged_by_this_familys_access(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Active in both families: their comment here counts once, as this family's consultant.
    Ended here but active elsewhere: their old comment here triggers nothing."""
    future = datetime.now(UTC) + timedelta(days=30)
    _set_consultant_until(db_session_factory, world.consultant_member_id, future)
    _consultant_also_in_other_baby(db_session_factory, world, future)
    _comment(client, world, world.consultant, "Was she fed?", _sleep(client, world))
    mom = _unread(client, world, world.mom)
    assert mom["count"] == 1
    assert mom["threads"][0]["authors"] == [{"name": "consultant", "role": "consultant"}]

    _end_consultant(db_session_factory, world)  # ended here only
    assert _unread(client, world, world.mom)["count"] == 0


def test_seen_up_to_the_newest_comment_shown(client: TestClient, world: World) -> None:
    """A comment that arrives after the phone loaded the thread stays unread; a time in the
    future is cut to the server's now."""
    sid = _sleep(client, world)
    url = _url(world)
    _comment(client, world, world.consultant, "shown", sid)
    [shown] = client.get(url, params={"sleep_session_id": sid}, headers=world.mom).json()
    _comment(client, world, world.consultant, "arrived meanwhile", sid)
    body = {"sleep_session_id": sid, "up_to": shown["created_at"]}
    assert client.post(_url(world, "/seen"), json=body, headers=world.mom).status_code == 204
    [thread] = _unread(client, world, world.mom)["threads"]
    assert thread["count"] == 1

    later = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    body = {"sleep_session_id": sid, "up_to": later}
    assert client.post(_url(world, "/seen"), json=body, headers=world.mom).status_code == 204
    assert _unread(client, world, world.mom)["count"] == 0
    _comment(client, world, world.consultant, "after", sid)
    assert _unread(client, world, world.mom)["count"] == 1  # the future time wasn't stored

    naive = {"sleep_session_id": sid, "up_to": "2026-10-01T10:00:00"}
    assert client.post(_url(world, "/seen"), json=naive, headers=world.mom).status_code == 422


def test_a_marker_never_moves_back(client: TestClient, world: World) -> None:
    """An older ``up_to`` (a slow phone's late call) doesn't make read comments new again."""
    _comment(client, world, world.consultant, "one")
    [c] = client.get(_url(world), params={"general": True}, headers=world.mom).json()
    _seen(client, world, world.mom)
    old = {"up_to": "2020-01-01T00:00:00+00:00"}
    assert client.post(_url(world, "/seen"), json=old, headers=world.mom).status_code == 204
    assert _unread(client, world, world.mom)["count"] == 0
    assert c["body"] == "one"


def test_two_phones_opening_the_same_thread_at_once(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other phone's request made the marker between this one's lookup and its insert:
    the unique index refuses the insert, and the existing marker is moved instead."""
    from baby_sleep.services.unread_comments import UnreadComments

    _comment(client, world, world.consultant, "first")
    _seen(client, world, world.mom)  # the marker the other phone made
    _comment(client, world, world.consultant, "second")
    real = UnreadComments._update_marker
    calls: list[bool] = []

    def missed_once(self: UnreadComments, sid: uuid.UUID | None, now: datetime) -> bool:
        if not calls:
            calls.append(False)
            return False  # as if the lookup ran before the other phone's insert
        calls.append(True)
        return real(self, sid, now)

    monkeypatch.setattr(UnreadComments, "_update_marker", missed_once)
    _seen(client, world, world.mom)
    assert calls == [False, True]
    assert _unread(client, world, world.mom)["count"] == 0
    with db_session_factory() as db:
        assert db.query(CommentRead).count() == 1


def test_a_consultant_let_back_in_sees_what_was_written_while_away(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """An ended consultant whose access a parent extends again keeps their old read markers
    (Yotam, 15 Dec, PR #229 question 5: "if a client shared info, they want the consultant
    to see all"): what the family wrote while they were away shows as new, and what they
    had already read before the end stays read. Their own old comments that a parent never
    read stay new for the parents."""
    future = datetime.now(UTC) + timedelta(days=30)
    _comment(client, world, world.mom, "read before the end")
    _seen(client, world, world.consultant)
    _comment(client, world, world.consultant, "before the end")
    _end_consultant(db_session_factory, world)
    _comment(client, world, world.mom, "written while they were away")
    sid = _sleep(client, world)
    _comment(client, world, world.dad, "on a sleep while they were away", sid)
    r = client.patch(
        f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}",
        json={"access_until": future.isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 200, r.text
    back = _unread(client, world, world.consultant)
    assert back["count"] == 2  # the two gap comments, not the one read before the end
    assert {th["sleep_session_id"] for th in back["threads"]} == {None, sid}
    assert _unread(client, world, world.mom)["count"] == 2  # the consultant's, and dad's
    _comment(client, world, world.dad, "after they came back")
    assert _unread(client, world, world.consultant)["count"] == 3


def test_extending_an_active_consultant_keeps_their_unread(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A new end date for an active consultant changes nothing they haven't read."""
    _set_consultant_until(
        db_session_factory, world.consultant_member_id, datetime.now(UTC) + timedelta(days=3)
    )
    _comment(client, world, world.mom, "a question")
    later = (datetime.now(UTC) + timedelta(days=60)).isoformat()
    r = client.patch(
        f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}",
        json={"access_until": later},
        headers=world.mom,
    )
    assert r.status_code == 200, r.text
    assert _unread(client, world, world.consultant)["count"] == 1


def test_a_consultant_invited_again_after_the_end_sees_what_was_written_while_away(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The other way back (family.accept_invitation): a new invitation, accepted. The same
    as a new end date: the comments written while they were away show as new (question 5)."""
    from tests.test_family import accept, invite

    _end_consultant(db_session_factory, world)
    _comment(client, world, world.mom, "written while they were away")
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    r = invite(
        client, world.mom, world.baby_id, "consultant@x.com", "consultant", access_until=until
    )
    assert r.status_code == 201, r.text
    assert accept(client, world.consultant, r.json()["link"]).status_code == 200
    assert _unread(client, world, world.consultant)["count"] == 1


def test_opening_a_long_thread_reads_all_of_it(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#232: a parent opens the 205-note general thread the way the app does (GET the
    thread, then /seen up to the newest comment shown). The newest comments are shown, so
    nothing stays unread (it used to stay at 5). Who may read is unchanged: an outsider and
    an ended consultant get 404."""
    for i in range(205):
        _comment(client, world, world.consultant, f"n{i}")
    assert _unread(client, world, world.mom)["count"] == 205
    rows = client.get(_url(world), params={"general": True}, headers=world.mom).json()
    body = {"up_to": rows[-1]["created_at"]}
    assert client.post(_url(world, "/seen"), json=body, headers=world.mom).status_code == 204
    assert _unread(client, world, world.mom)["count"] == 0

    assert client.get(_url(world), headers=world.stranger).status_code == 404
    _end_consultant(db_session_factory, world)
    assert client.get(_url(world), headers=world.consultant).status_code == 404
