# Sleep metrics: how the sleep log becomes numbers

The chatbot, the coming dashboard and any analysis all read the same numbers, computed
by `src/baby_sleep/sleepstats/`. This page lists **every modelling decision**, why it was
made, and the alternatives, so each one can be questioned and changed.

All the tunable numbers live in one place: `sleepstats/rules.py` (`DayNightRules`).
After changing one, rebuild the table: `uv run baby-sleep recompute-stats`.

```
sleep_sessions ──compute_daily()──► sleep_daily_stats ──summarize()──► windows 1/2/3/7/14/30 d
 (what parents log)  on every write    (one row per sleep day)   on read     (chat, dashboard)
```

## 1. The sleep day

**Decision:** a *sleep day* D = the naps of D + the night that **starts on the evening
of D**. "The night of Sun 29 Nov" is Sunday evening to Monday morning.

* Why: a baby's day runs morning wake → naps → bedtime → night. Midnight cuts a night in
  two, which makes "night sleep" meaningless.
* Boundary: `day_boundary = 04:00`. A sleep that *starts* before 04:00 belongs to the
  previous sleep day (a 00:30 bedtime is still "the night of" the evening before).
* Alternative: split at the morning wake instead of a fixed clock time. More accurate for
  babies who wake at 03:30 for the day, but circular (you need the night to find the day).

## 2. What counts as night vs nap

Rules, in order (`find_nights`):

| # | Rule | Setting | Default |
|---|---|---|---|
| 1 | A night can only start at or after this time (or after midnight, before 04:00) | `night_earliest_start` | 17:00 |
| 2 | The first evening sleep starts the night if it lasts at least... | `min_first_night_sleep_min` | 120 min |
| 2b | ...or if the next sleep starts within | `max_link_gap_min` | 90 min |
| 3 | Before morning (04:00), a gap up to this long is a night waking, not the end of the night | `max_night_awake_gap_min` | 180 min |
| 4 | After 04:00, the night ends at the first wake followed by at least this long awake | `min_morning_awake_min` | 60 min |
| 5 | Every other sleep is a nap | | |

Known weak spots (worth questioning):

* **Evening catnap right before bedtime.** A 30-minute sleep at 18:00 followed by bedtime
  at 19:00 (gap < 90 min) becomes the *start of the night*, and the gap counts as a night
  waking. A consultant would call it a catnap. Fix options: require the first segment to
  be >= 45 min, or treat a first segment < 45 min followed by a gap as a nap.
* **Early-morning "naps".** A 06:30 sleep 70 minutes after a 05:20 wake is the first nap
  (rule 4). With a 50-minute gap it would extend the night instead. 60 min is a guess.
* **Split nights.** A baby awake 01:00-03:30 (150 min) is one night with one long waking;
  awake 01:00-04:30 (210 min) ends the night at 01:00. 180 min is a guess.
* **Missing logs look like long wakings.** If a parent forgets to log 02:00-04:00, it looks
  like a 2-hour waking. We can't tell the difference.

## 3. Night metrics (per sleep day)

| Column | Definition |
|---|---|
| `bedtime` | Local start time of the night's first segment |
| `wake_time` | Local end time of the night's last segment (next calendar day) |
| `night_sleep_min` | Sum of the night's segments (time actually asleep) |
| `night_awake_min` | Sum of gaps between segments |
| `night_wakings` | Number of gaps. A waking = any logged gap inside the night, however short |
| `longest_stretch_min` | Longest single segment |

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
* Not detected: a day where the parents simply forgot to log a nap. Possible later
  heuristic: flag days whose total awake time is implausible for the age band.

## 6. When a night is "over"

Decided **at read time** (`night_settled`), because it depends on the clock: the night is
over once the baby has been awake `min_morning_awake_min` (60) after a wake after 04:00,
or `max_night_awake_gap_min` (180) after a wake before 04:00, without falling asleep
again. Windows end with the **last completed night**. So at 06:30, if the baby woke at
06:15, "last night" is still the night before until 07:15.

## 7. Windows: 1, 2, 3, 7, 14, 30 days

* Every window ends with the last completed night and goes back N sleep days.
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

Alternatives: mean vs median for durations (median is more robust to one bad night, mean
is what "average sleep" usually means to parents); weighting recent days more.

## 8. When the table is computed

* **On write:** stopping, adding, editing or deleting a sleep recomputes the affected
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

## Open questions to revisit

1. Catnap-before-bedtime handling (§2).
2. Minimum gap that counts as a night waking (§3).
3. Mean vs median for night sleep (§7).
4. Detecting days with forgotten naps (§5).
5. Should "complete" also require at least one nap for babies under 18 months?
