"""The ``clock_at`` test fixture (#202): it moves every clock the app reads, and keeps it
ticking, so tests that log sleeps "hours ago" can run at a fixed time of day."""

from datetime import UTC, datetime, timedelta

from baby_sleep.models import utcnow
from baby_sleep.routers.stats import get_now
from baby_sleep.services import auto_stop, sleep
from tests.conftest import ClockAt, today_at


def test_every_app_clock_reads_the_moment(clock_at: ClockAt) -> None:
    moment = today_at(14)
    clock_at(moment)
    for read in (sleep._now, utcnow, get_now, lambda: auto_stop.datetime.now(UTC)):
        assert abs(read() - moment) < timedelta(seconds=5)


def test_the_clock_keeps_ticking_and_can_move_again(clock_at: ClockAt) -> None:
    clock_at(today_at(14))
    first, second = sleep._now(), sleep._now()
    assert second > first
    clock_at(today_at(6, 55))
    assert abs(sleep._now() - today_at(6, 55)) < timedelta(seconds=5)


def test_naive_now_is_local_wall_time(clock_at: ClockAt) -> None:
    """``datetime.now()`` with no zone still means the server's local time, as before."""
    moment = today_at(14)
    clock_at(moment)
    naive = sleep.datetime.now()
    assert naive.tzinfo is None
    assert abs(naive.astimezone(UTC) - moment) < timedelta(seconds=5)


def test_tests_keep_the_real_clock(clock_at: ClockAt) -> None:
    """Only the app moves: the test's own ``datetime`` (and token signing) stay real."""
    clock_at(datetime.now(UTC) - timedelta(days=3))
    assert abs(datetime.now(UTC) - sleep._now() - timedelta(days=3)) < timedelta(seconds=5)
