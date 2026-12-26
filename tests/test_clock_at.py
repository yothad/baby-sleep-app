"""The ``clock_at`` test fixture (#202): it moves every clock the app reads, and keeps it
ticking, so tests that log sleeps "hours ago" can run at a fixed time of day."""

import time
from datetime import UTC, datetime, timedelta
from types import ModuleType

from baby_sleep import clock
from baby_sleep.models import utcnow
from baby_sleep.routers.stats import get_now
from baby_sleep.services import export, sleep, sleep_import
from tests.conftest import ClockAt, today_at


def _app_datetime(module: ModuleType) -> type[datetime]:
    """The ``datetime`` class an app module uses right now (the moved one while ``clock_at``
    runs). Read from the module's own names: it imports ``datetime`` for itself, not to share."""
    moved: type[datetime] = vars(module)["datetime"]
    return moved


def test_every_app_clock_reads_the_moment(clock_at: ClockAt) -> None:
    moment = today_at(14)
    clock_at(moment)
    for read in (clock.server_now, sleep._now, utcnow, get_now):
        assert abs(read() - moment) < timedelta(seconds=5)


def test_the_clock_keeps_ticking_and_can_move_again(clock_at: ClockAt) -> None:
    clock_at(today_at(14))
    first = sleep._now()
    # The app's clock has whole milliseconds (#192): two reads in the same millisecond
    # are equal, so wait a little between them.
    time.sleep(0.005)
    assert sleep._now() > first
    clock_at(today_at(6, 55))
    assert abs(sleep._now() - today_at(6, 55)) < timedelta(seconds=5)


def test_naive_now_is_local_wall_time(clock_at: ClockAt) -> None:
    """``datetime.now()`` with no zone still means the server's local time, as before."""
    moment = today_at(14)
    clock_at(moment)
    naive = _app_datetime(sleep).now()
    assert naive.tzinfo is None
    assert abs(naive.astimezone(UTC) - moment) < timedelta(seconds=5)


def test_tests_keep_the_real_clock(clock_at: ClockAt) -> None:
    """Only the app moves: the test's own ``datetime`` (and token signing) stay real."""
    clock_at(datetime.now(UTC) - timedelta(days=3))
    assert abs(datetime.now(UTC) - sleep._now() - timedelta(days=3)) < timedelta(seconds=5)


def test_ordinary_datetimes_still_count_as_datetimes(clock_at: ClockAt) -> None:
    """Review on #205: the app's ``isinstance(x, datetime)`` checks (the CSV export, the
    upload) see a real ``datetime`` as one while the clock is moved, and give the same
    answer as without the fixture."""
    cell = datetime(2026, 11, 1, 7, 0)
    before = export._csv_cell(cell)
    clock_at(today_at(14))
    export_datetime = _app_datetime(export)
    assert export_datetime is not datetime  # the module's clock is the moved one
    assert isinstance(cell, export_datetime)
    assert issubclass(datetime, export_datetime)
    assert isinstance(export_datetime.now(UTC), export_datetime)
    assert export._csv_cell(cell) == before == "2026-11-01 07:00"
    assert sleep_import._cell_text(cell) == "2026-11-01 07:00"
