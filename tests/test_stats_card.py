"""Stats API additions for the main-screen card (#32): ``centers`` and ``today``.

``centers`` gives the mean *and* the median of the card's numbers over the window's
complete days, so the screen can switch between them. ``today`` is the current sleep day
so far (naps from ``sleep_daily_stats``) plus the current wake window.

As in ``test_stats_api.py``, expected values are computed in the test from ``sleepstats``
output (``window_summaries``, ``load_daily``, ``sleep_day_of``), never hard-coded sleep
numbers, so these tests stay valid when the night definition changes (#10). The hand-made
baby below sleeps 19:30-06:00 with naps at 09:00 and 13:00: night and nap under any
sensible rule set, so a few simple facts (one nap by 10:30, the night ending 06:00 is not
over at 06:10) can be checked directly.
"""

import statistics
import uuid
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.chateval.scenarios import NOW
from baby_sleep.models import Baby, SleepSession, SleepSource
from baby_sleep.routers.stats import get_now
from baby_sleep.sleepstats.daily import DailyStats, sleep_day_of
from baby_sleep.sleepstats.store import load_daily, recompute_all, window_summaries
from baby_sleep.sleepstats.windows import BEDTIME_CUT, MORNING_CUT, median_time
from tests.conftest import World
from tests.test_stats_api import _get, _load_scenario

TZ = ZoneInfo("Asia/Jerusalem")
DAY_X = date(2026, 12, 3)  # "today" for the hand-made baby


def _at(d: date, hh: int, mm: int = 0) -> datetime:
    """Local clock time on day ``d`` (Israel), as UTC."""
    return datetime.combine(d, time(hh, mm), tzinfo=TZ).astimezone(UTC)


def _pin(client: TestClient, now: datetime) -> None:
    client.app.dependency_overrides[get_now] = lambda: now  # type: ignore[attr-defined]


def _sleep(baby_id: uuid.UUID, start: datetime, end: datetime | None) -> SleepSession:
    return SleepSession(baby_id=baby_id, start_at=start, end_at=end, source=SleepSource.MANUAL)


def _make_regular_baby(
    world: World,
    db_session_factory: sessionmaker[Session],
    *,
    days: int = 10,
    morning_naps_today: bool = True,
    open_sleep_at: datetime | None = None,
) -> None:
    """Nights 19:30-06:00 for ``days`` nights ending the morning of DAY_X, naps
    09:00-10:00 and 13:00-14:30 on the days in between, and on DAY_X the 09:00 nap only."""
    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.timezone = str(TZ)
        first = DAY_X - timedelta(days=days)
        for i in range(days):
            d = first + timedelta(days=i)
            db.add(_sleep(baby.id, _at(d, 19, 30), _at(d + timedelta(days=1), 6)))
            if i > 0:
                db.add(_sleep(baby.id, _at(d, 9), _at(d, 10)))
                db.add(_sleep(baby.id, _at(d, 13), _at(d, 14, 30)))
        if morning_naps_today:
            db.add(_sleep(baby.id, _at(DAY_X, 9), _at(DAY_X, 10)))
        if open_sleep_at is not None:
            db.add(_sleep(baby.id, open_sleep_at, None))
        db.flush()
        recompute_all(db, baby)
        db.commit()


def _expected_today(now: datetime) -> date:
    """The current sleep day, by sleepstats' own rule."""
    return sleep_day_of(now.astimezone(TZ))


# ---------- centers: mean and median over the window's complete days ----------


def _circle_mean(times: list[time], cut: time) -> time | None:
    """Mean clock time on the same circle sleepstats uses for medians (SLEEP_METRICS §7)."""
    if not times:
        return None
    c = cut.hour * 60 + cut.minute
    m = round(statistics.mean((t.hour * 60 + t.minute - c) % 1440 for t in times))
    total = (m + c) % 1440
    return time(total // 60, total % 60)


def _expected_centers(rows: list[DailyStats]) -> dict[str, Any]:
    done = [r for r in rows if r.complete]

    def ints(attr: str) -> list[int]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    def times(attr: str) -> list[time]:
        return [v for r in done if (v := getattr(r, attr)) is not None]

    def mean(v: list[int]) -> int | None:
        return round(statistics.mean(v)) if v else None

    def median(v: list[int]) -> int | None:
        return round(statistics.median(v)) if v else None

    def mean1(v: list[int]) -> float | None:
        return round(statistics.mean(v), 1) if v else None

    def median1(v: list[int]) -> float | None:
        return round(statistics.median(v), 1) if v else None

    def iso(t: time | None) -> str | None:
        return t.isoformat() if t else None

    naps = [r.naps_count for r in done]
    nap_total = [r.nap_min_total for r in done]
    return {
        "bedtime": {
            "mean": iso(_circle_mean(times("bedtime"), BEDTIME_CUT)),
            "median": iso(median_time(times("bedtime"), BEDTIME_CUT)),
        },
        "wake_time": {
            "mean": iso(_circle_mean(times("wake_time"), MORNING_CUT)),
            "median": iso(median_time(times("wake_time"), MORNING_CUT)),
        },
        "night_sleep_min": {
            "mean": mean(ints("night_sleep_min")),
            "median": median(ints("night_sleep_min")),
        },
        "night_wakings": {
            "mean": mean1(ints("night_wakings")),
            "median": median1(ints("night_wakings")),
        },
        "longest_stretch_min": {
            "mean": mean(ints("longest_stretch_min")),
            "median": median(ints("longest_stretch_min")),
        },
        "naps_count": {"mean": mean1(naps), "median": median1(naps)},
        "nap_min_total": {"mean": mean(nap_total), "median": median(nap_total)},
        # Night + naps, for the trends screen's sleep-per-day chart (#33).
        "total_sleep_min": {
            "mean": mean(ints("total_sleep_min")),
            "median": median(ints("total_sleep_min")),
        },
    }


@pytest.mark.parametrize("days", [7, 14, 30])
def test_centers_are_mean_and_median_of_the_complete_days(
    client, world, db_session_factory, scenarios, days
):
    _load_scenario("normal14", scenarios, world, db_session_factory)
    _pin(client, NOW)
    body = _get(client, world, days).json()

    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        summary = next(w for w in window_summaries(db, baby, NOW) if w.days == days)
        rows = load_daily(db, baby.id, summary.start, summary.end)

    assert body["centers"] == _expected_centers(rows)


def test_centers_agree_with_the_summary(client, world, db_session_factory, scenarios):
    """Where the summary already has a number, ``centers`` repeats it exactly."""
    _load_scenario("normal14", scenarios, world, db_session_factory)
    _pin(client, NOW)
    body = _get(client, world, 7).json()
    s, c = body["summary"], body["centers"]
    assert c["bedtime"]["median"] == s["bedtime_median"]
    assert c["wake_time"]["median"] == s["wake_median"]
    assert c["night_sleep_min"]["mean"] == s["night_sleep_mean_min"]
    assert c["night_wakings"]["mean"] == s["wakings_mean"]
    assert c["longest_stretch_min"]["median"] == s["longest_stretch_median_min"]
    assert c["naps_count"]["mean"] == s["naps_mean"]
    assert c["nap_min_total"]["mean"] == s["nap_total_mean_min"]
    assert c["total_sleep_min"]["mean"] == s["total_sleep_mean_min"]  # #33


def test_centers_null_without_a_summary(client, world):
    _pin(client, NOW)
    assert _get(client, world, 7).json()["centers"] is None


# ---------- today: the current sleep day so far ----------


def test_today_after_the_night_is_over(client, world, db_session_factory):
    """10:30, one nap 09:00-10:00 done: last night is over, awake for 30 minutes."""
    _make_regular_baby(world, db_session_factory)
    now = _at(DAY_X, 10, 30)
    _pin(client, now)
    body = _get(client, world, 7).json()
    today = body["today"]

    expected_day = _expected_today(now)
    with db_session_factory() as db:
        [row] = load_daily(db, uuid.UUID(world.baby_id), expected_day, expected_day)
    assert today["date"] == expected_day.isoformat() == DAY_X.isoformat()
    assert today["day"] == row.model_dump(mode="json")
    assert today["day"]["naps_count"] == 1
    assert today["night_pending"] is False
    assert today["awake_since"] == _at(DAY_X, 10).isoformat().replace("+00:00", "Z")
    assert today["current_wake_window_min"] == 30
    # The window ends with the night that just finished.
    assert body["summary"]["end"] == (DAY_X - timedelta(days=1)).isoformat()


def test_today_before_the_night_is_over(client, world, db_session_factory):
    """06:10, ten minutes after the 06:00 wake: the night isn't over yet, so the card
    still shows the night before (with ``night_pending``) and there's no wake window."""
    _make_regular_baby(world, db_session_factory, morning_naps_today=False)
    now = _at(DAY_X, 6, 10)
    _pin(client, now)
    body = _get(client, world, 7).json()
    today = body["today"]

    with db_session_factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        expected_end = next(w for w in window_summaries(db, baby, now) if w.days == 7).end
    assert (
        body["summary"]["end"]
        == expected_end.isoformat()
        == (DAY_X - timedelta(days=2)).isoformat()
    )
    assert today["night_pending"] is True
    assert today["awake_since"] is None
    assert today["current_wake_window_min"] is None
    assert today["date"] == _expected_today(now).isoformat()


def test_no_wake_window_while_asleep(client, world, db_session_factory):
    _make_regular_baby(world, db_session_factory, open_sleep_at=_at(DAY_X, 12, 45))
    _pin(client, _at(DAY_X, 13))
    today = _get(client, world, 7).json()["today"]
    assert today["awake_since"] is None
    assert today["current_wake_window_min"] is None
    assert today["day"]["naps_count"] == 1  # the open sleep isn't counted until it ends
    assert today["night_pending"] is False


def test_no_wake_window_when_the_log_is_stale(client, world, db_session_factory):
    """Last log days ago: no 'awake for 70 hours'; today has no row."""
    _make_regular_baby(world, db_session_factory)
    now = _at(DAY_X + timedelta(days=3), 10)
    _pin(client, now)
    today = _get(client, world, 7).json()["today"]
    assert today["day"] is None
    assert today["awake_since"] is None
    assert today["current_wake_window_min"] is None
    assert today["night_pending"] is False


def test_today_for_an_empty_baby(client, world):
    now = _at(DAY_X, 10)
    _pin(client, now)
    body = _get(client, world, 7).json()
    assert body["today"] == {
        "date": _expected_today(now).isoformat(),
        "day": None,
        "night_pending": False,
        "awake_since": None,
        "current_wake_window_min": None,
    }


def test_consultant_sees_today_too(client, world, db_session_factory):
    _make_regular_baby(world, db_session_factory)
    _pin(client, _at(DAY_X, 10, 30))
    mom = _get(client, world, 7).json()
    consultant = _get(client, world, 7, "consultant").json()
    assert consultant == mom
