// Today's two bars, Today and Yesterday (#311, slice 4 of PRD 0002 "Quiet night"). Plain JS, no
// build step; imported by app.js.
//
// Each bar is one sleep day (SLEEP_METRICS §1): from 07:00 on the baby's clock to 07:00 the next
// day, as long as that really is (23 or 25 hours on the days the clocks change). A sleep is
// drawn where its clock time falls, cut at the bar's ends: a night that ends at 07:40 shows its
// 07:00-07:40 at the start of Today's bar. Naps and nights are told apart by the row's own
// `night` flag from GET /sleep (sleepstats.label_sleeps), never worked out again here.
//
// Yesterday's line takes its numbers from yesterday's GET /stats row as they are: the app never
// adds up the log's durations for it (#92: those sums differ from /stats by a minute or two).
//
// This module holds only the logic that needs no page: tested in node
// (tests/js/today_bars.test.cjs); app.js draws what it returns.

/** The hour a sleep day starts on the baby's clock (SLEEP_METRICS §1, sleepstats DAY_START). */
export const DAY_START_HOUR = 7;
const HOUR_MS = 36e5;
const DAY_MS = 864e5;
// The hour marks above the bars, on the baby's clock: [hour, days after the track's date].
const TICKS = [[7, 0], [13, 0], [19, 0], [1, 1], [7, 1]];

/** A percentage rounded to 2 decimals: enough for a 360 px bar, and easy to test. */
const pct = (x) => Math.round(x * 10000) / 100;

// One formatter per zone (building one is the slow part).
const formats = new Map();
/** The wall clock of instant ``ms`` in ``timeZone``, as a UTC timestamp ("as if UTC"). */
function wallMs(ms, timeZone) {
  let fmt = formats.get(timeZone);
  if (!fmt) {
    fmt = new Intl.DateTimeFormat("en-US", { timeZone, hourCycle: "h23", year: "numeric", month: "2-digit",
      day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    formats.set(timeZone, fmt);
  }
  const p = {};
  for (const { type, value } of fmt.formatToParts(new Date(ms))) p[type] = Number(value);
  return Date.UTC(p.year, p.month - 1, p.day, p.hour % 24, p.minute, p.second);
}

/** "YYYY-MM-DD" plus ``n`` days. */
function addDays(date, n) {
  return new Date(Date.parse(`${date}T00:00:00Z`) + n * DAY_MS).toISOString().slice(0, 10);
}

/** The instant (ms) of ``hour``:00 on ``date`` ("YYYY-MM-DD") on ``timeZone``'s clock. An hour
 *  that happens twice (clocks go back) means the first one; one that doesn't exist (clocks go
 *  forward) moves forward by the gap: the same rule as the app's time pickers (fromBabyInput). */
export function localInstant(date, hour, timeZone) {
  const wall = Date.parse(`${date}T${String(hour).padStart(2, "0")}:00:00Z`);
  // No zone changes its clock twice in 48 hours, so one of these two offsets applies.
  const offsets = [wall - DAY_MS, wall + DAY_MS].map((ms) => wallMs(ms, timeZone) - ms);
  const fits = offsets.map((off) => wall - off).filter((ms) => wallMs(ms, timeZone) === wall);
  return fits.length ? Math.min(...fits) : wall - offsets[0];
}

/** The sleep day ("YYYY-MM-DD") that instant ``ms`` belongs to on ``timeZone``'s clock: the
 *  calendar date, or the day before when it is earlier than 07:00 (SLEEP_METRICS §1). */
export function sleepDayOf(ms, timeZone) {
  return new Date(wallMs(ms, timeZone) - DAY_START_HOUR * HOUR_MS).toISOString().slice(0, 10);
}

/** One track: the sleep day ``date``, from its 07:00 to the next day's 07:00 (ms), its length
 *  in hours (23, 24 or 25). */
function track(date, timeZone) {
  const start = localInstant(date, DAY_START_HOUR, timeZone);
  const end = localInstant(addDays(date, 1), DAY_START_HOUR, timeZone);
  return { date, start, end, hours: Math.round((end - start) / HOUR_MS) };
}

/** The rows' pieces inside ``tr``, as percentages of its length: ``left``, ``width``, the row's
 *  ``night`` flag and ``running`` (no end yet: drawn up to ``nowMs``). */
function segmentsIn(tr, rows, nowMs) {
  const len = tr.end - tr.start;
  const out = [];
  for (const r of rows) {
    const running = r.end_at == null;
    const from = Math.max(Date.parse(r.start_at), tr.start);
    const to = Math.min(running ? nowMs : Date.parse(r.end_at), tr.end);
    if (to <= from) continue; // outside this track
    out.push({ left: pct((from - tr.start) / len), width: pct((to - from) / len), night: Boolean(r.night), running });
  }
  return out.sort((a, b) => a.left - b.left);
}

/** Everything the two bars need, for GET /sleep ``rows`` at ``nowMs`` on ``timeZone``'s clock:
 *  - ``today`` / ``yesterday``: ``date`` (the sleep day), ``hours`` (its real length),
 *    ``segments`` (segmentsIn); ``today.marker``: where now is on it (%);
 *  - ``ticks``: the hour marks ({ label: "07", at: % of today's track });
 *  - ``since``: the ISO time to ask GET /sleep from (07:00 at the start of yesterday's sleep day;
 *    the server sends every sleep that ends after it, so a night across it comes too). */
export function todayBars(rows, nowMs, timeZone) {
  const todayDate = sleepDayOf(nowMs, timeZone);
  const today = track(todayDate, timeZone);
  const yesterday = track(addDays(todayDate, -1), timeZone);
  const len = today.end - today.start;
  const ticks = TICKS.map(([hour, days]) => ({
    label: String(hour).padStart(2, "0"),
    at: pct((localInstant(addDays(todayDate, days), hour, timeZone) - today.start) / len),
  }));
  return {
    since: new Date(yesterday.start).toISOString(),
    today: { date: today.date, hours: today.hours, segments: segmentsIn(today, rows, nowMs),
      marker: pct((Math.min(nowMs, today.end) - today.start) / len) },
    yesterday: { date: yesterday.date, hours: yesterday.hours, segments: segmentsIn(yesterday, rows, nowMs) },
    ticks,
  };
}

/** The numbers of yesterday's line, from GET /stats ``daily`` rows, or null for no line:
 *  - yesterday's row (``date``) as it is: ``naps_count``, ``nap_min_total``, ``night_sleep_min``
 *    and ``night_wakings`` (both null while that night is still running: naps only);
 *  - no row and an empty track (``trackEmpty``): zero naps, no night ("no naps");
 *  - no row but sleeps on the track (the stats aren't there yet), or no stats at all: null. */
export function yesterdayLine(daily, date, trackEmpty) {
  if (!Array.isArray(daily)) return null;
  const r = daily.find((d) => d.date === date);
  if (!r) return trackEmpty ? { naps_count: 0, nap_min_total: 0, night_sleep_min: null, night_wakings: null } : null;
  return { naps_count: r.naps_count ?? 0, nap_min_total: r.nap_min_total ?? 0,
    night_sleep_min: r.night_sleep_min ?? null, night_wakings: r.night_sleep_min == null ? null : (r.night_wakings ?? null) };
}
