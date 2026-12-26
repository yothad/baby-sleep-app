"""Day/night rules: every number that decides what counts as night, nap or waking, and
the thresholds for "about the same" in the week comparison (#34).

These are modelling decisions, not facts. Each one is explained (with alternatives) in
docs/SLEEP_METRICS.md. The rules are here; their default numbers live in ``tuning.py``
(#152), with Yotam's other tunable values. After changing a value, rebuild the table:

    uv run baby-sleep recompute-stats
"""

from datetime import time

from pydantic import Field

from baby_sleep import tuning
from baby_sleep.planning.contracts import Contract

# Imported under their old names, so ``from baby_sleep.sleepstats.rules import WINDOWS``
# keeps working. Defined (with what is safe to change) in tuning.py.
from baby_sleep.tuning import PER_DAY_MAX_WINDOW as PER_DAY_MAX_WINDOW
from baby_sleep.tuning import WINDOWS as WINDOWS


class DayNightRules(Contract):
    """Night = a fixed clock-time window, 19:00-07:00 in the baby's time zone.

    Decided by Yotam on 5 Dec 2026 (issue #10), replacing the adaptive night detection.
    Per-baby windows come later (#24).
    """

    # Rule 1: any sleep that touches [night_start, night_end) counts entirely as night.
    night_start: time = tuning.NIGHT_START
    # Also the sleep-day cut: a sleep starting before 07:00 belongs to the previous
    # evening's night (rule 4), and day D's naps are the sleeps between 07:00 and 19:00.
    night_end: time = tuning.NIGHT_END
    # Rule 3: a sleep that starts between 17:00 and 19:00 is night only if it lasts past
    # this time...
    catnap_night_if_ends_after: time = tuning.CATNAP_NIGHT_IF_ENDS_AFTER
    # ...or the night's next sleep starts within this many minutes of it ending, even when
    # the catnap ends before 19:00 (Yotam, 6 Dec). Otherwise it is the day's last nap.
    catnap_link_gap_min: int = Field(default=tuning.CATNAP_LINK_GAP_MIN, ge=0)
    # Early-morning nap (Yotam, 6 Dec): a sleep that starts between this time and 07:00
    # is a nap, not "back to sleep", if the baby had been awake for at least
    # ``early_nap_min_awake_min``, counted from the later of the night's last sleep ending
    # and this time (Yotam, 6 Dec: time awake before 04:00 doesn't count). It narrows
    # rule 4, so an early riser's 06:20 nap after waking at 04:48 is a nap and the morning
    # wake stays 04:48. Before this time every sleep is night, however long the waking.
    early_nap_from: time = tuning.EARLY_NAP_FROM
    early_nap_min_awake_min: int = Field(default=tuning.EARLY_NAP_MIN_AWAKE_MIN, ge=0)
    # Rule 5: a sleep starting before this time is a nap, even if it runs past 19:00.
    nap_if_starts_before: time = tuning.NAP_IF_STARTS_BEFORE
    # Rule 7: a night whose last sleep ends before this time (next morning) is flagged
    # ``unusual``, a stored column (e.g. asleep 19:00-23:00, then awake until morning).
    # Waking for the day between this time and 07:00 is ordinary early waking, not an
    # unusual night.
    unusual_if_night_ends_before: time = tuning.UNUSUAL_IF_NIGHT_ENDS_BEFORE


RULES = DayNightRules()

# Windows (days) summarised for the chatbot and the dashboard: WINDOWS and
# PER_DAY_MAX_WINDOW, defined in tuning.py and imported above.
# How far back to look for the last completed night: the daily rows dated up to this many
# days before today's local date. Older than this, there's nothing recent to summarise and
# there are no windows. The same for any windows asked for, so asking only for the 7-day
# window doesn't change it (#59).
LAST_NIGHT_SEARCH_DAYS = max(WINDOWS) + 3


class StableThresholds(Contract):
    """When a week-to-week change is big enough to report (#34); smaller is "about the same".

    Defaults until the analysis gives real ones (#37). A change counts when it reaches the
    threshold ("at least"), so exactly 30 min of night sleep is reported, 29 min is not.
    Explained in docs/SLEEP_METRICS.md §10.
    """

    # Night sleep and total sleep: a fixed number of minutes (Yotam, 6 Dec 2026, #97). The
    # earlier "15 min and 10%" rule needed 60-66 min on a 10-11 h night, so changes of
    # 34-48 min read as "about the same".
    night_total_min: int = Field(default=tuning.STABLE_NIGHT_TOTAL_MIN, ge=0)
    # Daytime (nap) sleep: *both* the minutes and this percentage of the earlier period's
    # value (Yotam, 5 Dec 2026, #34).
    daytime_min: int = Field(default=tuning.STABLE_DAYTIME_MIN, ge=0)
    daytime_pct: int = Field(default=tuning.STABLE_DAYTIME_PCT, ge=0)
    clock_min: int = Field(default=tuning.STABLE_CLOCK_MIN, ge=0)  # bedtime, wake time
    wakings_per_night: float = Field(default=tuning.STABLE_WAKINGS_PER_NIGHT, ge=0)
    # A period is compared only when at least this share of its days is complete, so a
    # week with 2 logged nights doesn't read as "bedtime 40 min later" (shared dashboard
    # rule: sparse data says "3 of 7 days complete" instead). 0.5 -> 4 of 7, 15 of 30.
    min_complete_share: float = Field(default=tuning.STABLE_MIN_COMPLETE_SHARE, ge=0, le=1)


STABLE = StableThresholds()
