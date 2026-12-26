"""``end_of_local_day``: the last second of a date on a baby's clock, as UTC (#183).

The CLI's ``add-member --until`` uses it for a consultant's last day. The clock changes
are the days where a fixed UTC offset would be an hour off. Israel moves to summer time
on the Friday before the last Sunday of March and back on the last Sunday of October.
"""

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest

from baby_sleep.timezones import end_of_local_day, local_date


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
        # Clock changes near midnight (QA on #464). These use past (2025) dates: the tz
        # database's rules for future years are predictions, and Chile and Greenland have
        # changed theirs recently, so a tzdata update could move a future date (review on
        # #464). Nuuk jumps 23:00 -> 00:00: the day's last second is 22:59:59 at UTC-2.
        (date(2025, 3, 29), "America/Nuuk", datetime(2025, 3, 30, 0, 59, 59, tzinfo=UTC)),
        # Nuuk goes back 00:00 -> 23:00: the hour 23:00-23:59 comes twice; the day ends
        # after the second one (UTC-2).
        (date(2025, 10, 25), "America/Nuuk", datetime(2025, 10, 26, 1, 59, 59, tzinfo=UTC)),
        # Santiago goes back at midnight (24:00 -> 23:00): the day ends at UTC-4.
        (date(2025, 4, 5), "America/Santiago", datetime(2025, 4, 6, 3, 59, 59, tzinfo=UTC)),
        # Santiago jumps at midnight (00:00 -> 01:00): the day still ends at 23:59:59 UTC-4.
        (date(2025, 9, 6), "America/Santiago", datetime(2025, 9, 7, 3, 59, 59, tzinfo=UTC)),
        # Beirut jumps at midnight (00:00 -> 01:00): 23:59:59 at UTC+2.
        (date(2025, 3, 29), "Asia/Beirut", datetime(2025, 3, 29, 21, 59, 59, tzinfo=UTC)),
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


@pytest.mark.parametrize("tz", ["Asia/Jerusalem", "America/New_York", "Etc/UTC"])
def test_the_last_date_python_can_hold_is_refused_with_a_value_error(tz: str) -> None:
    """9999-12-31 has no "next midnight" in Python (QA on #464): a clear ValueError, which
    the CLI shows as its usual "Invalid value", rather than an OverflowError traceback."""
    with pytest.raises(ValueError, match="too far"):
        end_of_local_day(date(9999, 12, 31), tz)


def test_local_date_is_the_date_on_the_babys_clock() -> None:
    moment = datetime(2027, 2, 1, 4, 59, 59, tzinfo=UTC)
    assert local_date(moment, "America/New_York") == date(2027, 1, 31)
    assert local_date(moment, "Asia/Jerusalem") == date(2027, 2, 1)


def test_local_date_of_a_time_at_the_end_of_pythons_range_falls_back_to_utc() -> None:
    """An end stored by the old CLI for ``--until 9999-12-31`` (23:59 UTC) is past the
    last date Python can hold on an Israeli clock; ``list`` must still print it."""
    moment = datetime(9999, 12, 31, 23, 59, tzinfo=UTC)
    assert local_date(moment, "Asia/Jerusalem") == date(9999, 12, 31)
