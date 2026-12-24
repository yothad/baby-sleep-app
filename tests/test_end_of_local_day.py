"""``end_of_local_day``: the last second of a date on a baby's clock, as UTC (#183).

The CLI's ``add-member --until`` uses it for a consultant's last day. The clock changes
are the days where a fixed UTC offset would be an hour off. Israel moves to summer time
on the Friday before the last Sunday of March and back on the last Sunday of October.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from baby_sleep.timezones import end_of_local_day


@pytest.mark.parametrize(
    ("day", "tz", "expected_utc"),
    [
        # Israel, winter (UTC+2).
        (date(2027, 1, 31), "Asia/Jerusalem", datetime(2027, 1, 31, 21, 59, 59, tzinfo=UTC)),
        # Israel, summer (UTC+3).
        (date(2027, 7, 15), "Asia/Jerusalem", datetime(2027, 7, 15, 20, 59, 59, tzinfo=UTC)),
        # Israel, the day summer time starts (02:00 -> 03:00): the evening is already UTC+3.
        (date(2027, 3, 26), "Asia/Jerusalem", datetime(2027, 3, 26, 20, 59, 59, tzinfo=UTC)),
        # Israel, the day summer time ends (02:00 -> 01:00): the evening is back to UTC+2.
        (date(2027, 10, 31), "Asia/Jerusalem", datetime(2027, 10, 31, 21, 59, 59, tzinfo=UTC)),
        # Behind UTC (New York, winter UTC-5): the last second falls on the next UTC date.
        (date(2027, 1, 31), "America/New_York", datetime(2027, 2, 1, 4, 59, 59, tzinfo=UTC)),
        # UTC itself.
        (date(2027, 1, 31), "Etc/UTC", datetime(2027, 1, 31, 23, 59, 59, tzinfo=UTC)),
    ],
)
def test_end_of_local_day(day: date, tz: str, expected_utc: datetime) -> None:
    got = end_of_local_day(day, tz)
    assert got == expected_utc
    assert got.tzinfo is UTC  # stored as UTC, like every time in the database


def test_the_clock_change_days_are_really_the_days_tested() -> None:
    """Guard on the test data: the two Israeli dates above are the clock-change days in the
    installed tz database (the day before and after have different offsets)."""
    il = ZoneInfo("Asia/Jerusalem")

    def offset(d: date, hour: int) -> object:
        return datetime(d.year, d.month, d.day, hour, tzinfo=il).utcoffset()

    assert offset(date(2027, 3, 26), 1) != offset(date(2027, 3, 26), 4)
    assert offset(date(2027, 10, 31), 0) != offset(date(2027, 10, 31), 3)
