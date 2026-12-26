# Sleep metrics: how the sleep log becomes numbers

The chatbot, the dashboards (main-screen card, week comparison, trends, weekly summary) and any analysis all read the same numbers, computed
by `src/baby_sleep/sleepstats/`. This page lists **every modelling decision**, why it was
made, and the alternatives, so each one can be questioned and changed.

All the tunable numbers live in one place: `src/baby_sleep/tuning.py` (its "sleep numbers"
and "week comparison" sections). The rules that use them are in `sleepstats/rules.py`
(`DayNightRules`, and `StableThresholds` for the week comparison, §10).
After changing one, rebuild the table: `uv run baby-sleep recompute-stats`.

```
sleep_sessions ──compute_daily()──► sleep_daily_stats ──summarize()──► windows 1/2/3/7/14/30 d
 (what parents log)  on every write    (one row per sleep day)   on read     (chat, dashboard)
```

## 1. The sleep day

**Decision:** a *sleep day* D = the naps of D (sleeps between 07:00 and 19:00 of D, plus
an early-morning nap from 04:00, §2) + the night that **starts on the evening of D**. "The
night of Sun 29 Nov" is Sunday evening to Monday morning.

* Why: a baby's day runs morning wake → naps → bedtime → night. Midnight cuts a night in
  two, which makes "night sleep" meaningless.
* Boundary: `night_end = 07:00` (Yotam, 5 Dec 2026, #10; it was 04:00). A sleep that
  *starts* before 07:00 belongs to the previous evening's night (a 00:30 bedtime or a
  06:30 back-to-sleep is still "the night of" the evening before), unless it is an
  early-morning nap (§2): a nap always belongs to its own calendar day.
* **A day across the app = the sleep day** (Yotam, 5 Dec 2026, #14). The log screen and
  the Excel export group sleeps by it, with naps and night shown apart: a 02:30 sleep is
  listed under the evening before, with a hint "part of Fri's night". An early-morning
  nap at 06:20 is listed as a nap of its own day, with no hint. Each sleep's day and
  night/nap come from `label_sleeps` in `sleepstats/daily.py` (night sleeps by
  `sleep_day_of`, naps by the date they start), never from a second implementation.
* Alternative: split at the morning wake instead of a fixed clock time. More accurate for
  babies who wake at 05:00 for the day, but circular (you need the night to find the day).

## 2. What counts as night vs nap

**Decision (Yotam, 5 Dec 2026, #10): night = the fixed window 19:00–07:00**, in the baby's
time zone. It replaced the adaptive night detection (first long evening sleep, 180-minute
gap cut), which could turn a split night into an impossible "nap" with a negative wake
window. Rules (`is_night_sleep`, `find_nights`; numbers in `tuning.py`):

| # | Rule | Setting | Default |
|---|---|---|---|
| 1 | **Night sleep:** a sleep that touches the window counts **entirely** as night, even if it started before 19:00 or ends after 07:00, with three exceptions: a late catnap that starts 17:00–19:00 (rule 3 decides), a sleep that started before 17:00 (rule 5: a nap) and an early-morning nap (rule 4a). A sleep that doesn't touch the window is a nap, unless it is a catnap linked to the night (rule 3) | `night_start`, `night_end` | 19:00, 07:00 |
| 2 | **Night wakings:** any awake time between night sleeps is a night waking, however long (no gap cut any more) | | |
| 3 | **Late catnap at the edge:** a sleep that starts between 17:00 and 19:00 is night only if it lasts past 19:30, or the night's next sleep starts within 30 min of it ending (also when the catnap ends before 19:00: 18:00–18:50, then bed by 19:20); otherwise it's the day's last nap | `catnap_night_if_ends_after`, `catnap_link_gap_min` | 19:30, 30 min |
| 4 | **Early wake, back to sleep:** a sleep that starts before 07:00 is night (awake 05:45–06:30, asleep 06:30–08:00 → night, with a 45 min waking), except an early-morning nap (4a). A sleep starting at 07:00 or later is a nap | `night_end` | 07:00 |
| 4a | **Early-morning nap** (Yotam, 6 Dec): a sleep that starts between 04:00 and 07:00 is a nap if the baby had been awake for at least 60 min, counted from the later of the night's last sleep ending and 04:00 (up 04:48, asleep 06:20–06:50 → nap, morning wake 04:48; up 03:30, asleep 05:00 → 60 min from 04:00 → nap). Under 60 min it's back to sleep (rule 4) | `early_nap_from`, `early_nap_min_awake_min` | 04:00, 60 min |
| 5 | **Long daytime sleep into the evening:** a sleep starting before 17:00 is a nap even if it runs past 19:00; the next sleep starts the night | `nap_if_starts_before` | 17:00 |
| 6 | **No sleep in the window** (travel, hospital): that day has no night; it's incomplete and left out of averages (never counted as zero, §5) | | |
| 7 | **Night ending early** (asleep 19:00–23:00, awake till morning): the night is 19:00–23:00 and the next day's morning wake is 23:00; the day is flagged `unusual` (still in averages) | `unusual_if_night_ends_before` | 04:00 |
| 8 | **Daylight saving:** the window is clock time; durations are real minutes | | |
| 9 | **Open sleep** (still going): counts as night once it touches the window; that night is "in progress" and out of averages until the sleep ends (§6) | | |

Notes:

* "Touches" means overlaps: a sleep ending exactly at 19:00, or starting exactly at
  07:00, doesn't touch the window. A sleep ending exactly at 19:30 hasn't lasted *past*
  19:30 (rule 3).
* `unusual` (rule 7): the night's last sleep ended before 04:00 on the next calendar day,
  i.e. in the evening or the small hours. Computed once with the rest of the row
  (`night_ended_early` in `daily.py`) and stored as the column `sleep_daily_stats.unusual`
  (Yotam, 6 Dec), by the normal stats update after every change and by
  `recompute-stats`. Rows that existed before the column read `false` until
  `recompute-stats` runs. The 04:00 line separates a broken night from ordinary early
  waking (up for the day between 04:00 and 07:00); a night that runs on past 07:00
  (rule 4) is never flagged. The flag sits on the night's own sleep day D, and the day
  stays in the averages (Yotam, 6 Dec).
* **Catnap that ends before 19:00** (Yotam, 6 Dec): 18:00–18:50 followed by a sleep that
  starts by 19:20 (within `catnap_link_gap_min`, 30 min) is the start of the night:
  bedtime 18:00, and the 30 minutes awake are a night waking. Followed by a 20:00
  bedtime, it stays the day's last nap (a 70-minute last wake window). The link needs
  the next sleep to be night itself, so catnaps a few minutes apart chain into the night
  only if the last one leads to bed within 30 min. Rule 5 comes first: a sleep starting
  before 17:00 is always a nap.
* **Early-morning nap details (4a):** the 60 minutes count from the end of the night's
  last night sleep (also one that started before 19:00, rule 3), but never from before
  04:00 (Yotam, 6 Dec, option b): time awake before 04:00 doesn't count. Night 19:00–03:00,
  asleep 04:05 → 5 min → one night with a 65-minute waking; awake from 03:30, asleep
  04:40 → 40 min → night; night ends 03:30, asleep 05:00 → 60 min → a nap (that night
  ended before 04:00, so it is also flagged `unusual`, and the morning wake is still
  03:30); night ends 05:10, asleep 06:20 → 70 min → a nap. Exactly 60 min is a nap.
  Minutes are real minutes (rule 8), from the real 04:00 on a clock-change morning. After an early nap, another sleep before 07:00 is a nap too
  (still 60+ min since the night ended). A sleep before 04:00 is always night, however
  long the waking (rule 2). If the night has no earlier sleep logged (e.g. the very
  first log is a 06:45 sleep), there is nothing to count from, so rule 4 applies and it
  is night. The nap belongs to its calendar day: the day's first nap, with the first
  wake window counted from the night's end.
* Per-baby windows (a baby whose night is 20:00–08:00) come later (#24).

Known weak spots (worth questioning):

* ~~Early riser's first nap before 07:00 counted as night (rule 4).~~ **Fixed by rule 4a**
  (Yotam, 6 Dec): up at 04:48, napping 06:20–06:50 now gives a 04:48 morning wake and a
  first nap at 06:20. What is left by design: a nap less than 60 minutes after waking
  (up 05:00, asleep 05:40) is still "back to sleep", with a 40-minute waking, and so is
  a nap less than 60 minutes after 04:00 when the baby was up before then (up 03:00,
  asleep 04:30).
* **Missing logs look like long wakings.** If a parent forgets to log 02:00-04:00, it looks
  like a 2-hour waking. We can't tell the difference.
* **One window for every age.** A 2-month-old's 18:30 bedtime with a 19:40 wake is
  handled by rule 3, but young babies' nights often don't fit 19:00–07:00 (#24).

**Automatic stop (#29).** A sleep left open past its limit is ended at its automatic stop
time the next time a parent reads the status or the log, downloads the log, or logs a
new sleep (`services/auto_stop.py`, values in `tuning.py`), and from then on counts like
any finished sleep. The automatic stop time is:

- a **nap**: start + the nap limit of the baby's age band;
- a **night** (or a resettle judged as night): start + the night limit, or the **night clock
  cap** if that comes first: `AUTO_STOP_NIGHT_CLOCK_CAP` (09:00) local, on the morning that
  ends the start's sleep day (§1). A start before 07:00 belongs to the previous sleep day, so
  its cap is 09:00 the same date; a later start (a night from 17:00, or 19:00–24:00) gets
  09:00 the next date, so a cap is never minutes after a start. Built from the local clock
  time, so on a daylight-saving night the real hours differ (rule 8). A resettle forgotten at
  05:30 stops at 09:00, not 13 h later.

Nap or night comes from these same rules, judging the open sleep as if still running at the
night limit (rule 9): a sleep started 07:00-17:00 is a nap (rule 5); from 17:00 it is the night
(rule 3, it would last past 19:30), as in the window, except an early-morning nap (rule 4a).
So a real 17:30 bedtime is never cut at a nap limit. A consultant's read never closes a sleep
(a consultant never changes the log), and neither do `/stats` or the chat context: they see
the sleep as open, as before, until a parent's read or new sleep ends it. A parent's Excel or
CSV download is a parent's read and ends it first (#208); a consultant's shows it ending at its
automatic stop, unsaved (#176). No definition here changes.

**After an automatic stop (#30).** The next time a parent opens the app it asks "Was this
right?" (`services/prompts.py`). So does a late WAKE UP where the parent picked "At the
automatic stop time": that end is the app's guess too, so it is saved as an automatic stop.
The popup says so explicitly (`at_limit`, #189), and the server checks the time sent against the
limit; any other WAKE UP, even one that lands within a second of the limit, is a button stop.
"Still asleep" reopens the sleep; its automatic stop then
counts from that answer: `STILL_ASLEEP_EXTRA_MIN` (2 h) after it, or the usual time if later.
It is offered only within `STILL_ASLEEP_WINDOW_MIN` (2 h) of the stop; later, the parent sets
the wake-up time instead. The same app-open questions also ask "No night sleep logged for last
night" (07:00–12:00, when sleep day D has no night sleep, or its first one starts at 04:00 or
later, rule 4a; only for a family that logged a night in the `MISSING_NIGHT_RECENT_NIGHTS_DAYS`
sleep days before) and "Did you forget to log a sleep?" (awake longer than
`FORGOT_SLEEP_AWAKE_LIMITS` for the age).
They use the definitions here and change none.

## 3. Night metrics (per sleep day)

| Column | Definition |
|---|---|
| `bedtime` | Local start time of the night's first segment |
| `wake_time` | Local end time of the night's last segment: usually the next calendar day; the same evening if the night ended early (rule 7, e.g. 23:00) |
| `night_sleep_min` | Sum of the night's segments (time actually asleep) |
| `night_awake_min` | Sum of gaps between segments |
| `night_wakings` | Number of gaps. A waking = any logged gap inside the night, however short or long |
| `longest_stretch_min` | Longest single segment |
| `unusual` | True when the night ended before 04:00 on the next day (rule 7, §2); stored, false by default |

Alternative for wakings: only count gaps >= 5 min (brief stirs often aren't logged
consistently anyway). Not done: v1 counts what was logged.

## 4. Day metrics (per sleep day)

| Column | Definition |
|---|---|
| `morning_wake` | End of the *previous* night (start of this day) |
| `naps_count`, `nap_min_total` | Naps of this sleep day |
| `nap_lengths_min` | Each nap's length (kept so medians over any window are exact) |
| `first_nap_start`, `last_nap_end` | Local times |
| `wake_windows_min` | Awake stretches: morning wake → nap 1 → ... → last nap → bedtime. Only stretches with both ends known |
| `first_wake_window_min` | Morning wake → first nap (or bedtime if no naps) |
| `last_wake_window_min` | Last nap (or morning wake) → bedtime |
| `total_sleep_min` | Night + naps, only for complete days |

## 5. Complete days

**Decision:** a day is *complete* when both the previous night (so the morning wake is
known) and this day's night exist. **Window averages use complete days only**, and the
prompt says how many (e.g. `7d: 6/7 complete days`).

* Why: a day with no logged night would show "0 h night sleep" and pull averages down.
* Not detected here: a day where the parents simply forgot to log a nap. The dashboard's
  data-quality hints (#36) point at such days without changing any number: a day's longest
  `wake_windows_min` against `prompts.awake_too_long`, by the baby's age on that day
  (`services/data_quality.py`).

## 6. When a night is "over"

Decided **at read time** (`night_settled`), because it depends on the clock: the night is
over once its window has closed (07:00 the next morning) and its last sleep has ended.
Until 07:00 another sleep can still join the night (rule 4), so the night stays "in
progress" even if the baby is awake. If the baby fell asleep again after the night's last
wake and before 07:00 and that sleep is still open, the night is still in progress (rule
9) until it ends, unless that sleep is an early-morning nap (rule 4a: from 04:00, after
60+ min awake, counted from 04:00 at the earliest); then the night is over at 07:00 as
usual. Windows end with the **last completed night**: at 06:30, "last night" is still the
night before; from 07:00 it is the night that just ended.

## 7. Windows: 1, 2, 3, 7, 14, 30 days

* Every window ends with the last completed night and goes back N sleep days, always all
  N of them, however many days ago that night was: a window covers the same days, with
  the same numbers, whenever you look at it (#59). The last completed night is looked for
  in the daily rows dated up to 33 days before today (`LAST_NIGHT_SEARCH_DAYS`, the
  longest window + 3); if the
  baby has no completed night in that time, there are no windows ("no data yet").
* **1-3 days are shown day by day** (a median of 2 days hides more than it shows). The
  three newest rows cover the 1-, 2- and 3-day windows.
* **7, 14, 30 days** are aggregated over complete days:
  * clock times (bedtime, wake, first nap, last nap end) → **median**. Medians of times
    are taken on a circle cut at a quiet hour (bedtimes: minutes after noon; morning
    times: after midnight) so 23:50 and 00:10 give 00:00, not 12:00.
  * durations (night sleep, awake time, nap total, total sleep) → **mean**, computed from
    sums and counts, so it's exact for any window.
  * nap length → **median of all naps** in the window (from `nap_lengths_min`).
  * wakings, naps per day → mean with one decimal.
  * bedtime spread → IQR (middle 50%) in minutes, from 4+ days.
* "Last month" = last 30 days, not the calendar month, so it doesn't jump on the 1st.

**Mean and median for the main-screen card (#32).** The card lets parents switch between
the mean and the median, so `sleepstats.windows.centers()` gives both for its numbers,
over the same complete days as above (the values the summary already has are the same):
* bedtime and wake time: the **mean of clock times** is taken on the same circles as the
  median (bedtimes as minutes after noon, `BEDTIME_CUT`; wake times as minutes after
  midnight, `MORNING_CUT`), so 23:50 and 00:10 average to 00:00, not 12:00. Whole minutes.
* night sleep, longest stretch and nap total: mean and **median** in whole minutes.
* wakings and naps per day: mean and **median** with one decimal.
* total sleep (night + naps, complete days): mean and **median** in whole minutes, for the
  trends screen's sleep-per-day chart (#33); the mean is the summary's
  `total_sleep_mean_min`.

**Trends screen (#33).** Charts of the 7/14/30-day windows above: the daily rows as bars
and dots, and the mean or the median from `centers()` as a dashed line (no line with fewer
than 3 complete days). Clock times are placed on the same circles as their averages
(bedtimes from noon, wake times from midnight). The shaded "typical range for the age"
comes from the chatbot track's `planning/data/age_bands.json` (total sleep, bedtime), for
the baby's age in completed months; it is guidance, not one of these metrics. It is shown
on staging and in production (off switch: `tuning.TYPICAL_RANGES_IN_PRODUCTION`), with the
file's values as they are; the values are validated in #215.

Alternatives: mean vs median for durations (median is more robust to one bad night, mean
is what "average sleep" usually means to parents); weighting recent days more.

## 8. When the table is computed

* **On write:** stopping, adding (one, or several at once and file uploads, which go through
  the same save), editing, deleting or reopening a sleep, and an automatic stop, recompute the affected
  sleep days in the same database transaction: the sleep's own days, the day before (its
  night may be that evening's) and the day after (it's that day's morning wake).
  Starting a sleep doesn't (an open sleep isn't counted until it ends).
* **Backfill / after a rule change:** `uv run baby-sleep recompute-stats`.
* Rows don't depend on the current time (that's only in §6), so recomputing is always
  safe and gives the same result.

## 9. Time zones

Times are stored in UTC; dates and clock times use the baby's time zone
(`babies.timezone`, default Asia/Jerusalem). All durations are computed in UTC, so a
daylight-saving night is counted correctly (the night clocks go back is an hour longer).

## 10. This week vs last week, in plain words (#34)

`sleepstats/compare.py` (`compare_week`) compares **this week** (the 7-day window of §7,
ending with the last completed night) with **the previous week** (the 7 sleep days before
it) and with **the last 30 days** (the 30-day window of §7, which includes this week).

* Values are the windows' own numbers (§7): median bedtime and wake time, mean night
  sleep, wakings per night, daytime (nap) sleep and total sleep, over complete days. A
  change is the difference of two of them, so it always matches the summaries. Clock
  times are compared on the same circles (00:10 is 20 minutes after 23:50).
* **"About the same"** unless the change reaches the thresholds in
  `rules.py` (`StableThresholds`, `STABLE`; values in `tuning.py`; defaults from Yotam, 5 and 6 Dec 2026, until
  the analysis in #37 gives real ones):

  | Numbers | Reported when the change is at least |
  |---|---|
  | night sleep, total sleep | 30 min (#97) |
  | daytime sleep | 15 min **and** 10% of the earlier value |
  | bedtime, wake time | 15 min |
  | wakings | 0.5 per night |

  "At least" includes the edge: exactly 30 min of night sleep is reported, 29 min is
  "about the same"; exactly 15 min of bedtime is reported, 14 min is not.
* **Why a fixed 30 min for night and total sleep (#97, Yotam, 6 Dec 2026):** the first
  rule, 15 min and 10%, needed 60-66 min on a 10-11 h night (and more on 12 h of total
  sleep), so QA saw "about the same" for changes of 34-48 min. A fixed number of minutes
  means the same change reads the same for every baby. Daytime sleep keeps the 10% part,
  as its values are short (a 15-minute change on 1 h of naps matters more than on 4 h).
* **Zero baseline:** when the earlier daytime sleep is 0 (e.g. no naps last week), the
  10% part can't apply, so the minutes alone decide (15 min or more is a change).
* **Missing value:** when a number has no value on one side (e.g. no wake time on any
  complete day), it has no change and no direction; the screen says "not enough data"
  for that line.
* **Rounded values:** changes are taken between the windows' own rounded values (whole
  minutes, wakings with one decimal), so the edge is judged on the numbers the summaries
  show: 1.8 → 2.3 wakings is exactly 0.5, a change.
* **Mean / median toggle:** the main-screen card can show the median or the mean
  (§7), but the comparison doesn't change with it: clock times always use the median and
  durations and wakings the mean, as in the summaries.
* **Too few days:** a period is compared only when at least half its days are complete
  (`min_complete_share`: 4 of 7, 15 of 30). Otherwise the screen says "3 of 7 days
  complete" instead of a change.
* Alternatives: compare medians of durations too (more robust to one bad night); compare
  with the 30 days *before* this week instead of the 30 days including it; keep a
  percentage for night and total sleep, or set thresholds by age (for #37).

## Open questions to revisit

1. Early riser's nap before 07:00 within 60 min of waking (or of 04:00) still counted as night (§2, rule 4a).
2. Minimum gap that counts as a night waking (§3).
3. Mean vs median for night sleep (§7).
4. Detecting days with forgotten naps (§5).
5. Should "complete" also require at least one nap for babies under 18 months?
