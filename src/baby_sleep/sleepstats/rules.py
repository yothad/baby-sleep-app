"""Day/night rules: every number that decides what counts as night, nap or waking.

These are modelling decisions, not facts. Each one is explained (with alternatives) in
docs/SLEEP_METRICS.md. After changing a value, rebuild the table:

    uv run baby-sleep recompute-stats
"""

from datetime import time

from pydantic import Field

from baby_sleep.planning.contracts import Contract


class DayNightRules(Contract):
    """Night = a fixed clock-time window, 19:00-07:00 in the baby's time zone.

    Decided by Yotam on 5 Dec 2026 (issue #10), replacing the adaptive night detection.
    Per-baby windows come later (#24).
    """

    # Rule 1: any sleep that touches [night_start, night_end) counts entirely as night.
    night_start: time = time(19, 0)
    # Also the sleep-day cut: a sleep starting before 07:00 belongs to the previous
    # evening's night (rule 4), and day D's naps are the sleeps between 07:00 and 19:00.
    night_end: time = time(7, 0)
    # Rule 3: a sleep that starts between 17:00 and 19:00 is night only if it lasts past
    # this time...
    catnap_night_if_ends_after: time = time(19, 30)
    # ...or the night's next sleep starts within this many minutes of it ending, even when
    # the catnap ends before 19:00 (Yotam, 6 Dec). Otherwise it is the day's last nap.
    catnap_link_gap_min: int = Field(default=30, ge=0)
    # Rule 5: a sleep starting before this time is a nap, even if it runs past 19:00.
    nap_if_starts_before: time = time(17, 0)
    # Rule 7: a night whose last sleep ends before this time (next morning) is flagged
    # ``unusual``, a stored column (e.g. asleep 19:00-23:00, then awake until morning).
    # Waking for the day between this time and 07:00 is ordinary early waking, not an
    # unusual night.
    unusual_if_night_ends_before: time = time(4, 0)


RULES = DayNightRules()

# Windows (days) summarised for the chatbot and the dashboard. Each ends with the last
# completed night. 1-3 day windows are shown day by day; longer ones as medians/means.
WINDOWS: tuple[int, ...] = (1, 2, 3, 7, 14, 30)
PER_DAY_MAX_WINDOW = 3
# How far back (sleep days before today) to look for the last completed night. Older than
# this, there's nothing recent to summarise and there are no windows. The same for any
# windows asked for, so asking only for the 7-day window doesn't change it (#59).
LAST_NIGHT_SEARCH_DAYS = max(WINDOWS) + 3
