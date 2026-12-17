// Today's two bars (#311, slice 4 of PRD 0002 "Quiet night"), run in node:
// src/baby_sleep/static/todaybars.js.
//
// The bars only place GET /sleep rows on two 07:00-to-07:00 tracks (sleep days,
// SLEEP_METRICS §1); these tests check that with hand-worked percentages:
//   - a nap, a night across midnight, a night that ends at 07:40 (split over both tracks),
//     an early nap at 06:20 (still yesterday's sleep day), a running sleep (grows to now,
//     marker at now), an empty log;
//   - before 07:00, "Today" is the sleep day that began at 07:00 the day before;
//   - a 23-hour and a 25-hour day (Asia/Jerusalem's clock changes) are as long as they really
//     are, so the hour marks move;
//   - the colour is the row's own `night` flag, never worked out again here;
//   - yesterday's line takes yesterday's GET /stats row as it is (#92: never summed here).
// The log's week (#312, slice 5) uses the same tracks, one per sleep day of the week:
//   - the week's seven sleep days and the `since` / `until` of its one GET /sleep, for this
//     week and earlier ones, before and after 07:00, and across both clock changes, in exact
//     ISO strings; the week a sleep day falls in (an unread comment's sleep);
//   - each day's total: its own rows' `whole_minutes` (by `sleep_day`, #92), a running sleep
//     adds its minutes so far, rounded down; no sleeps, no total;
//   - the bars of a 23-hour and a 25-hour day.
// The screens: tests/test_today_screen.py, tests/e2e/test_today.py, tests/test_log_week.py
// and tests/e2e/test_log_week.py.
// Run by tests/test_today_screen.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const BARS_JS = pathToFileURL(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "todaybars.js")).href;
const TZ = "Asia/Jerusalem"; // UTC+2 in winter, +3 in summer
const load = () => import(BARS_JS);

/** A GET /sleep row; `end` null = still asleep. */
const row = (start, end, night = false) => ({ start_at: start, end_at: end, night });
/** The segments without the fields a test doesn't look at. */
const segs = (track) => track.segments.map(({ left, width, night, running }) => ({ left, width, night, running }));

// 16 Dec 2026, 15:00 in Jerusalem (13:00 UTC). Today's track: 16 Dec 07:00 (05:00Z) to
// 17 Dec 07:00; yesterday's: 15 Dec 07:00 to 16 Dec 07:00. 24 h each: 1 h = 100/24 %.
const NOW = Date.parse("2026-12-16T13:00:00Z");

test("the tracks: today's and yesterday's sleep days, and the `since` of the request", async () => {
  const { todayBars } = await load();
  const bars = todayBars([], NOW, TZ);
  assert.equal(bars.today.date, "2026-12-16");
  assert.equal(bars.yesterday.date, "2026-12-15");
  assert.equal(bars.since, "2026-12-15T05:00:00.000Z", "07:00 local at the start of yesterday's sleep day");
  assert.equal(bars.today.hours, 24);
  assert.equal(bars.yesterday.hours, 24);
});

test("an empty log: two empty tracks, the marker at now", async () => {
  const { todayBars } = await load();
  const bars = todayBars([], NOW, TZ);
  assert.deepEqual(segs(bars.today), []);
  assert.deepEqual(segs(bars.yesterday), []);
  assert.equal(bars.today.marker, 33.33, "15:00 is 8 h into the day");
});

test("a nap 10:00-11:30 today", async () => {
  const { todayBars } = await load();
  const bars = todayBars([row("2026-12-16T08:00:00Z", "2026-12-16T09:30:00Z")], NOW, TZ);
  assert.deepEqual(segs(bars.today), [{ left: 12.5, width: 6.25, night: false, running: false }]);
  assert.deepEqual(segs(bars.yesterday), []);
});

test("a night across midnight (19:00-06:00) stays on yesterday's track", async () => {
  const { todayBars } = await load();
  const bars = todayBars([row("2026-12-15T17:00:00Z", "2026-12-16T04:00:00Z", true)], NOW, TZ);
  assert.deepEqual(segs(bars.yesterday), [{ left: 50, width: 45.83, night: true, running: false }]);
  assert.deepEqual(segs(bars.today), []);
});

test("a night ending at 07:40 is cut at 07:00: the rest opens today's track, still grey", async () => {
  const { todayBars } = await load();
  const bars = todayBars([row("2026-12-15T17:00:00Z", "2026-12-16T05:40:00Z", true)], NOW, TZ);
  assert.deepEqual(segs(bars.yesterday), [{ left: 50, width: 50, night: true, running: false }]);
  assert.deepEqual(segs(bars.today), [{ left: 0, width: 2.78, night: true, running: false }]);
});

test("an early nap at 06:20-06:50 is at the end of yesterday's track", async () => {
  const { todayBars } = await load();
  const bars = todayBars([row("2026-12-16T04:20:00Z", "2026-12-16T04:50:00Z")], NOW, TZ);
  assert.deepEqual(segs(bars.yesterday), [{ left: 97.22, width: 2.08, night: false, running: false }]);
  assert.deepEqual(segs(bars.today), []);
});

test("the colour is the row's own night flag", async () => {
  const { todayBars } = await load();
  // A 04:00-05:00 sleep the server calls a nap (rule 4a) is drawn as a nap.
  const bars = todayBars([row("2026-12-16T02:00:00Z", "2026-12-16T03:00:00Z", false)], NOW, TZ);
  assert.equal(segs(bars.yesterday)[0].night, false);
});

test("a running sleep grows to now, with the marker at now", async () => {
  const { todayBars } = await load();
  const bars = todayBars([row("2026-12-16T11:00:00Z", null)], NOW, TZ); // asleep since 13:00
  assert.deepEqual(segs(bars.today), [{ left: 25, width: 8.33, night: false, running: true }]);
  assert.equal(bars.today.marker, 33.33);
  // A minute later it is a minute longer.
  const later = todayBars([row("2026-12-16T11:00:00Z", null)], NOW + 6e4, TZ);
  assert.equal(segs(later.today)[0].width, 8.4); // 121 / 1440
});

test("sleeps outside both tracks are left out", async () => {
  const { todayBars } = await load();
  const bars = todayBars([row("2026-12-14T08:00:00Z", "2026-12-14T09:00:00Z")], NOW, TZ);
  assert.deepEqual(segs(bars.today), []);
  assert.deepEqual(segs(bars.yesterday), []);
});

test("before 07:00 'Today' is the sleep day that began yesterday at 07:00", async () => {
  const { todayBars } = await load();
  const early = Date.parse("2026-12-16T03:00:00Z"); // 05:00 local
  const bars = todayBars([row("2026-12-15T17:00:00Z", null, true)], early, TZ);
  assert.equal(bars.today.date, "2026-12-15");
  assert.equal(bars.yesterday.date, "2026-12-14");
  assert.equal(bars.since, "2026-12-14T05:00:00.000Z");
  assert.deepEqual(segs(bars.today), [{ left: 50, width: 41.67, night: true, running: true }]);
  assert.equal(bars.today.marker, 91.67);
});

test("the hour marks of a 24-hour day: 07, 13, 19, 01, 07 evenly", async () => {
  const { todayBars } = await load();
  assert.deepEqual(todayBars([], NOW, TZ).ticks, [
    { label: "07", at: 0 }, { label: "13", at: 25 }, { label: "19", at: 50 }, { label: "01", at: 75 }, { label: "07", at: 100 },
  ]);
});

test("a 23-hour day (clocks forward on 27 Mar 2026): every hour is 1/23 of the track", async () => {
  const { todayBars } = await load();
  // 27 Mar, 12:00 local (+3): today = 27 Mar, yesterday = 26 Mar (07:00 +2 to 07:00 +3).
  const now = Date.parse("2026-03-27T09:00:00Z");
  const bars = todayBars([
    row("2026-03-26T08:00:00Z", "2026-03-26T09:00:00Z"), // nap 10:00-11:00 (+2)
    row("2026-03-26T17:00:00Z", "2026-03-27T03:00:00Z", true), // night 19:00 (+2) - 06:00 (+3): 10 h
  ], now, TZ);
  assert.equal(bars.yesterday.hours, 23);
  assert.equal(bars.today.hours, 24);
  assert.deepEqual(segs(bars.yesterday), [
    { left: 13.04, width: 4.35, night: false, running: false }, // 3/23, 1/23
    { left: 52.17, width: 43.48, night: true, running: false }, // 12/23, 10/23
  ]);
  assert.equal(bars.since, "2026-03-26T05:00:00.000Z");
});

test("a 25-hour day (clocks back on 25 Oct 2026): every hour is 1/25 of the track", async () => {
  const { todayBars } = await load();
  // 24 Oct, 20:00 local (+3): today = 24 Oct, 07:00 (+3) to 25 Oct 07:00 (+2).
  const now = Date.parse("2026-10-24T17:00:00Z");
  const bars = todayBars([
    row("2026-10-24T16:00:00Z", null, true), // asleep since 19:00 (+3)
  ], now, TZ);
  assert.equal(bars.today.hours, 25);
  assert.deepEqual(segs(bars.today), [{ left: 48, width: 4, night: true, running: true }]); // 12/25, 1/25
  assert.equal(bars.today.marker, 52);
  // 13:00 is 6 h in, 19:00 12 h, the first 01:00 18 h (the hour after it comes twice).
  assert.deepEqual(bars.ticks.map((x) => x.at), [0, 24, 48, 72, 100]);
});

test("yesterday's line: yesterday's GET /stats row as it is", async () => {
  const { yesterdayLine } = await load();
  const daily = [
    { date: "2026-12-14", naps_count: 2, nap_min_total: 100, night_sleep_min: 600, night_wakings: 2 },
    { date: "2026-12-15", naps_count: 3, nap_min_total: 183, night_sleep_min: 670, night_wakings: 1 },
  ];
  assert.deepEqual(yesterdayLine(daily, "2026-12-15", false),
    { naps_count: 3, nap_min_total: 183, night_sleep_min: 670, night_wakings: 1 });
});

test("yesterday's line while that night is still running: naps only", async () => {
  const { yesterdayLine } = await load();
  const daily = [{ date: "2026-12-15", naps_count: 2, nap_min_total: 95, night_sleep_min: null, night_wakings: null }];
  assert.deepEqual(yesterdayLine(daily, "2026-12-15", false),
    { naps_count: 2, nap_min_total: 95, night_sleep_min: null, night_wakings: null });
});

test("no row for yesterday: 'no naps' with an empty track, otherwise no line", async () => {
  const { yesterdayLine } = await load();
  assert.deepEqual(yesterdayLine([], "2026-12-15", true),
    { naps_count: 0, nap_min_total: 0, night_sleep_min: null, night_wakings: null });
  assert.equal(yesterdayLine([], "2026-12-15", false), null);
  assert.equal(yesterdayLine(null, "2026-12-15", true), null, "the stats didn't load: no line");
});

// ---------- the log's week (#312) ----------

/** A GET /sleep row as the log gets it: with its sleep day and whole minutes. */
const logRow = (start, end, day, whole, night = false) => ({ start_at: start, end_at: end, sleep_day: day, whole_minutes: whole, night });

test("this week: seven sleep days ending today, newest first, and its request", async () => {
  const { logWeek, sleepDayOf } = await load();
  const week = logWeek(sleepDayOf(NOW, TZ), NOW, TZ);
  assert.deepEqual(week.days, ["2026-12-16", "2026-12-15", "2026-12-14", "2026-12-13", "2026-12-12", "2026-12-11", "2026-12-10"]);
  assert.equal(week.since, "2026-12-09T05:00:00.000Z", "07:00 on the day before the week's first day");
  assert.equal(week.until, null, "this week: up to now");
  assert.equal(week.current, true);
});

test("one and two weeks back: `since` and `until` at 07:00 around the week", async () => {
  const { logWeek } = await load();
  const one = logWeek("2026-12-09", NOW, TZ);
  assert.deepEqual([one.days[0], one.days[6]], ["2026-12-09", "2026-12-03"]);
  assert.equal(one.since, "2026-12-02T05:00:00.000Z");
  assert.equal(one.until, "2026-12-10T05:00:00.000Z", "07:00 after the week's last day");
  assert.equal(one.current, false);
  const two = logWeek("2026-12-02", NOW, TZ);
  assert.deepEqual([two.days[0], two.days[6]], ["2026-12-02", "2026-11-26"]);
  assert.equal(two.since, "2026-11-25T05:00:00.000Z");
  assert.equal(two.until, "2026-12-03T05:00:00.000Z");
});

test("before 07:00 the week ends with yesterday's sleep day", async () => {
  const { logWeek, sleepDayOf } = await load();
  const early = Date.parse("2026-12-16T03:00:00Z"); // 05:00 local
  const week = logWeek(sleepDayOf(early, TZ), early, TZ);
  assert.deepEqual([week.days[0], week.days[6]], ["2026-12-15", "2026-12-09"]);
  assert.equal(week.since, "2026-12-08T05:00:00.000Z");
  assert.equal(week.until, null);
  // At 07:00 the week moves on by a day.
  const seven = Date.parse("2026-12-16T05:00:00Z");
  assert.equal(logWeek(sleepDayOf(seven, TZ), seven, TZ).days[0], "2026-12-16");
});

test("across the clock change (27 Mar 2026, forward): `until` is 07:00 summer time", async () => {
  const { logWeek, sleepDayOf } = await load();
  const now = Date.parse("2026-04-02T09:00:00Z"); // 2 Apr, 12:00 (+3)
  const week = logWeek(sleepDayOf(now, TZ), now, TZ);
  assert.deepEqual([week.days[0], week.days[6]], ["2026-04-02", "2026-03-27"]);
  assert.equal(week.since, "2026-03-26T05:00:00.000Z", "07:00 winter time (+2)");
  const back = logWeek("2026-03-26", now, TZ);
  assert.equal(back.since, "2026-03-19T05:00:00.000Z");
  assert.equal(back.until, "2026-03-27T04:00:00.000Z", "07:00 summer time (+3)");
});

test("across the clock change (25 Oct 2026, back): `since` in summer time, the week after it", async () => {
  const { logWeek, sleepDayOf } = await load();
  const now = Date.parse("2026-10-28T10:00:00Z"); // 28 Oct, 12:00 (+2)
  const week = logWeek(sleepDayOf(now, TZ), now, TZ);
  assert.deepEqual([week.days[0], week.days[6]], ["2026-10-28", "2026-10-22"]);
  assert.equal(week.since, "2026-10-21T04:00:00.000Z", "07:00 summer time (+3)");
  const next = logWeek("2026-11-04", Date.parse("2026-11-04T10:00:00Z"), TZ);
  assert.equal(next.since, "2026-10-28T05:00:00.000Z", "07:00 winter time (+2)");
});

test("the week a sleep day falls in: weeks end on today's sleep day and step by seven", async () => {
  const { weekEnd } = await load();
  assert.equal(weekEnd("2026-12-16", NOW, TZ), "2026-12-16");
  assert.equal(weekEnd("2026-12-10", NOW, TZ), "2026-12-16");
  assert.equal(weekEnd("2026-12-09", NOW, TZ), "2026-12-09");
  assert.equal(weekEnd("2026-12-03", NOW, TZ), "2026-12-09");
  assert.equal(weekEnd("2026-12-02", NOW, TZ), "2026-12-02");
  assert.equal(weekEnd("2026-11-20", NOW, TZ), "2026-11-25");
});

test("the week's bars: one per day, totals from each day's own rows' whole minutes", async () => {
  const { weekBars } = await load();
  const rows = [
    logRow("2026-12-16T11:00:00Z", null, "2026-12-16", null), // asleep since 13:00: 120 min at NOW
    logRow("2026-12-16T08:00:00Z", "2026-12-16T09:00:00Z", "2026-12-16", 60), // nap 10:00-11:00
    // A night 19:00 on 15 Dec to 07:40 on 16 Dec: 15 Dec's, drawn on both tracks.
    { ...logRow("2026-12-15T17:00:00Z", "2026-12-16T05:40:00Z", "2026-12-15", 760, true), duration_minutes: 760.4 },
    // Two naps whose exact minutes add up to 120.2 but whose whole minutes are 60 + 61 (#92).
    { ...logRow("2026-12-12T08:00:00Z", "2026-12-12T09:00:00Z", "2026-12-12", 60), duration_minutes: 59.6 },
    { ...logRow("2026-12-12T11:00:00Z", "2026-12-12T12:00:00Z", "2026-12-12", 61), duration_minutes: 60.6 },
    // The night before the week (9 Dec's) ends at 07:30 on its first day: drawn, not counted.
    logRow("2026-12-09T17:00:00Z", "2026-12-10T05:30:00Z", "2026-12-09", 750, true),
  ];
  const week = weekBars(rows, "2026-12-16", NOW, TZ);
  assert.equal(week.bars.length, 7);
  assert.deepEqual(week.bars.map((b) => b.date), week.days);
  assert.deepEqual(week.bars.map((b) => b.total), [180, 760, null, null, 121, null, null]);
  assert.deepEqual(week.bars.map((b) => b.today), [true, false, false, false, false, false, false]);
  assert.deepEqual(segs(week.bars[0]), [
    { left: 0, width: 2.78, night: true, running: false }, // 07:00-07:40, the night before
    { left: 12.5, width: 4.17, night: false, running: false },
    { left: 25, width: 8.33, night: false, running: true },
  ]);
  assert.deepEqual(segs(week.bars[6]), [{ left: 0, width: 2.08, night: true, running: false }]);
  assert.equal(week.bars[6].total, null, "9 Dec's night is not 10 Dec's");
  // A running sleep's minutes are rounded down: 30 s later it is still 120.
  assert.equal(weekBars(rows, "2026-12-16", NOW + 3e4, TZ).bars[0].total, 180);
  assert.equal(weekBars(rows, "2026-12-16", NOW + 6e4, TZ).bars[0].total, 181);
  assert.deepEqual(week.ticks.map((x) => x.label), ["07", "13", "19", "01", "07"]);
});

test("an earlier week has no today", async () => {
  const { weekBars } = await load();
  const week = weekBars([], "2026-12-09", NOW, TZ);
  assert.ok(week.bars.every((b) => !b.today && b.total == null && !b.segments.length));
});

test("the bars of a 23-hour and a 25-hour day are as long as they are", async () => {
  const { weekBars } = await load();
  const spring = weekBars([
    logRow("2026-03-26T17:00:00Z", "2026-03-27T03:00:00Z", "2026-03-26", 600, true), // 19:00 (+2) - 06:00 (+3)
  ], "2026-03-26", Date.parse("2026-04-02T09:00:00Z"), TZ);
  const day = spring.bars.find((b) => b.date === "2026-03-26");
  assert.equal(day.hours, 23);
  assert.deepEqual(segs(day), [{ left: 52.17, width: 43.48, night: true, running: false }]); // 12/23, 10/23
  assert.equal(day.total, 600);
  assert.ok(spring.bars.filter((b) => b !== day).every((b) => b.hours === 24));
  const autumn = weekBars([
    logRow("2026-10-24T16:00:00Z", "2026-10-25T04:00:00Z", "2026-10-24", 720, true), // 19:00 (+3) - 06:00 (+2): 12 h
  ], "2026-10-28", Date.parse("2026-10-28T10:00:00Z"), TZ);
  const long = autumn.bars.find((b) => b.date === "2026-10-24");
  assert.equal(long.hours, 25);
  assert.deepEqual(segs(long), [{ left: 48, width: 48, night: true, running: false }]); // 12/25, 12/25
  assert.equal(long.total, 720);
});

// The log's day header (#313): a night's wakings come from that day's GET /stats row as they
// are, only once the night is over and when there was at least one; otherwise nothing.
test("a day's wakings on the log: from its /stats row, left out when not known", async () => {
  const { nightWakings } = await load();
  const daily = [
    { date: "2026-12-16", night_sleep_min: 650, night_wakings: 2 },
    { date: "2026-12-15", night_sleep_min: 640, night_wakings: 0 },
    { date: "2026-12-14", night_sleep_min: null, night_wakings: null }, // night still running
    { date: "2026-12-13", night_sleep_min: 600, night_wakings: 1 },
    { date: "2026-12-12", night_sleep_min: null, night_wakings: 3 }, // no night: never shown
  ];
  assert.equal(nightWakings(daily, "2026-12-16"), 2);
  assert.equal(nightWakings(daily, "2026-12-13"), 1);
  assert.equal(nightWakings(daily, "2026-12-15"), null, "no wakings: left out");
  assert.equal(nightWakings(daily, "2026-12-14"), null);
  assert.equal(nightWakings(daily, "2026-12-12"), null);
  assert.equal(nightWakings(daily, "2026-11-01"), null, "older than the stats: left out");
  assert.equal(nightWakings(null, "2026-12-16"), null, "stats failed: left out");
});
