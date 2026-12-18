"""Automatic stop for a forgotten sleep (#29).

* **Limits** (``services/auto_stop.py``, values in ``tuning.py``): the age band on the
  sleep's local start date, and nap vs night by the sleepstats rules, at their boundaries.
* **Night clock cap:** a sleep judged as night also stops at 09:00 local of the morning that
  ends its sleep day, whichever comes first (DST nights, a resettle forgotten at 05:30).
* **Lazy close:** ``GET /sleep/status``, ``GET /sleep`` and the Excel / CSV exports (#208)
  end an overdue open sleep at ``start + limit`` with ``end_reason = auto_limit`` and
  rebuild the stats once, for a parent only (a consultant never changes the log), also with
  two readers at once. A parent's new sleep (SLEEP, add by hand, add several) closes it
  first too.
* **What a consultant sees** (#176): an overdue sleep shown ending at its automatic stop
  (log, day totals, status, exports), as the parents will see it, with nothing saved.
* **WAKE UP on an overdue sleep:** "end it now" or "at the automatic stop time", safe to retry
  with the same tap time (#122). It never replaces an automatic stop: "not sleeping", also
  when it arrives while the automatic stop holds the row lock (Postgres only).
* **end_reason on every path:** WAKE UP, add by hand, edit, reopen (#117).

Synthetic babies only. Runs on SQLite, and on Postgres with TEST_DATABASE_URL.
"""

import io
import threading
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import (
    Baby,
    BabyMember,
    EndReason,
    SleepDailyStats,
    SleepSession,
    SleepSource,
    User,
)
from baby_sleep.services import auto_stop
from baby_sleep.services.auto_stop import (
    SleepLimits,
    auto_stop_at,
    close_overdue,
    completed_months,
    limits_for_age,
    night_clock_cap,
)
from baby_sleep.services.sleep import (
    NOT_SLEEPING,
    SLEEP_ENDED_MEANWHILE,
    WAKE_BEFORE_START,
    SleepError,
    stop_sleep,
    update_session,
)
from baby_sleep.tuning import AUTO_STOP_LIMITS, AUTO_STOP_NO_AGE
from tests.conftest import World, assert_stats_match_recompute

TZ = ZoneInfo("Asia/Jerusalem")
H = timedelta(hours=1)
M = timedelta(minutes=1)
# A day well in the past, so every limit has run out by the time the tests read.
DAY = datetime.now(TZ).date() - timedelta(days=3)


def at(d: date, hh: int, mm: int = 0) -> datetime:
    """``hh:mm`` on day ``d`` in Israel, as UTC."""
    return datetime.combine(d, time(hh, mm), tzinfo=TZ).astimezone(UTC)


def limits(nap_h: float, night_h: float) -> SleepLimits:
    return SleepLimits(nap=timedelta(hours=nap_h), night=timedelta(hours=night_h))


def born_months_before(d: date, months: int) -> datetime:
    """A birth date that makes a baby exactly ``months`` (completed) old on ``d``."""
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return datetime(y, m + 1, min(d.day, 28), tzinfo=UTC)


# ---------- the age band ----------


@pytest.mark.parametrize(
    ("birth", "on", "months"),
    [
        (date(2026, 3, 10), date(2026, 7, 9), 3),  # the day before the 4-month birthday
        (date(2026, 3, 10), date(2026, 7, 10), 4),  # the birthday itself
        (date(2026, 1, 31), date(2026, 2, 27), 0),
        (date(2026, 1, 31), date(2026, 2, 28), 1),  # born on the 31st: the month's last day
        (date(2024, 2, 29), date(2025, 2, 28), 12),
        (date(2026, 5, 1), date(2026, 4, 30), 0),  # not born yet on that day: never negative
        (date(2025, 12, 7), date(2026, 12, 7), 12),  # across a new year
    ],
)
def test_completed_months(birth: date, on: date, months: int) -> None:
    assert completed_months(birth, on) == months


@pytest.mark.parametrize(
    ("months", "nap_h", "night_h"),
    [
        (0, 3.5, 8),
        (3, 3.5, 8),  # last month of 0-3
        (4, 3, 13),  # 4 months and older
        (7, 3, 13),
        (12, 3, 13),
        (24, 3, 13),
        (60, 3, 13),
        (None, 3.5, 13),  # no birth date: the longest nap and night in the table
    ],
)
def test_limits_per_age_band(months: int | None, nap_h: float, night_h: float) -> None:
    assert limits_for_age(months) == limits(nap_h, night_h)


def test_limits_table_is_ordered_and_starts_at_birth() -> None:
    starts = [row[0] for row in AUTO_STOP_LIMITS]
    assert starts[0] == 0 and starts == sorted(starts) and len(set(starts)) == len(starts)
    assert (
        max(row[1] for row in AUTO_STOP_LIMITS),
        max(row[2] for row in AUTO_STOP_LIMITS),
    ) == AUTO_STOP_NO_AGE


# ---------- nap or night, per band (service level) ----------


@pytest.fixture
def db(db_session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with db_session_factory() as s:
        yield s


def _baby(db: Session, birth: datetime | None) -> Baby:
    baby = Baby(name="Synthetic", timezone=str(TZ), birth_date=birth)
    db.add(baby)
    db.flush()
    return baby


def _sleep(db: Session, baby: Baby, start: datetime, end: datetime | None = None) -> SleepSession:
    s = SleepSession(baby_id=baby.id, start_at=start, end_at=end, source=SleepSource.BUTTON)
    db.add(s)
    db.flush()
    return s


@pytest.mark.parametrize(
    ("months", "nap_h", "night_h"),
    [(2, 3.5, 8), (5, 3, 13), (9, 3, 13), (30, 3, 13), (None, 3.5, 13)],
)
def test_nap_and_night_limit_for_each_band(
    db: Session, months: int | None, nap_h: float, night_h: float
) -> None:
    birth = None if months is None else born_months_before(DAY, months)
    baby = _baby(db, birth)
    nap = _sleep(db, baby, at(DAY, 10))  # a morning sleep: a nap (rule 5)
    assert auto_stop_at(db, baby, nap) == at(DAY, 10) + nap_h * H
    db.delete(nap)
    db.flush()
    night = _sleep(db, baby, at(DAY, 20))  # in the night window; 13 h ends at the 09:00 cap
    assert auto_stop_at(db, baby, night) == at(DAY, 20) + night_h * H


@pytest.mark.parametrize(
    ("hh", "mm", "stop_day", "stop_hh", "stop_mm"),
    [
        (7, 0, 0, 10, 0),  # 07:00: the window has closed, a nap (rule 4): 3 h
        (6, 59, 0, 9, 0),  # 06:59 with nothing before it: still the night: the 09:00 cap
        (16, 59, 0, 19, 59),  # starts before 17:00: a nap even if it runs past 19:00 (rule 5)
        (17, 0, 1, 6, 0),  # from 17:00 it would last past 19:30: night (rule 3): 13 h
        (18, 59, 1, 7, 59),
        (19, 0, 1, 8, 0),  # in the window (rule 1): 13 h, before the cap
        (20, 30, 1, 9, 0),  # 13 h would be 09:30: the cap
        (3, 0, 0, 9, 0),
    ],
)
def test_nap_or_night_at_the_rule_boundaries(
    db: Session, hh: int, mm: int, stop_day: int, stop_hh: int, stop_mm: int
) -> None:
    baby = _baby(db, born_months_before(DAY, 9))  # 4 months and older: nap 3 h, night 13 h
    s = _sleep(db, baby, at(DAY, hh, mm))
    assert auto_stop_at(db, baby, s) == at(DAY + timedelta(days=stop_day), stop_hh, stop_mm)


@pytest.mark.parametrize(("hh", "mm", "stop_hh"), [(5, 0, 8), (4, 59, 9)])
def test_early_morning_nap_after_an_hour_awake_gets_the_nap_limit(
    db: Session, hh: int, mm: int, stop_hh: int
) -> None:
    """Rule 4a: the night ended at 04:00; asleep again 60 min later is an early nap (3 h,
    08:00), 59 min later is back to sleep (the night: the 09:00 cap). Uses the sleeps
    before it."""
    baby = _baby(db, born_months_before(DAY, 9))
    _sleep(db, baby, at(DAY - timedelta(days=1), 19), at(DAY, 4))
    s = _sleep(db, baby, at(DAY, hh, mm))
    assert auto_stop_at(db, baby, s) == at(DAY, stop_hh)


def test_age_band_is_counted_on_the_local_start_date(db: Session) -> None:
    """Born 10 Mar: 23:30 on 9 Jul in Israel is still 3 months (night 8 h, before the cap);
    00:30 on 10 Jul (still 9 Jul in UTC) is 4 months (night 13 h, so the 09:00 cap)."""
    baby = _baby(db, datetime(2026, 3, 10, tzinfo=UTC))
    before = _sleep(db, baby, at(date(2026, 7, 9), 23, 30))
    assert auto_stop_at(db, baby, before) == before.start_at + 8 * H
    db.delete(before)
    db.flush()
    after = _sleep(db, baby, at(date(2026, 7, 10), 0, 30))
    assert after.start_at.date() == date(2026, 7, 9)  # UTC date is still the 9th
    assert auto_stop_at(db, baby, after) == at(date(2026, 7, 10), 9)


# ---------- the night clock cap (Yotam on PR #157) ----------


@pytest.mark.parametrize(
    ("hh", "mm", "cap_day"),
    [
        (0, 30, 0),  # after midnight: the same morning
        (5, 30, 0),  # a resettle
        (6, 59, 0),  # the last minute of the night window
        (7, 0, 1),  # the window has closed: never a cap a few minutes away, the next morning's
        (8, 59, 1),  # (no night starts here today, but a cap 1 minute away must not happen)
        (9, 0, 1),
        (17, 0, 1),  # an early bedtime
        (19, 0, 1),
        (23, 59, 1),
    ],
)
def test_night_clock_cap_is_the_morning_that_ends_the_sleep_day(
    db: Session, hh: int, mm: int, cap_day: int
) -> None:
    baby = _baby(db, None)
    assert night_clock_cap(baby, at(DAY, hh, mm)) == at(DAY + timedelta(days=cap_day), 9)


def test_night_clock_cap_set_before_the_window_ends_is_still_after_the_start(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A cap moved earlier than 07:00 in tuning.py: a 06:30 start would get 06:00 the same
    morning, before it started; the next morning's is used instead."""
    monkeypatch.setattr(auto_stop, "AUTO_STOP_NIGHT_CLOCK_CAP", "06:00")
    baby = _baby(db, None)
    assert night_clock_cap(baby, at(DAY, 6, 30)) == at(DAY + timedelta(days=1), 6)
    assert night_clock_cap(baby, at(DAY, 5, 30)) == at(DAY, 6)


def test_a_resettle_forgotten_at_0530_stops_at_0900(db: Session) -> None:
    """The night ended at 04:50; asleep again at 05:30 (40 min awake) is the night again
    (rule 4a), so 13 h would run to 18:30: the cap stops it at 09:00."""
    baby = _baby(db, born_months_before(DAY, 9))
    _sleep(db, baby, at(DAY - timedelta(days=1), 19), at(DAY, 4, 50))
    s = _sleep(db, baby, at(DAY, 5, 30))
    db.commit()
    assert auto_stop_at(db, baby, s) == at(DAY, 9)
    closed = close_overdue(db, baby, now=at(DAY, 9))
    assert closed is not None and closed.end_at == at(DAY, 9)
    assert closed.end_reason == EndReason.AUTO_LIMIT


def test_a_nap_is_never_capped(db: Session) -> None:
    baby = _baby(db, born_months_before(DAY, 9))
    _sleep(db, baby, at(DAY - timedelta(days=1), 19), at(DAY, 6))
    s = _sleep(db, baby, at(DAY, 7, 30))  # a morning nap, past 09:00 at its 3 h limit
    assert auto_stop_at(db, baby, s) == at(DAY, 10, 30)


@pytest.mark.parametrize(
    ("night_of", "stop_hh"),
    [
        # Spring forward (27 Mar 2026, 02:00 -> 03:00): 20:00 -> 09:00 is 12 real hours, so
        # the cap comes before 13 h and the sleep stops at 09:00 local.
        (date(2026, 3, 26), 9),
        # Fall back (25 Oct 2026, 02:00 -> 01:00): 20:00 -> 09:00 is 14 real hours, so 13 h
        # comes first: 08:00 local.
        (date(2026, 10, 24), 8),
    ],
)
def test_night_clock_cap_on_daylight_saving_nights(
    db: Session, night_of: date, stop_hh: int
) -> None:
    baby = _baby(db, born_months_before(night_of, 9))
    s = _sleep(db, baby, at(night_of, 20))
    morning = night_of + timedelta(days=1)
    assert night_clock_cap(baby, s.start_at) == at(morning, 9)
    assert auto_stop_at(db, baby, s) == at(morning, stop_hh)
    assert auto_stop_at(db, baby, s).astimezone(TZ).time() == time(stop_hh)


def test_close_overdue_at_the_exact_limit(db: Session) -> None:
    baby = _baby(db, born_months_before(DAY, 9))
    s = _sleep(db, baby, at(DAY, 10))
    db.commit()
    limit = at(DAY, 13)
    assert close_overdue(db, baby, now=limit - timedelta(seconds=1)) is None
    assert db.get(SleepSession, s.id).end_at is None  # type: ignore[union-attr]
    closed = close_overdue(db, baby, now=limit)
    assert closed is not None and closed.id == s.id
    assert closed.end_at == limit and closed.end_reason == EndReason.AUTO_LIMIT
    assert closed.ended_by_id is None
    assert close_overdue(db, baby, now=limit + H) is None  # nothing open any more


# ---------- API: the lazy close ----------


def _base(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _set_birth(factory: sessionmaker[Session], world: World, months: int) -> None:
    with factory() as s:
        baby = s.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.birth_date = born_months_before(DAY, months)
        s.commit()


def _start(client: TestClient, world: World, start: datetime) -> str:
    r = client.post(f"{_base(world)}/start", json={"at": start.isoformat()}, headers=world.mom)
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _row(factory: sessionmaker[Session], sid: str) -> SleepSession:
    with factory() as s:
        row = s.get(SleepSession, uuid.UUID(sid))
        assert row is not None
        return row


@pytest.fixture
def overdue_nap(client: TestClient, world: World, db_session_factory: sessionmaker[Session]) -> str:
    """A 9-month-old's nap started at 10:00 three days ago and never stopped (limit 3 h)."""
    _set_birth(db_session_factory, world, 9)
    # A night before it, so the stats have a day to rebuild.
    r = client.post(
        _base(world),
        json={
            "start_at": at(DAY - timedelta(days=1), 19).isoformat(),
            "end_at": at(DAY, 6, 30).isoformat(),
        },
        headers=world.mom,
    )
    assert r.status_code == 201, r.text
    return _start(client, world, at(DAY, 10))


def test_status_stops_an_overdue_sleep_at_the_limit(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    status = client.get(f"{_base(world)}/status", headers=world.dad).json()
    assert status["is_sleeping"] is False and status["current"] is None
    assert status["auto_stop_at"] is None
    assert datetime.fromisoformat(status["last_woke_at"]) == at(DAY, 13)
    row = _row(db_session_factory, overdue_nap)
    assert row.end_at == at(DAY, 13) and row.end_reason == EndReason.AUTO_LIMIT
    assert row.ended_by_id is None
    # The stats were rebuilt: the 3 h nap is in its day, exactly as recompute-stats has it.
    assert_stats_match_recompute(db_session_factory, world.baby_id)
    with db_session_factory() as s:
        row_of_day = s.scalar(
            select(SleepDailyStats).where(
                SleepDailyStats.baby_id == uuid.UUID(world.baby_id), SleepDailyStats.date == DAY
            )
        )
        assert row_of_day is not None and row_of_day.nap_min_total == 180
    log = client.get(_base(world), headers=world.mom).json()
    assert log[0]["id"] == overdue_nap and log[0]["end_reason"] == "auto_limit"
    assert log[0]["duration_minutes"] == 180 and log[0]["night"] is False


def test_the_log_stops_an_overdue_sleep_too(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    log = client.get(_base(world), params={"limit": 1}, headers=world.mom).json()
    assert log[0]["id"] == overdue_nap
    assert log[0]["end_reason"] == "auto_limit"
    assert datetime.fromisoformat(log[0]["end_at"]) == at(DAY, 13)
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_status_gives_the_limit_of_a_sleep_still_within_it(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    _set_birth(db_session_factory, world, 9)
    # 1 h ago: under every limit, whatever the time of day.
    start = (datetime.now(UTC) - H).replace(microsecond=0)
    sid = _start(client, world, start)
    status = client.get(f"{_base(world)}/status", headers=world.mom).json()
    assert status["is_sleeping"] is True and status["current"]["id"] == sid
    assert status["current"]["end_reason"] is None
    with db_session_factory() as s:
        baby = s.get(Baby, uuid.UUID(world.baby_id))
        row = s.get(SleepSession, uuid.UUID(sid))
        assert baby is not None and row is not None
        expected = auto_stop_at(s, baby, row)
    assert datetime.fromisoformat(status["auto_stop_at"]) == expected
    # The 9-month-old's nap limit, or the night limit / the 09:00 cap, whichever is first.
    assert expected - start == 3 * H or timedelta(0) < expected - start <= 13 * H


@pytest.mark.parametrize(
    ("who", "overdue", "times"),
    [
        ("mom", False, 1),
        ("consultant", False, 1),
        ("consultant", True, 1),
        # Overdue for a parent: once to see it, once more under the row lock before the stop
        # (the start may have just been edited), never a third time after it.
        ("mom", True, 2),
    ],
)
def test_status_works_out_the_stop_time_once(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
    who: str,
    overdue: bool,
    times: int,
) -> None:
    """#159, item 8: ``GET /status`` works out ``auto_stop_at`` (a sleepstats labelling of
    the sleeps around it) once, and gives the same answer as before."""
    _set_birth(db_session_factory, world, 9)
    start = at(DAY, 10) if overdue else (datetime.now(UTC) - H).replace(microsecond=0)
    _start(client, world, start)
    calls: list[int] = []
    real = auto_stop.auto_stop_at
    monkeypatch.setattr(auto_stop, "auto_stop_at", lambda *a: (calls.append(1), real(*a))[1])
    status = client.get(f"{_base(world)}/status", headers=getattr(world, who)).json()
    assert len(calls) == times
    assert status["is_sleeping"] is not overdue
    if overdue:
        assert status["auto_stop_at"] is None
        assert datetime.fromisoformat(status["last_woke_at"]) == at(DAY, 13)
    else:
        assert datetime.fromisoformat(status["auto_stop_at"]) > datetime.now(UTC)


def _stats_rows(factory: sessionmaker[Session], world: World) -> list[tuple[object, ...]]:
    """The baby's daily stats rows, as plain values, to check that a read changed nothing."""
    with factory() as s:
        rows = s.scalars(
            select(SleepDailyStats)
            .where(SleepDailyStats.baby_id == uuid.UUID(world.baby_id))
            .order_by(SleepDailyStats.date)
        )
        return [(r.id, r.date, r.nap_min_total, r.night_sleep_min, r.computed_at) for r in rows]


def test_a_consultant_read_never_stops_it_and_outsiders_change_nothing(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """Yotam on PR #157: a consultant never changes the log, not even by reading it. Since
    #176 they see the overdue sleep as the parents will (``test_a_consultant_sees_...``),
    but nothing is saved until a parent reads."""
    base = _base(world)
    # The other baby's parent, and the consultant after their access ended: 404, untouched.
    assert client.get(f"{base}/status", headers=world.stranger).status_code == 404
    assert client.get(base, headers=world.stranger).status_code == 404
    with db_session_factory() as s:
        m = s.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - M
        s.commit()
    assert client.get(f"{base}/status", headers=world.consultant).status_code == 404
    assert client.get(base, headers=world.consultant).status_code == 404
    assert _row(db_session_factory, overdue_nap).end_at is None
    # While their access lasts, the consultant reads everything; still nothing is saved.
    with db_session_factory() as s:
        m = s.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = None
        s.commit()
    stats_before = _stats_rows(db_session_factory, world)
    for path in ("/sleep/status", "/sleep", "/stats", "/stats/compare"):
        assert client.get(f"/api/babies/{world.baby_id}{path}", headers=world.consultant).is_success
    for path in ("/export.xlsx", "/export.csv"):
        assert client.get(f"{base}{path}", headers=world.consultant).is_success
    row = _row(db_session_factory, overdue_nap)
    assert row.end_at is None and row.end_reason is None
    assert _stats_rows(db_session_factory, world) == stats_before
    # A parent's read stops it.
    assert client.get(f"{base}/status", headers=world.dad).json()["is_sleeping"] is False
    assert _row(db_session_factory, overdue_nap).end_reason == EndReason.AUTO_LIMIT


def test_a_consultant_sees_an_overdue_sleep_as_the_parents_will(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """#176, option 1: past its automatic stop, the consultant sees the sleep ending at that
    time, "stopped automatically", in the log (row and day total) and in /sleep/status,
    exactly as the parents see it once a parent's read saves the stop."""
    base = _base(world)
    status = client.get(f"{base}/status", headers=world.consultant).json()
    assert status["is_sleeping"] is False and status["current"] is None
    assert status["auto_stop_at"] is None
    assert datetime.fromisoformat(status["last_woke_at"]) == at(DAY, 13)
    seen = client.get(base, headers=world.consultant).json()
    assert seen[0]["id"] == overdue_nap and seen[0]["end_reason"] == "auto_limit"
    assert datetime.fromisoformat(seen[0]["end_at"]) == at(DAY, 13)
    assert seen[0]["duration_minutes"] == 180 and seen[0]["night"] is False
    assert seen[0]["whole_minutes"] == 180  # #92: up to the shown stop, not to now
    assert seen[0]["sleep_day"] == DAY.isoformat()
    assert _row(db_session_factory, overdue_nap).end_at is None  # shown, not saved

    # A parent opens the app: the stop is saved, and both now read the same log and status.
    parent_status = client.get(f"{base}/status", headers=world.mom).json()
    assert client.get(base, headers=world.mom).json() == seen
    assert client.get(base, headers=world.consultant).json() == seen
    assert client.get(f"{base}/status", headers=world.consultant).json() == parent_status
    assert parent_status == status


def test_a_consultant_sees_a_sleep_within_its_limit_as_running(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """#176: before the automatic stop time, nothing changes for the consultant."""
    _set_birth(db_session_factory, world, 9)
    start = (datetime.now(UTC) - H).replace(microsecond=0)  # under every limit
    sid = _start(client, world, start)
    status = client.get(f"{_base(world)}/status", headers=world.consultant).json()
    assert status["is_sleeping"] is True and status["current"]["id"] == sid
    assert status["auto_stop_at"] is not None
    assert datetime.fromisoformat(status["auto_stop_at"]) > datetime.now(UTC)
    log = client.get(_base(world), headers=world.consultant).json()
    assert log[0]["id"] == sid and log[0]["end_at"] is None and log[0]["end_reason"] is None
    assert client.get(_base(world), headers=world.mom).json() == log


def _saved_nap_minutes(factory: sessionmaker[Session], world: World) -> int:
    """The naps of sleep day DAY in the saved ``sleep_daily_stats``, which ``GET /stats``
    (the stats card) reads."""
    with factory() as s:
        minutes = s.scalar(
            select(SleepDailyStats.nap_min_total).where(
                SleepDailyStats.baby_id == uuid.UUID(world.baby_id), SleepDailyStats.date == DAY
            )
        )
    return minutes or 0


def test_a_consultants_card_can_tell_the_overdue_sleep_is_not_counted_yet(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """#199, option 3: the stats card (``GET /stats``, from the saved ``sleep_daily_stats``)
    leaves out an overdue sleep that only a consultant has seen, while the log shows it
    stopped. The card tells them from ``GET /stats/hints``, which it loads already: the stop
    comes there with ``running: true`` (shown, not saved), until a parent's read saves it.
    Then it is counted in the card's numbers and no longer ``running``, so the note goes."""
    hints_path = f"/api/babies/{world.baby_id}/stats/hints"
    before = _saved_nap_minutes(db_session_factory, world)
    [hint] = client.get(hints_path, headers=world.consultant).json()["auto_stopped"]
    assert hint["sleep_id"] == overdue_nap and hint["running"] is True
    assert hint["night"] is False and hint["date"] == DAY.isoformat()
    assert datetime.fromisoformat(hint["end_at"]) == at(DAY, 13)
    assert _row(db_session_factory, overdue_nap).end_at is None  # the consultant saved nothing

    client.get(_base(world), headers=world.dad)  # a parent opens the app: the stop is saved
    [hint] = client.get(hints_path, headers=world.consultant).json()["auto_stopped"]
    assert hint["sleep_id"] == overdue_nap and hint["running"] is False
    assert _saved_nap_minutes(db_session_factory, world) == before + 180


def _sleep_sheet_last_row(content: bytes) -> tuple[object, ...]:
    wb = load_workbook(io.BytesIO(content))
    return list(wb["Sleep log"].iter_rows(values_only=True))[-1]


def test_a_consultants_export_shows_the_automatic_stop(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """#176: the consultant's Excel and CSV files show the overdue sleep ending at its
    automatic stop, and the "Daily totals" sheet counts it, as after a parent's read."""
    base = _base(world)
    xlsx = client.get(f"{base}/export.xlsx", headers=world.consultant).content
    last = _sleep_sheet_last_row(xlsx)
    assert last[2:6] == (
        at(DAY, 10).astimezone(TZ).replace(tzinfo=None),
        at(DAY, 13).astimezone(TZ).replace(tzinfo=None),
        timedelta(hours=3),
        180,
    )
    totals = list(load_workbook(io.BytesIO(xlsx))["Daily totals"].iter_rows(values_only=True))
    day_row = next(r for r in totals if r[0] == datetime.combine(DAY, time()))
    assert day_row[2] == 180  # naps (minutes)
    lines = client.get(f"{base}/export.csv", headers=world.consultant).text.splitlines()
    assert lines[-1].split(",")[3] == at(DAY, 13).astimezone(TZ).strftime("%Y-%m-%d %H:%M")
    assert _row(db_session_factory, overdue_nap).end_at is None  # shown, not saved
    # Once a parent's read saves the stop, the consultant's file reads the same.
    client.get(f"{base}/status", headers=world.dad)
    after = client.get(f"{base}/export.xlsx", headers=world.consultant).content
    assert _sleep_sheet_last_row(after) == last


@pytest.mark.parametrize("path", ["/export.xlsx", "/export.csv"])
def test_a_parents_export_stops_an_overdue_sleep_first(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    path: str,
) -> None:
    """#208: a parent's download is a parent's read like the log and the status (#29): it
    saves the automatic stop first, so the file shows the sleep stopped, "automatic", with
    its stats, the same file as the consultant's at the same moment."""
    base = _base(world)
    consultants = client.get(f"{base}{path}", headers=world.consultant)
    assert _row(db_session_factory, overdue_nap).end_at is None  # the consultant saved nothing
    parents = client.get(f"{base}{path}", headers=world.mom)
    assert parents.status_code == 200, parents.text
    row = _row(db_session_factory, overdue_nap)
    assert row.end_at == at(DAY, 13) and row.end_reason == EndReason.AUTO_LIMIT
    assert_stats_match_recompute(db_session_factory, world.baby_id)
    if path.endswith(".csv"):
        last = parents.text.splitlines()[-1].split(",")
        assert last[3] == at(DAY, 13).astimezone(TZ).strftime("%Y-%m-%d %H:%M")
        assert last[-1] == "automatic"
        assert parents.text == consultants.text
    else:
        assert _sleep_sheet_last_row(parents.content) == _sleep_sheet_last_row(consultants.content)
        for sheet in ("Sleep log", "Daily totals"):
            mine = list(load_workbook(io.BytesIO(parents.content))[sheet].values)
            theirs = list(load_workbook(io.BytesIO(consultants.content))[sheet].values)
            assert mine == theirs, sheet


def test_shown_as_auto_stopped_is_a_copy_never_saved(db: Session) -> None:
    """The service behind #176: an overdue open sleep comes back as a new, unsaved object
    ended at ``auto_stop_at`` with the automatic stop's values; the sleep itself, a finished
    sleep and one still within its limit are handed back as they are."""
    baby = _baby(db, born_months_before(DAY, 9))
    done = _sleep(db, baby, at(DAY, 7), at(DAY, 8))
    nap = _sleep(db, baby, at(DAY, 10))
    db.commit()
    limit = auto_stop_at(db, baby, nap)
    assert limit == at(DAY, 13)
    within = auto_stop.shown_as_auto_stopped(db, baby, [nap, done], now=limit - M)
    assert within[0] is nap and within[1] is done
    shown, same = auto_stop.shown_as_auto_stopped(db, baby, [nap, done], now=limit)
    assert same is done and shown is not nap
    assert (shown.id, shown.start_at, shown.end_at) == (nap.id, nap.start_at, limit)
    assert shown.end_reason == EndReason.AUTO_LIMIT and shown.duration_minutes == 180
    assert shown.created_by_id == nap.created_by_id and shown.source == nap.source
    assert nap.end_at is None and nap.end_reason is None
    assert shown not in db and not db.dirty and not db.new
    db.commit()
    db.expire_all()
    assert db.get(SleepSession, nap.id).end_at is None  # type: ignore[union-attr]


def test_a_parents_new_sleep_stops_the_overdue_one_first(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """Only a consultant has looked since: a parent's SLEEP (a write) closes the forgotten
    sleep at its limit and then starts the new one, instead of "already sleeping"."""
    client.get(f"{_base(world)}/status", headers=world.consultant)
    new = _start(client, world, (datetime.now(UTC) - M).replace(microsecond=0))
    old = _row(db_session_factory, overdue_nap)
    assert (old.end_at, old.end_reason) == (at(DAY, 13), EndReason.AUTO_LIMIT)
    assert _row(db_session_factory, new).end_at is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


@pytest.mark.parametrize("how", ["add by hand", "add several"])
def test_adding_a_sleep_by_hand_stops_the_overdue_one_first(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    how: str,
) -> None:
    """Like SLEEP, a parent's typed-in sleep (one, or several at once) first closes the
    forgotten nap at its limit (13:00), so a later sleep the same afternoon is saved instead
    of overlapping a nap that still looks open (#159, item 2)."""
    client.get(f"{_base(world)}/status", headers=world.consultant)  # a read that closes nothing
    sleep = {"start_at": at(DAY, 15).isoformat(), "end_at": at(DAY, 16).isoformat()}
    if how == "add by hand":
        r = client.post(_base(world), json=sleep, headers=world.mom)
    else:
        r = client.post(f"{_base(world)}/bulk", json={"rows": [sleep]}, headers=world.mom)
    assert r.status_code == 201, r.text
    old = _row(db_session_factory, overdue_nap)
    assert (old.end_at, old.end_reason) == (at(DAY, 13), EndReason.AUTO_LIMIT)
    assert_stats_match_recompute(db_session_factory, world.baby_id)


# ---------- two readers at once ----------


def test_two_readers_at_once_stop_it_once(
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both parents open the app at the same moment: both see the sleep overdue, both try.
    The row lock (Postgres) or the single writer (SQLite) plus the conditional update let
    exactly one stop it, and the stats are rebuilt once."""
    both_saw_it = threading.Barrier(2, timeout=10)
    real_lock = auto_stop._lock_open

    def lock_after_both_looked(db: Session, sleep_id: uuid.UUID) -> SleepSession | None:
        both_saw_it.wait()  # both passed the plain read: the race is on
        return real_lock(db, sleep_id)

    rebuilds: list[int] = []
    real_refresh = auto_stop.refresh_for_change
    monkeypatch.setattr(auto_stop, "_lock_open", lock_after_both_looked)
    monkeypatch.setattr(
        auto_stop,
        "refresh_for_change",
        lambda *a: (rebuilds.append(1), real_refresh(*a))[1],
    )
    results: list[SleepSession | None] = []
    errors: list[BaseException] = []

    def reader() -> None:
        try:
            with db_session_factory() as s:
                baby = s.get(Baby, uuid.UUID(world.baby_id))
                assert baby is not None
                results.append(close_overdue(s, baby))
        except BaseException as e:  # reported below, not lost in the thread
            errors.append(e)

    threads = [threading.Thread(target=reader) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not errors, errors
    assert sorted(r is None for r in results) == [False, True], results
    assert rebuilds == [1]
    row = _row(db_session_factory, overdue_nap)
    assert row.end_at == at(DAY, 13) and row.end_reason == EndReason.AUTO_LIMIT
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_conditional_update_skips_a_sleep_stopped_meanwhile(
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without the lock (an out-of-date copy of the row, as SQLite's ignored FOR UPDATE could
    give), the conditional update still writes nothing once the row is no longer open."""
    with db_session_factory() as s:
        stale = s.get(SleepSession, uuid.UUID(overdue_nap))
        assert stale is not None
        s.expunge(stale)
    with db_session_factory() as s:  # the other parent's WAKE UP lands first
        row = s.get(SleepSession, uuid.UUID(overdue_nap))
        assert row is not None
        row.end_at, row.end_reason = at(DAY, 11), EndReason.BUTTON
        s.commit()
    rebuilds: list[int] = []
    monkeypatch.setattr(auto_stop, "_lock_open", lambda db, sid: db.merge(stale, load=False))
    monkeypatch.setattr(auto_stop, "refresh_for_change", lambda *a: rebuilds.append(1))
    monkeypatch.setattr(auto_stop, "get_open_session", lambda db, bid: stale)
    with db_session_factory() as s:
        baby = s.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        assert close_overdue(s, baby) is None
    assert rebuilds == []
    row = _row(db_session_factory, overdue_nap)
    assert row.end_at == at(DAY, 11) and row.end_reason == EndReason.BUTTON


# ---------- WAKE UP on an overdue sleep ----------


def _stop(
    client: TestClient, world: World, when: datetime | None, *, at_limit: bool = False
) -> dict[str, object]:
    """WAKE UP from dad's phone. ``at_limit``: sent the way the late WAKE UP popup's "At the
    automatic stop time" sends it (#189), with ``at_limit: true``."""
    body: dict[str, object] | None = {"at": when.isoformat()} if when else None
    if at_limit:
        body = {**(body or {}), "at_limit": True}
    r = client.post(f"{_base(world)}/stop", json=body, headers=world.dad)
    return {"status": r.status_code, **r.json()}


def _newest(client: TestClient, world: World) -> list[dict[str, object]]:
    """What the app's "did my tap land?" check reads (#122): the 2 newest sleeps."""
    return list(client.get(_base(world), params={"limit": 2}, headers=world.mom).json())


def test_wake_up_at_the_usual_limit_then_its_retry(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """The phone still shows the sleep running and the parent picks "at the automatic stop time":
    the app sends the limit as the tap time. That end is the app's guess, not a time anyone
    saw, so it is saved as an automatic stop (``auto_limit``) and gets "Was this right?"
    (#30, Yotam on PR #179). Its retry is refused (not sleeping) and the newest sleep ends at
    exactly that time, which the app takes as its own tap."""
    limit = at(DAY, 13)
    first = _stop(client, world, limit, at_limit=True)
    assert first["status"] == 200 and first["end_reason"] == "auto_limit"
    assert datetime.fromisoformat(str(first["end_at"])) == limit
    retry = _stop(client, world, limit, at_limit=True)
    assert retry == {"status": 409, "detail": "Baby is not sleeping"}
    [newest, _] = _newest(client, world)
    assert newest["id"] == overdue_nap
    assert datetime.fromisoformat(str(newest["end_at"])) == limit
    assert newest["end_reason"] == "auto_limit"
    row = _row(db_session_factory, overdue_nap)
    # Who chose it is kept, unlike a stop by the app itself; nothing to review yet.
    assert row.ended_by_id is not None and row.reviewed_at is None
    assert_stats_match_recompute(db_session_factory, world.baby_id)


@pytest.mark.parametrize(
    ("offset", "reason"),
    [
        (timedelta(0), "auto_limit"),
        (timedelta(milliseconds=999), "auto_limit"),  # the app's ISO time, to the millisecond
        (timedelta(seconds=-1), "button"),
        (timedelta(seconds=1), "button"),
        (-M, "button"),
        (M, "button"),
    ],
)
def test_only_a_wake_up_at_the_automatic_stop_time_counts_as_one(
    client: TestClient, world: World, overdue_nap: str, offset: timedelta, reason: str
) -> None:
    """The popup's choice is still checked against the limit on the server (#189): a time a
    second or more away from it is not the automatic stop time, so it is a plain button stop
    (e.g. the other parent edited the start while the popup was open)."""
    assert _stop(client, world, at(DAY, 13) + offset, at_limit=True)["end_reason"] == reason


def test_the_popups_old_limit_after_the_start_was_edited_is_a_button_stop(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], overdue_nap: str
) -> None:
    """Review of #214: the popup is open with the limit 13:00 when the other parent moves the
    start to 10:30 (limit now 13:30). The popup's tap then sends a time that is no longer the
    automatic stop time: a plain button stop at that time, not a 409 (the tap would be lost)."""
    edit = {"start_at": at(DAY, 10, 30).isoformat()}
    r = client.patch(f"{_base(world)}/{overdue_nap}", json=edit, headers=world.mom)
    assert r.status_code == 200, r.text
    stopped = _stop(client, world, at(DAY, 13), at_limit=True)
    assert stopped["status"] == 200 and stopped["end_reason"] == "button"
    assert _row(db_session_factory, overdue_nap).end_at == at(DAY, 13)
    assert_stats_match_recompute(db_session_factory, world.baby_id)


@pytest.mark.parametrize("offset", [timedelta(0), timedelta(milliseconds=400), -M])
def test_a_wake_up_without_the_popups_signal_is_a_button_stop(
    client: TestClient, world: World, overdue_nap: str, offset: timedelta
) -> None:
    """Only the popup's explicit ``at_limit`` makes an ``auto_limit`` end (#189). A live
    WAKE UP tapped within a second of the limit, or a wake-up time typed in "Woke up
    earlier…" that equals it, is a time the parent gave: button, and no "Was this right?"."""
    assert _stop(client, world, at(DAY, 13) + offset)["end_reason"] == "button"


def test_the_popups_signal_needs_a_time(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session], overdue_nap: str
) -> None:
    """``at_limit`` without ``at`` makes no sense (the popup always sends the limit): 422, and
    the sleep keeps running."""
    assert _stop(client, world, None, at_limit=True)["status"] == 422
    assert _row(db_session_factory, overdue_nap).end_at is None


def test_a_plain_wake_up_now_is_still_a_button_stop(
    client: TestClient, world: World, overdue_nap: str
) -> None:
    """No time sent ("End it now"): the tap time, never the limit."""
    assert _stop(client, world, None)["end_reason"] == "button"


def test_a_wake_up_never_replaces_an_automatic_stop(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """Yotam on PR #157: mom opened the app (stopped at the limit); dad's phone still showed
    it running and he taps WAKE UP (any time, "now" or at the limit): "not sleeping", and
    the automatic end stays. The app then offers to fix the end through the edit below."""
    client.get(f"{_base(world)}/status", headers=world.mom)
    for tap in (at(DAY, 14).replace(microsecond=250000), at(DAY, 12), None):
        assert _stop(client, world, tap) == {"status": 409, "detail": "Baby is not sleeping"}
    row = _row(db_session_factory, overdue_nap)
    assert (row.end_at, row.end_reason, row.ended_by_id) == (
        at(DAY, 13),
        EndReason.AUTO_LIMIT,
        None,
    )
    assert len(_newest(client, world)) == 2  # nothing added
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_a_wake_up_waiting_on_an_automatic_stop_never_replaces_it(
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """The same rule in a race (#159, item 1): mom's read is stopping the nap and holds its
    row lock when dad's WAKE UP arrives. The WAKE UP reads the open sleep under the same
    lock, so it waits, then finds nothing open: "not sleeping", and the automatic end stays.
    Without that lock, Postgres would let the WAKE UP's update through right after the
    automatic stop and overwrite it with the tap time. SQLite runs one writer at a time, so
    the race can't happen there and the test needs Postgres (TEST_DATABASE_URL)."""
    if db_session_factory.kw["bind"].dialect.name != "postgresql":
        pytest.skip("needs Postgres row locks (TEST_DATABASE_URL)")
    baby_id = uuid.UUID(world.baby_id)
    outcome: list[object] = []

    def wake_up() -> None:
        try:
            with db_session_factory() as s:
                baby = s.get(Baby, baby_id)
                dad = s.scalar(select(User).where(User.email == "dad@x.com"))
                assert baby is not None and dad is not None
                stop_sleep(s, baby, dad)
                outcome.append("stopped")
        except SleepError as e:
            outcome.append(str(e))
        except BaseException as e:  # reported below, not lost in the thread
            outcome.append(e)

    with db_session_factory() as auto:
        fresh = auto_stop._lock_open(auto, uuid.UUID(overdue_nap))  # the automatic stop's lock
        assert fresh is not None and fresh.end_at is None
        dads_tap = threading.Thread(target=wake_up)
        dads_tap.start()
        dads_tap.join(timeout=1)
        assert dads_tap.is_alive(), f"the WAKE UP should wait for the lock, got {outcome}"
        fresh.end_at, fresh.end_reason, fresh.ended_by_id = at(DAY, 13), EndReason.AUTO_LIMIT, None
        auto.commit()  # the automatic stop lands and lets go of the lock
    dads_tap.join(timeout=30)
    assert outcome == [NOT_SLEEPING]
    row = _row(db_session_factory, overdue_nap)
    assert (row.end_at, row.end_reason, row.ended_by_id) == (
        at(DAY, 13),
        EndReason.AUTO_LIMIT,
        None,
    )


def test_fixing_an_automatic_stop_is_the_normal_edit_with_its_checks(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """The app's "stopped automatically: when did the baby wake up?" Save: a PATCH of the
    end, refused before the start, in the future or overlapping, and then manual."""
    base = _base(world)
    client.get(f"{base}/status", headers=world.mom)
    url = f"{base}/{overdue_nap}"

    def patch(end: datetime) -> tuple[int, str]:
        r = client.patch(url, json={"end_at": end.isoformat()}, headers=world.dad)
        return r.status_code, str(r.json().get("detail", ""))

    assert patch(at(DAY, 9)) == (409, WAKE_BEFORE_START)  # the same words as Add (#112)
    assert patch(datetime.now(UTC) + H)[0] == 409
    r = client.post(
        base,
        json={"start_at": at(DAY, 15).isoformat(), "end_at": at(DAY, 16).isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 201
    assert patch(at(DAY, 15, 30)) == (409, "Overlaps an existing sleep entry")
    row = _row(db_session_factory, overdue_nap)
    assert (row.end_at, row.end_reason) == (at(DAY, 13), EndReason.AUTO_LIMIT)
    assert patch(at(DAY, 12, 40))[0] == 200
    row = _row(db_session_factory, overdue_nap)
    assert (row.end_at, row.end_reason) == (at(DAY, 12, 40), EndReason.MANUAL)
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def _stop_it_from_the_other_phone(factory: sessionmaker[Session], world: World) -> None:
    """The other parent's read stops the overdue nap at its limit (13:00) and commits."""
    with factory() as other:
        baby = other.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        assert close_overdue(other, baby) is not None


def test_an_edit_racing_an_automatic_stop_is_a_clean_409(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#159, item 4: mom's edit of the open nap's start has loaded the sleep (still open)
    when dad's phone stops it automatically at 13:00. Her new start, 13:30, is after that
    end. The edit reads the row again under its lock, so it sees the end and says so (409),
    instead of writing only the start and hitting the end > start CHECK (a 500 before).
    The message says the sleep has ended (the app then closes its sheet and says so), not a
    raw "Wake-up time must be after the sleep start" that every retry would get again."""
    from baby_sleep.routers import sleep as sleep_router

    real_get_owned = sleep_router._get_owned

    def loaded_then_stopped(db: Session, baby_id: uuid.UUID, sleep_id: uuid.UUID) -> SleepSession:
        loaded = real_get_owned(db, baby_id, sleep_id)
        assert loaded.end_at is None  # the edit's copy: still open
        _stop_it_from_the_other_phone(db_session_factory, world)
        return loaded

    monkeypatch.setattr(sleep_router, "_get_owned", loaded_then_stopped)
    r = client.patch(
        f"{_base(world)}/{overdue_nap}",
        json={"start_at": at(DAY, 13, 30).isoformat()},
        headers=world.mom,
    )
    assert (r.status_code, r.json()["detail"]) == (409, SLEEP_ENDED_MEANWHILE)
    row = _row(db_session_factory, overdue_nap)
    assert (row.start_at, row.end_at, row.end_reason) == (
        at(DAY, 10),
        at(DAY, 13),
        EndReason.AUTO_LIMIT,
    )
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_an_edit_of_a_sleep_already_ended_keeps_its_usual_checks(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """ "Ended meanwhile" is only for an edit made while the sleep looked open: an edit of a
    sleep that had already ended when it was loaded gets the usual message, and one that
    still fits is saved (#159)."""
    _stop_it_from_the_other_phone(db_session_factory, world)
    url = f"{_base(world)}/{overdue_nap}"
    r = client.patch(url, json={"start_at": at(DAY, 13, 30).isoformat()}, headers=world.mom)
    assert (r.status_code, r.json()["detail"]) == (409, WAKE_BEFORE_START)
    r = client.patch(url, json={"start_at": at(DAY, 10, 30).isoformat()}, headers=world.mom)
    assert r.status_code == 200, r.text
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_status_when_the_start_was_edited_during_the_automatic_stop(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rare branch of ``open_sleep_now`` (#159): the status read sees the nap overdue, but
    before it takes the row lock the other parent moves its start to 30 minutes ago. Under
    the lock it isn't overdue any more, so nothing is stopped, and the status reports it
    running with the stop time of its new start."""
    new_start = (datetime.now(UTC) - 30 * M).replace(microsecond=0)
    real_lock = auto_stop._lock_open

    def start_edited_first(db: Session, sleep_id: uuid.UUID) -> SleepSession | None:
        with db_session_factory() as other:
            row = other.get(SleepSession, sleep_id)
            assert row is not None
            row.start_at = new_start
            other.commit()
        return real_lock(db, sleep_id)

    monkeypatch.setattr(auto_stop, "_lock_open", start_edited_first)
    status = client.get(f"{_base(world)}/status", headers=world.mom).json()
    assert status["is_sleeping"] is True and status["current"]["id"] == overdue_nap
    assert datetime.fromisoformat(status["current"]["start_at"]) == new_start
    with db_session_factory() as s:
        baby = s.get(Baby, uuid.UUID(world.baby_id))
        row = s.get(SleepSession, uuid.UUID(overdue_nap))
        assert baby is not None and row is not None and row.end_at is None
        expected = auto_stop_at(s, baby, row)
    assert datetime.fromisoformat(status["auto_stop_at"]) == expected > datetime.now(UTC)


def test_an_edit_waiting_on_an_automatic_stop_is_a_clean_409(
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    """The same race with real row locks (#159, item 4): the automatic stop holds the lock
    when the edit arrives. The edit waits for it, then sees the automatic end and refuses
    (SleepError, a 409), and the automatic stop stays. Without the edit's own lock, its
    UPDATE would also wait, then write the new start under the automatic end and fail the
    CHECK. Postgres only (TEST_DATABASE_URL): SQLite runs one writer at a time."""
    if db_session_factory.kw["bind"].dialect.name != "postgresql":
        pytest.skip("needs Postgres row locks (TEST_DATABASE_URL)")
    outcome: list[object] = []

    def edit_start() -> None:
        try:
            with db_session_factory() as s:
                row = s.get(SleepSession, uuid.UUID(overdue_nap))
                assert row is not None and row.end_at is None
                update_session(s, row, at(DAY, 13, 30), None, None)
                outcome.append("saved")
        except SleepError as e:
            outcome.append(str(e))
        except BaseException as e:  # reported below, not lost in the thread
            outcome.append(e)

    with db_session_factory() as auto:
        fresh = auto_stop._lock_open(auto, uuid.UUID(overdue_nap))  # the automatic stop's lock
        assert fresh is not None and fresh.end_at is None
        moms_edit = threading.Thread(target=edit_start)
        moms_edit.start()
        moms_edit.join(timeout=1)
        assert moms_edit.is_alive(), f"the edit should wait for the lock, got {outcome}"
        fresh.end_at, fresh.end_reason, fresh.ended_by_id = at(DAY, 13), EndReason.AUTO_LIMIT, None
        auto.commit()  # the automatic stop lands and lets go of the lock
    moms_edit.join(timeout=30)
    assert outcome == [SLEEP_ENDED_MEANWHILE]
    row = _row(db_session_factory, overdue_nap)
    assert (row.start_at, row.end_at, row.end_reason) == (
        at(DAY, 10),
        at(DAY, 13),
        EndReason.AUTO_LIMIT,
    )


def test_wake_up_after_an_automatic_stop_needs_it_to_be_the_latest_sleep(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    client.get(f"{_base(world)}/status", headers=world.mom)  # stopped at 12:00
    r = client.post(
        _base(world),
        json={"start_at": at(DAY, 14).isoformat(), "end_at": at(DAY, 15).isoformat()},
        headers=world.mom,
    )
    assert r.status_code == 201
    assert _stop(client, world, None) == {"status": 409, "detail": "Baby is not sleeping"}
    assert _row(db_session_factory, overdue_nap).end_reason == EndReason.AUTO_LIMIT


def test_wake_up_never_reopens_a_sleep_that_ended_another_way(
    client: TestClient, world: World
) -> None:
    sid = _start(client, world, (datetime.now(UTC) - H).replace(microsecond=0))
    assert _stop(client, world, None)["status"] == 200
    assert _stop(client, world, None) == {"status": 409, "detail": "Baby is not sleeping"}
    assert _newest(client, world)[0]["id"] == sid


# ---------- end_reason on every path ----------


def test_end_reason_on_every_path(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    base = _base(world)
    now = datetime.now(UTC).replace(microsecond=0)

    def reason(sid: str) -> EndReason | None:
        return _row(db_session_factory, sid).end_reason

    # Typed in: manual.
    r = client.post(
        base,
        json={"start_at": (now - 9 * H).isoformat(), "end_at": (now - 8 * H).isoformat()},
        headers=world.mom,
    )
    manual = r.json()["id"]
    assert r.json()["end_reason"] == "manual" and reason(manual) == EndReason.MANUAL

    # SLEEP: none yet; WAKE UP: button.
    sid = _start(client, world, now - 2 * H)
    assert reason(sid) is None
    assert _stop(client, world, now - H)["end_reason"] == "button"

    # Editing only the note or the start keeps it; a new end time makes it manual.
    assert client.patch(f"{base}/{sid}", json={"notes": "n"}, headers=world.mom).status_code == 200
    r = client.patch(
        f"{base}/{sid}", json={"start_at": (now - 2 * H - 5 * M).isoformat()}, headers=world.mom
    )
    assert r.json()["end_reason"] == "button"
    # The edit sheet sends the end too, unchanged: still button.
    same_end = (now - H).isoformat()
    r = client.patch(f"{base}/{sid}", json={"end_at": same_end}, headers=world.mom)
    assert r.json()["end_reason"] == "button"
    r = client.patch(
        f"{base}/{sid}", json={"end_at": (now - 50 * M).isoformat()}, headers=world.mom
    )
    assert r.json()["end_reason"] == "manual"

    # Reopen (#117) clears it; WAKE UP sets it again.
    r = client.post(f"{base}/{sid}/reopen", headers=world.mom)
    assert r.status_code == 200 and r.json()["end_reason"] is None and reason(sid) is None
    assert _stop(client, world, now - 40 * M)["end_reason"] == "button"

    # Ending an open sleep by typing an end in the edit sheet: manual.
    open_id = _start(client, world, now - 10 * M)
    r = client.patch(f"{base}/{open_id}", json={"end_at": (now - M).isoformat()}, headers=world.mom)
    assert r.json()["end_reason"] == "manual"


def test_editing_the_end_of_an_automatic_stop_makes_it_manual(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
) -> None:
    base = _base(world)
    client.get(f"{base}/status", headers=world.mom)
    r = client.patch(f"{base}/{overdue_nap}", json={"notes": "checked"}, headers=world.mom)
    assert r.json()["end_reason"] == "auto_limit"  # a note alone keeps it
    r = client.patch(
        f"{base}/{overdue_nap}", json={"end_at": at(DAY, 11, 15).isoformat()}, headers=world.mom
    )
    assert r.json()["end_reason"] == "manual"
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_rows_written_directly_get_a_reason_from_the_default(db: Session) -> None:
    """Synthetic data (devtools, the chatbot scenarios) inserts finished rows itself: they
    are "manual", and an open one has none, so the check constraint holds."""
    baby = _baby(db, None)
    done = _sleep(db, baby, at(DAY, 10), at(DAY, 11))
    still = _sleep(db, baby, at(DAY, 13))
    db.commit()
    rows = {r.id: r.end_reason for r in db.scalars(select(SleepSession))}
    assert rows == {done.id: EndReason.MANUAL, still.id: None}


@pytest.mark.parametrize("broken", ["finished_without_reason", "open_with_reason"])
def test_database_refuses_an_end_without_a_reason_and_a_reason_without_an_end(
    db: Session, broken: str
) -> None:
    """#158: the CHECK ``ck_sleep_sessions_end_reason_iff_ended`` holds the rule every
    writer already keeps (finished <=> has a reason), even if the app's code is bypassed."""
    baby = _baby(db, None)
    if broken == "finished_without_reason":
        s = _sleep(db, baby, at(DAY, 10), at(DAY, 11))
        s.end_reason = None
    else:
        s = _sleep(db, baby, at(DAY, 13))
        s.end_reason = EndReason.BUTTON
    with pytest.raises(IntegrityError, match="end_reason_iff_ended"):
        db.flush()


def test_database_accepts_every_kind_of_end_and_an_open_sleep(db: Session) -> None:
    """The check's allowed side: an open sleep with no reason, and a finished one with each
    reason (auto_limit included)."""
    baby = _baby(db, None)
    _sleep(db, baby, at(DAY, 20))  # open, no reason
    for i, reason in enumerate(EndReason):
        s = _sleep(db, baby, at(DAY, 1 + 2 * i), at(DAY, 2 + 2 * i))
        s.end_reason = reason
    db.commit()
    assert {r.end_reason for r in db.scalars(select(SleepSession))} == {None, *EndReason}


# ---------- reopen past the automatic stop time (QA and review, round 1) ----------


def test_a_finished_sleep_gets_the_stop_time_it_would_have_if_open(db: Session) -> None:
    baby = _baby(db, born_months_before(DAY, 9))
    s = _sleep(db, baby, at(DAY, 10), at(DAY, 10, 30))
    assert auto_stop_at(db, baby, s) == at(DAY, 13)
    assert s.end_at == at(DAY, 10, 30)  # the sleep itself is untouched


@pytest.mark.parametrize("ended", ["auto_limit", "manual", "button"])
def test_reopen_past_the_automatic_stop_time_is_refused(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    ended: str,
) -> None:
    """Reopened, it would be stopped again by the next read (and a typed or WAKE UP end
    replaced by the limit), so the server refuses and nothing changes; the parent edits the
    end instead."""
    base = _base(world)
    if ended == "auto_limit":
        client.get(f"{base}/status", headers=world.mom)
    elif ended == "manual":
        r = client.patch(
            f"{base}/{overdue_nap}", json={"end_at": at(DAY, 11).isoformat()}, headers=world.mom
        )
        assert r.status_code == 200
    else:
        assert _stop(client, world, at(DAY, 11))["status"] == 200
    before = _row(db_session_factory, overdue_nap)
    r = client.post(f"{base}/{overdue_nap}/reopen", headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == (
        "This sleep is past its automatic stop time; edit its end time instead"
    )
    after = _row(db_session_factory, overdue_nap)
    assert (after.end_at, after.end_reason) == (before.end_at, before.end_reason)
    assert after.end_reason == EndReason(ended)
    client.get(base, headers=world.mom)  # a read changes nothing either
    assert _row(db_session_factory, overdue_nap).end_at == before.end_at
    # Editing the end works, as the message says.
    r = client.patch(
        f"{base}/{overdue_nap}", json={"end_at": at(DAY, 11, 45).isoformat()}, headers=world.mom
    )
    assert r.status_code == 200 and r.json()["end_reason"] == "manual"


def test_reopen_within_the_automatic_stop_time_still_works(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    _set_birth(db_session_factory, world, 9)
    start = (datetime.now(UTC) - 50 * M).replace(microsecond=0)
    sid = _start(client, world, start)
    assert _stop(client, world, start + 20 * M)["status"] == 200
    r = client.post(f"{_base(world)}/{sid}/reopen", headers=world.mom)
    assert r.status_code == 200 and r.json()["end_at"] is None
    status = client.get(f"{_base(world)}/status", headers=world.mom).json()
    assert status["is_sleeping"] is True and status["current"]["id"] == sid


# ---------- a forgotten resettle through the API ----------


def test_a_forgotten_resettle_stops_at_the_cap_and_can_be_fixed(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A 05:30 resettle (night) is stopped at 09:00, not 18:30; the parent fixes it to
    06:30. The stats match recompute-stats after each step."""
    _set_birth(db_session_factory, world, 9)
    base = _base(world)
    r = client.post(
        base,
        json={
            "start_at": at(DAY - timedelta(days=1), 19).isoformat(),
            "end_at": at(DAY, 4, 50).isoformat(),
        },
        headers=world.mom,
    )
    assert r.status_code == 201
    sid = _start(client, world, at(DAY, 5, 30))
    client.get(f"{base}/status", headers=world.mom)
    row = _row(db_session_factory, sid)
    assert (row.end_at, row.end_reason) == (at(DAY, 9), EndReason.AUTO_LIMIT)
    assert_stats_match_recompute(db_session_factory, world.baby_id)
    r = client.patch(
        f"{base}/{sid}", json={"end_at": at(DAY, 6, 30).isoformat()}, headers=world.mom
    )
    assert r.status_code == 200 and r.json()["end_reason"] == "manual"
    assert_stats_match_recompute(db_session_factory, world.baby_id)


def test_conditional_update_skips_a_sleep_whose_start_was_edited_meanwhile(
    world: World,
    db_session_factory: sessionmaker[Session],
    overdue_nap: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other parent fixed the start of the open sleep meanwhile (it now starts later, so
    it isn't overdue at the old limit): an out-of-date copy must not end it at the old
    limit. Only the ``start_at`` guard of the conditional update stops it."""
    with db_session_factory() as s:
        stale = s.get(SleepSession, uuid.UUID(overdue_nap))
        assert stale is not None
        s.expunge(stale)
    new_start = (datetime.now(UTC) - 30 * M).replace(microsecond=0)
    with db_session_factory() as s:
        row = s.get(SleepSession, uuid.UUID(overdue_nap))
        assert row is not None
        row.start_at = new_start  # still open
        s.commit()
    rebuilds: list[int] = []
    monkeypatch.setattr(auto_stop, "_lock_open", lambda db, sid: db.merge(stale, load=False))
    monkeypatch.setattr(auto_stop, "refresh_for_change", lambda *a: rebuilds.append(1))
    monkeypatch.setattr(auto_stop, "get_open_session", lambda db, bid: stale)
    with db_session_factory() as s:
        baby = s.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        assert close_overdue(s, baby) is None
    assert rebuilds == []
    row = _row(db_session_factory, overdue_nap)
    assert row.end_at is None and row.start_at == new_start
