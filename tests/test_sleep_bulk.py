"""Add several sleeps at once: ``POST /api/babies/{id}/sleep/bulk`` (#38, slice 1).

The rules under test:

* **All or nothing.** If any row has a problem (a time in the future, a wake-up before the
  start, an overlap with a sleep already in the log or with another row of the batch, a time
  without a timezone offset), nothing is saved and the answer (422) lists every problem with
  its row, in the same shape as FastAPI's own validation errors.
* **Duplicates are skipped**, not refused: a row with the same start and end as a sleep
  already in the log, to the minute (a button sleep's seconds don't count), is reported as
  ``duplicate`` and not saved again, so sending the same rows twice is harmless.
* **Parents only** (``write_access``): a consultant gets 403; a consultant whose access ended
  and an outsider get 404, like every other baby endpoint.
* **Stats are rebuilt once** after the save, for all the days the new sleeps touch, and
  match a full ``recompute-stats``.
* Times arrive as instants with an offset (the app reads the fields on the baby's clock,
  #12): a night across the spring clock change is stored as its real length.

Synthetic babies only.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import BabyMember, SleepDailyStats, SleepSession
from baby_sleep.schemas import BULK_MAX_ROWS
from baby_sleep.services import sleep_bulk
from baby_sleep.sleepstats import store
from tests.conftest import (
    ClockAt,
    World,
    assert_stats_match_recompute,
    count_stats_rows,
    today_at,
)

IL = ZoneInfo("Asia/Jerusalem")
# Whole minutes, a few days back: recent enough that a full recompute covers the same days.
# 14:00 Israel time today, a fixed time of day (#202).
NOW = today_at(14)


@pytest.fixture(autouse=True)
def _fixed_time_of_day(clock_at: ClockAt) -> None:
    """The app's clock reads ``NOW`` when each test starts (#202): with the real clock, a
    sleep started 2 h before a ``NOW`` read when the file was loaded can begin before 07:00
    (a night) and already be past the 09:00 night cap when the test runs."""
    clock_at(NOW)


def _bulk(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep/bulk"


def _row(start: datetime, minutes: int, notes: str | None = None) -> dict[str, Any]:
    row: dict[str, Any] = {
        "start_at": start.isoformat(),
        "end_at": (start + timedelta(minutes=minutes)).isoformat(),
    }
    if notes is not None:
        row["notes"] = notes
    return row


def _count(factory: sessionmaker[Session], baby_id: str) -> int:
    with factory() as db:
        n = db.scalar(
            select(func.count())
            .select_from(SleepSession)
            .where(SleepSession.baby_id == uuid.UUID(baby_id))
        )
        return n or 0


def _problems(r: Any) -> dict[int, list[str]]:
    """The 422 answer as {row index: [problem types]}."""
    assert r.status_code == 422, r.text
    out: dict[int, list[str]] = {}
    for p in r.json()["detail"]:
        assert p["loc"][:2] == ["body", "rows"], p
        out.setdefault(p["loc"][2], []).append(p["type"])
    return out


# ---------- saving ----------


def test_parent_adds_several_sleeps_in_one_request(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    day = NOW - timedelta(days=3)
    rows = [
        _row(day - timedelta(hours=12), 600, "at grandma's"),
        _row(day, 90),
        _row(day + timedelta(hours=4), 45),
    ]
    r = client.post(_bulk(world), json={"rows": rows}, headers=world.mom)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["added"] == 3 and body["skipped"] == 0
    assert [x["index"] for x in body["rows"]] == [0, 1, 2]
    assert {x["status"] for x in body["rows"]} == {"added"}

    log = client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.mom).json()
    assert len(log) == 3
    assert {s["source"] for s in log} == {"manual"}
    assert {s["id"] for s in log} == {x["sleep_id"] for x in body["rows"]}
    assert sorted(s["duration_minutes"] for s in log) == [45, 90, 600]
    assert [s["notes"] for s in log if s["notes"]] == ["at grandma's"]


def test_added_rows_are_marked_typed_in(
    client: TestClient, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every added row has ``end_reason = manual`` (#29), set by the bulk service itself, not
    left to the column default (switched off here, so only the service can set it)."""
    monkeypatch.setattr(SleepSession.__table__.c.end_reason.default, "arg", lambda ctx: None)
    day = NOW - timedelta(days=3)
    r = client.post(
        _bulk(world),
        json={"rows": [_row(day, 90), _row(day + timedelta(hours=4), 45)]},
        headers=world.mom,
    )
    assert r.status_code == 201, r.text
    log = client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.mom).json()
    assert [s["end_reason"] for s in log] == ["manual", "manual"]


def test_the_other_parent_may_add_too(client: TestClient, world: World) -> None:
    r = client.post(
        _bulk(world), json={"rows": [_row(NOW - timedelta(days=1), 60)]}, headers=world.dad
    )
    assert r.status_code == 201, r.text


# ---------- all or nothing ----------


def test_one_bad_row_saves_nothing_and_every_problem_is_listed(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    good = _row(NOW - timedelta(days=2), 60)
    future = _row(NOW + timedelta(hours=1), 30)
    wake_first = {
        "start_at": (NOW - timedelta(days=1)).isoformat(),
        "end_at": (NOW - timedelta(days=1, hours=1)).isoformat(),
    }
    ends_later = _row(NOW - timedelta(minutes=30), 60)  # starts in the past, ends in the future
    r = client.post(
        _bulk(world), json={"rows": [good, future, wake_first, ends_later]}, headers=world.mom
    )
    assert _problems(r) == {
        1: ["start_in_future", "end_in_future"],
        2: ["end_before_start"],
        3: ["end_in_future"],
    }
    assert _count(db_session_factory, world.baby_id) == 0
    assert count_stats_rows(db_session_factory, world.baby_id) == 0


def test_problems_carry_a_readable_message_and_the_field(client: TestClient, world: World) -> None:
    wake_first = {
        "start_at": (NOW - timedelta(days=1)).isoformat(),
        "end_at": (NOW - timedelta(days=1)).isoformat(),  # same minute: not after the start
    }
    r = client.post(_bulk(world), json={"rows": [wake_first]}, headers=world.mom)
    assert r.status_code == 422
    [p] = r.json()["detail"]
    assert p == {
        "loc": ["body", "rows", 0, "end_at"],
        "type": "end_before_start",
        "msg": "Wake-up time must be after the sleep start",
        "ctx": None,
    }


def test_a_time_without_an_offset_is_a_problem_of_its_row(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A naive time can't be placed on any clock, so it is refused, per row, together with
    the other rows' problems (not a bare 422 that hides them)."""
    naive = {"start_at": "2026-12-01T20:00:00", "end_at": "2026-12-02T06:00:00+02:00"}
    r = client.post(
        _bulk(world),
        json={"rows": [_row(NOW - timedelta(days=4), 60), naive, _row(NOW + timedelta(days=1), 5)]},
        headers=world.mom,
    )
    problems = _problems(r)
    assert problems[1] == ["naive_time"]
    assert 0 not in problems and 2 in problems
    assert _count(db_session_factory, world.baby_id) == 0


# ---------- overlaps ----------


def test_overlap_with_a_sleep_in_the_log_is_refused(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    start = NOW - timedelta(days=2)
    existing = _row(start, 120)
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=existing, headers=world.mom)
    assert r.status_code == 201
    rows = [_row(start + timedelta(minutes=60), 120), _row(start - timedelta(hours=5), 60)]
    assert _problems(client.post(_bulk(world), json={"rows": rows}, headers=world.mom)) == {
        0: ["overlaps_existing"]
    }
    assert _count(db_session_factory, world.baby_id) == 1


def test_overlap_with_the_sleep_still_running_is_refused(client: TestClient, world: World) -> None:
    started = NOW - timedelta(hours=2)
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep/start",
        json={"at": started.isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 201, r.text
    rows = [_row(started + timedelta(minutes=10), 20), _row(started - timedelta(hours=3), 60)]
    assert _problems(client.post(_bulk(world), json={"rows": rows}, headers=world.mom)) == {
        0: ["overlaps_existing"]
    }


def test_rows_that_overlap_each_other_are_both_marked(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    start = NOW - timedelta(days=2)
    rows = [
        _row(start, 120),
        _row(start - timedelta(hours=6), 60),  # fine
        _row(start + timedelta(minutes=90), 60),  # overlaps row 0
    ]
    r = client.post(_bulk(world), json={"rows": rows}, headers=world.mom)
    assert _problems(r) == {0: ["overlaps_row"], 2: ["overlaps_row"]}
    by_row = {p["loc"][2]: p for p in r.json()["detail"]}
    assert by_row[0]["ctx"] == {"other_row": 2}
    assert by_row[2]["ctx"] == {"other_row": 0}
    assert _count(db_session_factory, world.baby_id) == 0


def test_the_same_row_twice_in_one_batch_overlaps_itself(client: TestClient, world: World) -> None:
    row = _row(NOW - timedelta(days=1), 60)
    assert _problems(client.post(_bulk(world), json={"rows": [row, row]}, headers=world.mom)) == {
        0: ["overlaps_row"],
        1: ["overlaps_row"],
    }


def test_back_to_back_rows_do_not_overlap(client: TestClient, world: World) -> None:
    """Woke up 10:00, back asleep 10:00: touching is not overlapping (same rule as the log)."""
    start = NOW - timedelta(days=1)
    rows = [_row(start, 60), _row(start + timedelta(minutes=60), 30)]
    r = client.post(_bulk(world), json={"rows": rows}, headers=world.mom)
    assert r.status_code == 201, r.text


def test_rows_touching_logged_sleeps_are_allowed(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Touching a sleep in the log is not overlapping it (the same rule as the single Add):
    a row may start the minute a logged sleep ends, or end the minute one starts, also the
    sleep still running. Each case is its own request, so each is checked on its own."""
    logged_start = NOW - timedelta(days=2)
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep", json=_row(logged_start, 60), headers=world.mom
    )
    assert r.status_code == 201
    running_since = NOW - timedelta(hours=1)
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep/start",
        json={"at": running_since.isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 201, r.text

    starts_at_its_end = _row(logged_start + timedelta(minutes=60), 45)
    ends_at_its_start = _row(logged_start - timedelta(minutes=30), 30)
    ends_when_running_began = _row(running_since - timedelta(minutes=40), 40)
    for row in (starts_at_its_end, ends_at_its_start, ends_when_running_began):
        r = client.post(_bulk(world), json={"rows": [row]}, headers=world.mom)
        assert r.status_code == 201, (row, r.text)
        assert r.json()["added"] == 1
    assert _count(db_session_factory, world.baby_id) == 5


def test_a_failure_after_the_insert_saves_nothing(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """All or nothing also when something breaks after the rows were written (here the stats
    rebuild): the sleeps and the stats are rolled back together."""

    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("stats rebuild failed")

    monkeypatch.setattr(sleep_bulk, "refresh_for_change", broken)
    start = NOW - timedelta(days=3)
    rows = [_row(start + timedelta(hours=4 * i), 60) for i in range(3)]
    with pytest.raises(RuntimeError, match="stats rebuild failed"):
        client.post(_bulk(world), json={"rows": rows}, headers=world.mom)
    assert _count(db_session_factory, world.baby_id) == 0
    assert count_stats_rows(db_session_factory, world.baby_id) == 0


# ---------- duplicates ----------


def test_a_row_identical_to_a_logged_sleep_is_skipped_not_refused(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    start = NOW - timedelta(days=2)
    existing = _row(start, 600, "original note")
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=existing, headers=world.mom)
    assert r.status_code == 201
    existing_id = r.json()["id"]

    new = _row(start + timedelta(hours=12), 60)
    again = {**existing, "notes": "a different note"}
    r = client.post(_bulk(world), json={"rows": [again, new]}, headers=world.mom)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["added"] == 1 and body["skipped"] == 1
    assert body["rows"][0] == {"index": 0, "status": "duplicate", "sleep_id": existing_id}
    assert body["rows"][1]["status"] == "added"
    assert _count(db_session_factory, world.baby_id) == 2
    # The sleep already in the log is left as it was: nothing is overwritten.
    log = client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.mom).json()
    assert next(s for s in log if s["id"] == existing_id)["notes"] == "original note"

    # Sending the same rows again adds nothing.
    r = client.post(_bulk(world), json={"rows": [again, new]}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert r.json()["added"] == 0 and r.json()["skipped"] == 2
    assert {x["status"] for x in r.json()["rows"]} == {"duplicate"}
    assert _count(db_session_factory, world.baby_id) == 2


def test_a_duplicate_written_with_another_offset_is_still_a_duplicate(
    client: TestClient, world: World
) -> None:
    """The same instant, written in UTC instead of the baby's clock, is the same sleep."""
    start = NOW - timedelta(days=2)
    client.post(f"/api/babies/{world.baby_id}/sleep", json=_row(start, 60), headers=world.mom)
    same = _row(start.astimezone(IL), 60)
    r = client.post(_bulk(world), json={"rows": [same]}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert r.json()["rows"][0]["status"] == "duplicate"


def test_duplicates_match_to_the_minute(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A sleep logged with the big button carries seconds (20:00:37) that the form and a file
    don't show: typing it again in whole minutes is a duplicate, not an overlap (review of
    #153, for the upload of an exported file)."""
    start = NOW - timedelta(days=2)
    logged = {
        "start_at": (start + timedelta(seconds=37)).isoformat(),
        "end_at": (start + timedelta(minutes=50, seconds=11)).isoformat(),
    }
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=logged, headers=world.mom)
    assert r.status_code == 201
    logged_id = r.json()["id"]
    r = client.post(_bulk(world), json={"rows": [_row(start, 50)]}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert r.json()["rows"][0] == {"index": 0, "status": "duplicate", "sleep_id": logged_id}
    assert _count(db_session_factory, world.baby_id) == 1
    # A minute off is a different sleep, and so an overlap.
    r = client.post(_bulk(world), json={"rows": [_row(start, 51)]}, headers=world.mom)
    assert _problems(r) == {0: ["overlaps_existing"]}


def _log_short_sleep(client: TestClient, world: World, start: datetime) -> str:
    """A SLEEP / WAKE UP double tap left in the log: 20 s, inside one clock minute (#237)."""
    r = client.post(
        f"/api/babies/{world.baby_id}/sleep",
        json={
            "start_at": (start + timedelta(seconds=5)).isoformat(),
            "end_at": (start + timedelta(seconds=25)).isoformat(),
        },
        headers=world.mom,
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def test_a_same_minute_row_matching_a_short_sleep_is_a_duplicate(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#237: a sleep shorter than a minute is written 10:00 - 10:00 in whole minutes. That
    row is the logged sleep, to the minute, so it is skipped as a duplicate, and the rest of
    the batch is saved (not refused as a wake-up before the start)."""
    start = NOW - timedelta(days=2)
    logged_id = _log_short_sleep(client, world, start)
    same_minute = _row(start, 0)
    new = _row(start + timedelta(hours=1), 60)
    r = client.post(_bulk(world), json={"rows": [same_minute, new]}, headers=world.mom)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["rows"][0] == {"index": 0, "status": "duplicate", "sleep_id": logged_id}
    assert body["rows"][1]["status"] == "added"
    assert (body["added"], body["skipped"]) == (1, 1)
    assert _count(db_session_factory, world.baby_id) == 2
    # Alone too: the log is then searched over that one minute only (10:00 - 10:00), and the
    # sleep logged at 10:00:05 must still be found.
    r = client.post(_bulk(world), json={"rows": [same_minute]}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert r.json()["rows"] == [{"index": 0, "status": "duplicate", "sleep_id": logged_id}]


def test_a_same_minute_row_matching_nothing_is_still_a_problem(
    client: TestClient, world: World
) -> None:
    """#237: only a match in the log makes 10:00 - 10:00 a duplicate. With no sleep logged at
    that minute it stays a wake-up that isn't after the start."""
    start = NOW - timedelta(days=2)
    _log_short_sleep(client, world, start + timedelta(minutes=1))  # a minute later: no match
    r = client.post(_bulk(world), json={"rows": [_row(start, 0)]}, headers=world.mom)
    assert _problems(r) == {0: ["end_before_start"]}


def test_a_wake_up_before_the_start_is_a_problem_whatever_is_logged(
    client: TestClient, world: World
) -> None:
    """#237: a wake-up truly before the start is never a duplicate, also when it falls in the
    minute of a short logged sleep (10:00:40 - 10:00:10), or an hour before (10:00 - 09:00)."""
    start = NOW - timedelta(days=2)
    _log_short_sleep(client, world, start)
    backwards_in_the_minute = {
        "start_at": (start + timedelta(seconds=40)).isoformat(),
        "end_at": (start + timedelta(seconds=10)).isoformat(),
    }
    an_hour_back = _row(start, -60)
    r = client.post(
        _bulk(world), json={"rows": [backwards_in_the_minute, an_hour_back]}, headers=world.mom
    )
    assert _problems(r) == {0: ["end_before_start"], 1: ["end_before_start"]}


def test_rows_may_say_where_and_how(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    row = {**_row(NOW - timedelta(days=1), 60), "fell_asleep_where": "car"}
    r = client.post(_bulk(world), json={"rows": [row]}, headers=world.mom)
    assert r.status_code == 201, r.text
    with db_session_factory() as db:
        s = db.scalar(select(SleepSession))
        assert s is not None and s.fell_asleep_where is not None
        assert s.fell_asleep_where.value == "car" and s.fell_asleep_how is None
    bad = {**_row(NOW - timedelta(hours=5), 60), "fell_asleep_how": "patting"}
    assert client.post(_bulk(world), json={"rows": [bad]}, headers=world.mom).status_code == 422


# ---------- timezone ----------


def test_a_night_across_the_spring_clock_change_keeps_its_real_length(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Jerusalem moves its clocks forward at 02:00 on Fri 27 Mar 2026. 20:00 to 06:00 on the
    wall is 9 hours that night, and it is the night of Thu 26 Mar (SLEEP_METRICS §1, §2
    rule 8). The app sends the instants with the offset of each side of the change."""
    night = {"start_at": "2026-03-26T20:00:00+02:00", "end_at": "2026-03-27T06:00:00+03:00"}
    # The next night's sleep written in UTC: the same clock, read by the server as instants.
    next_night = {"start_at": "2026-03-27T16:30:00Z", "end_at": "2026-03-28T03:30:00Z"}
    r = client.post(_bulk(world), json={"rows": [night, next_night]}, headers=world.mom)
    assert r.status_code == 201, r.text

    log = client.get(f"/api/babies/{world.baby_id}/sleep", headers=world.mom).json()
    by_day = {s["sleep_day"]: s for s in log}
    assert by_day["2026-03-26"]["duration_minutes"] == 540
    assert by_day["2026-03-26"]["night"] is True
    assert by_day["2026-03-27"]["duration_minutes"] == 660
    start = datetime.fromisoformat(by_day["2026-03-27"]["start_at"]).astimezone(IL)
    assert (start.hour, start.minute) == (19, 30)  # 16:30 UTC = 19:30 on the summer clock

    with db_session_factory() as db:
        row = db.scalar(
            select(SleepDailyStats).where(
                SleepDailyStats.baby_id == uuid.UUID(world.baby_id),
                SleepDailyStats.date == date(2026, 3, 26),
            )
        )
        assert row is not None and row.night_sleep_min == 540
    assert_stats_match_recompute(db_session_factory, world.baby_id)


# ---------- stats ----------


def test_stats_are_rebuilt_once_for_the_whole_batch(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[date, date]] = []
    real = store.recompute_days

    def counting(db: Session, baby: Any, first: date, last: date) -> int:
        calls.append((first, last))
        return real(db, baby, first, last)

    monkeypatch.setattr(store, "recompute_days", counting)
    start = NOW - timedelta(days=6)
    rows = [_row(start + timedelta(days=d, hours=h), 60) for d in range(5) for h in (0, 5)]
    r = client.post(_bulk(world), json={"rows": rows}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert len(calls) == 1
    assert count_stats_rows(db_session_factory, world.baby_id) > 0
    assert_stats_match_recompute(db_session_factory, world.baby_id)

    # Nothing new (all duplicates) or a refused batch: nothing to rebuild.
    calls.clear()
    assert client.post(_bulk(world), json={"rows": rows}, headers=world.mom).status_code == 201
    bad = [_row(NOW + timedelta(hours=2), 30)]
    assert client.post(_bulk(world), json={"rows": bad}, headers=world.mom).status_code == 422
    assert calls == []


# ---------- access ----------


def test_consultant_may_not_add_sleeps(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    body = {"rows": [_row(NOW - timedelta(days=1), 60)]}
    r = client.post(_bulk(world), json=body, headers=world.consultant)
    assert r.status_code == 403
    assert _count(db_session_factory, world.baby_id) == 0


def test_consultant_whose_access_ended_and_outsiders_get_404(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    body = {"rows": [_row(NOW - timedelta(days=1), 60)]}
    assert client.post(_bulk(world), json=body, headers=world.stranger).status_code == 404
    assert client.post(_bulk(world), json=body).status_code == 401

    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = NOW - timedelta(minutes=1)
        db.commit()
    assert client.post(_bulk(world), json=body, headers=world.consultant).status_code == 404
    assert _count(db_session_factory, world.baby_id) == 0


# ---------- the request itself ----------


def test_row_limit_and_shape(client: TestClient, world: World) -> None:
    start = NOW - timedelta(days=400)
    too_many = [_row(start + timedelta(hours=2 * i), 60) for i in range(BULK_MAX_ROWS + 1)]
    assert client.post(_bulk(world), json={"rows": too_many}, headers=world.mom).status_code == 422
    assert client.post(_bulk(world), json={"rows": []}, headers=world.mom).status_code == 422
    extra = {**_row(NOW - timedelta(days=1), 60), "source": "button"}
    assert client.post(_bulk(world), json={"rows": [extra]}, headers=world.mom).status_code == 422
    long_note = _row(NOW - timedelta(days=1), 60, "x" * 2001)
    r = client.post(_bulk(world), json={"rows": [long_note]}, headers=world.mom)
    assert r.status_code == 422


def test_the_form_keeps_its_row_limit_even_for_duplicates(client: TestClient, world: World) -> None:
    """Only the upload counts new sleeps alone (#182); one save of the form stays at most
    ``BULK_MAX_ROWS`` rows, also when every row is already in the log."""
    start = NOW - timedelta(days=400)
    rows = [_row(start + timedelta(hours=2 * i), 60) for i in range(BULK_MAX_ROWS)]
    assert client.post(_bulk(world), json={"rows": rows}, headers=world.mom).status_code == 201
    again = [*rows, rows[0]]
    assert client.post(_bulk(world), json={"rows": again}, headers=world.mom).status_code == 422


def test_identical_rows_get_one_overlap_each_and_a_small_answer(
    client: TestClient, world: World
) -> None:
    """200 copies of one row: each row names one row it overlaps, not all 199 others (a
    4.9 MB answer before, QA of #182)."""
    rows = [_row(NOW - timedelta(days=1), 60)] * BULK_MAX_ROWS
    r = client.post(_bulk(world), json={"rows": rows}, headers=world.mom)
    assert r.status_code == 422
    problems = r.json()["detail"]
    assert len(problems) == BULK_MAX_ROWS
    assert sorted(p["loc"][2] for p in problems) == list(range(BULK_MAX_ROWS))
    assert len(r.content) < 100_000, len(r.content)


def test_the_full_row_limit_is_accepted(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    start = NOW - timedelta(days=60)
    rows = [_row(start + timedelta(hours=6 * i), 60) for i in range(BULK_MAX_ROWS)]
    r = client.post(_bulk(world), json={"rows": rows}, headers=world.mom)
    assert r.status_code == 201, r.text
    assert r.json()["added"] == BULK_MAX_ROWS
    assert _count(db_session_factory, world.baby_id) == BULK_MAX_ROWS
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_a_row_overlapping_the_log_and_another_row_gets_both_problems(
    client: TestClient, world: World
) -> None:
    start = NOW - timedelta(days=2)
    client.post(f"/api/babies/{world.baby_id}/sleep", json=_row(start, 60), headers=world.mom)
    rows = [_row(start + timedelta(minutes=30), 60), _row(start + timedelta(minutes=80), 30)]
    assert _problems(client.post(_bulk(world), json={"rows": rows}, headers=world.mom)) == {
        0: ["overlaps_existing", "overlaps_row"],
        1: ["overlaps_row"],
    }


def test_a_minute_after_stops_at_the_last_moment_instead_of_overflowing() -> None:
    """The search windows end a minute past the latest wake-up; at the end of the calendar
    there is no such minute, and the window must stop there, not raise (QA on #417)."""
    last = datetime.max.replace(tzinfo=UTC)
    assert sleep_bulk.a_minute_after(datetime(9999, 12, 31, 23, 59, tzinfo=UTC)) == last
    noon = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    assert sleep_bulk.a_minute_after(noon) == noon + timedelta(minutes=1)
