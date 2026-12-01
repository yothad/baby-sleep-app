"""Day/night rules: every number that decides what counts as night, nap or waking.

These are modelling decisions, not facts. Each one is explained (with alternatives) in
docs/SLEEP_METRICS.md. After changing a value, rebuild the table:

    uv run baby-sleep recompute-stats
"""

from datetime import time

from pydantic import Field

from baby_sleep.planning.contracts import Contract


class DayNightRules(Contract):
    # A night can only START at or after this clock time (or after midnight, before
    # ``day_boundary``). Sleeps starting earlier in the day are naps.
    night_earliest_start: time = time(17, 0)
    # The "sleep day" changes here: a sleep starting at 02:00 belongs to the previous
    # evening's night. Also used as "morning has started".
    day_boundary: time = time(4, 0)
    # An evening sleep starts the night if it lasts at least this long...
    min_first_night_sleep_min: int = Field(default=120, ge=0)
    # ...or if the next sleep starts within this many minutes of it ending.
    max_link_gap_min: int = Field(default=90, ge=0)
    # Before morning, the baby may be awake up to this long and it still counts as one
    # night (a long gap = one long waking, not a new night).
    max_night_awake_gap_min: int = Field(default=180, ge=0)
    # After morning has started, the night ends at the first wake that is followed by at
    # least this many minutes awake. Shorter gaps are early-morning wakings.
    min_morning_awake_min: int = Field(default=60, ge=0)


RULES = DayNightRules()

# Windows (days) summarised for the chatbot and the dashboard. Each ends with the last
# completed night. 1-3 day windows are shown day by day; longer ones as medians/means.
WINDOWS: tuple[int, ...] = (1, 2, 3, 7, 14, 30)
PER_DAY_MAX_WINDOW = 3
