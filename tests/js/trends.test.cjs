// The trends screen's figures (#33), run in node: src/baby_sleep/static/trends.js.
//
// buildTrends only places the API's numbers on charts; these tests check that it does
// exactly that and nothing more:
//   - every sleep day of the window gets a slot (missing days stay empty, never 0), the
//     bars and dots are the daily rows' own values, incomplete days are faded;
//   - the dashed line is centers[...][mean|median], switched by the toggle;
//   - with too few complete days there is no line at all (shared dashboard rule);
//   - the typical-range band is drawn only when GET /stats/typical gave a range;
//   - bedtimes around midnight sit next to each other on the y axis (SLEEP_METRICS §7).
// Run by tests/test_trends_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const TRENDS_JS = pathToFileURL(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "trends.js")).href;

// Formatting stand-ins: easy to read in assertions.
const OPTS = {
  minComplete: 3,
  translate: (key, vars = {}) => `${key}${Object.keys(vars).length ? JSON.stringify(vars) : ""}`,
  fmtDur: (m) => `${m}min`,
  fmtHm: (hms) => hms.slice(0, 5),
  fmtNum: (x) => String(x),
  fmtTick: (d, days) => `${d.slice(5)}/${days}`,
};

/** A daily row as GET /stats gives it (only the fields the screen reads). */
function row(date, { complete = true, bed = "19:30:00", wake = "06:30:00", night = 600, naps = 120, wakings = 2 } = {}) {
  return { date, complete, bedtime: bed, wake_time: wake, night_sleep_min: night, nap_min_total: naps, night_wakings: wakings };
}

function centers() {
  const mm = (mean, median) => ({ mean, median });
  return {
    bedtime: mm("19:40:00", "19:30:00"),
    wake_time: mm("06:20:00", "06:30:00"),
    night_sleep_min: mm(610, 600),
    night_wakings: mm(1.8, 2),
    longest_stretch_min: mm(300, 290),
    naps_count: mm(2.5, 3),
    nap_min_total: mm(115, 120),
    total_sleep_min: mm(725, 720),
  };
}

/** A 7-day window ending 7 Dec with rows on 5 of its days (3 Dec missing, 1 Dec missing). */
function weekStats(overrides = {}) {
  const daily = [
    row("2026-12-02", { complete: false, naps: 30 }),
    row("2026-12-04", { night: 640, naps: 90, wakings: 1 }),
    row("2026-12-05", { bed: "23:50:00" }),
    row("2026-12-06", { bed: "00:10:00", wakings: 4 }),
    row("2026-12-07"),
  ];
  return {
    days: 7,
    summary: { days: 7, start: "2026-12-01", end: "2026-12-07", complete_days: 4, days_with_data: 5 },
    centers: centers(),
    daily,
    ...overrides,
  };
}

const TYPICAL = {
  band_id: "m6_8", min_months: 6, max_months: 9,
  total_sleep_min: { min: 720, max: 960 }, total_sleep_evidence: "guideline",
  bedtime_from: "18:30:00", bedtime_to: "20:00:00",
  naps_per_day: { min: 2, max: 3 }, schedule_evidence: "convention", needs_review: true,
};

const chart = (built, key) => built.charts.find((c) => c.key === key);
const dashed = (c) => c.layout.shapes.filter((s) => s.type === "line");
const bands = (c) => c.layout.shapes.filter((s) => s.type === "rect");

test("helpers: window days, clock circles, tick spacing", async () => {
  const m = await import(TRENDS_JS);
  assert.deepEqual(m.windowDates("2026-02-27", "2026-03-02"), ["2026-02-27", "2026-02-28", "2026-03-01", "2026-03-02"]);
  // Bedtimes from noon: 23:50 is 710, 00:10 is 730 (20 minutes later, not a day apart).
  assert.equal(m.clockMin("23:50:00", m.BEDTIME_CUT_H), 710);
  assert.equal(m.clockMin("00:10:00", m.BEDTIME_CUT_H), 730);
  assert.equal(m.clockMin("06:30:00", m.MORNING_CUT_H), 390);
  assert.equal(m.clockMin(null, 0), null);
  assert.equal(m.minClock(730, m.BEDTIME_CUT_H), "00:10:00");
  assert.equal(m.minClock(m.clockMin("19:05:00", 12), 12), "19:05:00");
  const days30 = m.windowDates("2026-11-08", "2026-12-07");
  const ticks = m.tickDates(days30);
  assert.equal(ticks.at(-1), "2026-12-07"); // the newest day always has its label
  assert.equal(ticks.length, 5); // one a week
  assert.equal(m.tickDates(days30.slice(-7)).length, 7);
  const ticks14 = m.tickDates(days30.slice(-14));
  assert.equal(ticks14.length, 5); // every 3rd day (#220: 7 labels touched at 360 px)
  assert.equal(ticks14.at(-1), "2026-12-07");
  assert.deepEqual(ticks14, ["2026-11-25", "2026-11-28", "2026-12-01", "2026-12-04", "2026-12-07"]);
});

test("no completed night: nothing to draw", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  const empty = { days: 7, summary: null, centers: null, daily: [] };
  assert.equal(buildTrends(empty, TYPICAL, { ...OPTS, center: "median" }), null);
});

test("bars and dots are the daily rows' values, one slot per sleep day", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  const built = buildTrends(weekStats(), null, { ...OPTS, center: "median" });
  assert.deepEqual(built.charts.map((c) => c.key), ["sleep", "bedtime", "wake", "wakings"]);
  assert.equal(built.complete, 4);
  assert.equal(built.enough, true);

  const sleep = chart(built, "sleep");
  const [night, naps] = sleep.data;
  assert.equal(night.x.length, 7);
  assert.equal(sleep.layout.barmode, "stack");
  // 1 Dec and 3 Dec have no row: empty, never a zero bar.
  assert.deepEqual(night.y, [null, 600, null, 640, 600, 600, 600]);
  assert.deepEqual(naps.y, [null, 30, null, 90, 120, 120, 120]);
  // The incomplete day (2 Dec) and the missing ones are faded.
  assert.deepEqual(night.marker.opacity, [0.4, 0.4, 0.4, 1, 1, 1, 1]);

  const bed = chart(built, "bedtime").data[0];
  assert.deepEqual(bed.y, [null, 450, null, 450, 710, 730, 450]); // minutes after noon
  const wakings = chart(built, "wakings").data[0];
  assert.deepEqual(wakings.y, [null, 2, null, 1, 2, 4, 2]);
  // Tap-up boxes carry the formatted values too.
  assert.deepEqual(night.customdata[3], ["12-04/0", "640min"]);
  assert.deepEqual(bed.customdata[5], ["12-06/0", "00:10"]);
});

test("the dashed line is the API's median or mean, switched by the toggle", async () => {
  const { buildTrends, clockMin } = await import(TRENDS_JS);
  const med = buildTrends(weekStats(), null, { ...OPTS, center: "median" });
  const mean = buildTrends(weekStats(), null, { ...OPTS, center: "mean" });
  assert.equal(dashed(chart(med, "sleep"))[0].y0, 720);
  assert.equal(dashed(chart(mean, "sleep"))[0].y0, 725);
  assert.equal(dashed(chart(med, "bedtime"))[0].y0, clockMin("19:30:00", 12));
  assert.equal(dashed(chart(mean, "bedtime"))[0].y0, clockMin("19:40:00", 12));
  assert.equal(dashed(chart(med, "wake"))[0].y0, clockMin("06:30:00", 0));
  assert.equal(dashed(chart(mean, "wakings"))[0].y0, 1.8);
  // The same number is written above the chart, so it isn't only on the line.
  assert.match(chart(med, "sleep").center, /^card\.typicalMedian/);
  assert.match(chart(med, "sleep").center, /720min/);
  assert.match(chart(mean, "wakings").center, /^card\.typicalMean.*1\.8/);
  assert.match(chart(mean, "bedtime").center, /19:40/);
});

test("too few complete days: no line and no average, only the dots", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  const stats = weekStats({ summary: { ...weekStats().summary, complete_days: 2 } });
  const built = buildTrends(stats, TYPICAL, { ...OPTS, center: "median" });
  assert.equal(built.enough, false);
  for (const c of built.charts) {
    assert.equal(dashed(c).length, 0, c.key);
    assert.equal(c.center, "", c.key);
  }
  assert.deepEqual(chart(built, "sleep").data[0].y.filter((v) => v != null).length, 5);
});

test("the typical range is drawn only when the API gave one", async () => {
  const { buildTrends, clockMin } = await import(TRENDS_JS);
  const without = buildTrends(weekStats(), null, { ...OPTS, center: "median" });
  for (const c of without.charts) {
    assert.equal(bands(c).length, 0, c.key);
    assert.equal(c.band, "", c.key);
  }
  const withRange = buildTrends(weekStats(), TYPICAL, { ...OPTS, center: "median" });
  const sleepBand = bands(chart(withRange, "sleep"))[0];
  assert.deepEqual([sleepBand.y0, sleepBand.y1], [720, 960]);
  assert.equal(sleepBand.layer, "below");
  const bedBand = bands(chart(withRange, "bedtime"))[0];
  assert.deepEqual([bedBand.y0, bedBand.y1], [clockMin("18:30:00", 12), clockMin("20:00:00", 12)]);
  // No band where the age bands have no value: wake-up time and wakings.
  assert.equal(bands(chart(withRange, "wake")).length, 0);
  assert.equal(bands(chart(withRange, "wakings")).length, 0);
  // Labelled with the age and the kind of source, never as a target.
  const label = chart(withRange, "sleep").band;
  assert.match(label, /^trends\.band/);
  assert.match(label, /trends\.age\{\\"from\\":6,\\"to\\":8\}/);
  assert.match(label, /trends\.evidence\.guideline/);
  assert.match(chart(withRange, "bedtime").band, /trends\.evidence\.convention/);
  // The axis reaches the top of the band, so the band is never cut off.
  assert.ok(chart(withRange, "sleep").layout.yaxis.range[1] >= 960);
});

test("phone settings: no zoom or pan, a fixed height", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  for (const c of buildTrends(weekStats(), TYPICAL, { ...OPTS, center: "median" }).charts) {
    assert.equal(c.layout.dragmode, false, c.key);
    assert.equal(c.layout.xaxis.fixedrange, true, c.key);
    assert.equal(c.layout.yaxis.fixedrange, true, c.key);
    assert.equal(c.layout.height, 180, c.key);
  }
});

test("a night with no wakings is labelled 0, a missing day is not (QA note C)", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  const stats = weekStats();
  stats.daily[3] = { ...stats.daily[3], night_wakings: 0 }; // 6 Dec
  const [bars, zeros] = chart(buildTrends(stats, null, { ...OPTS, center: "median" }), "wakings").data;
  assert.deepEqual(bars.y, [null, 2, null, 1, 2, 0, 2]);
  assert.equal(zeros.mode, "text");
  assert.deepEqual(zeros.y, [null, null, null, null, null, 0, null]);
  assert.deepEqual(zeros.text, ["", "", "", "", "", "0", ""]);
  assert.equal(zeros.hoverinfo, "skip");
});

test("the newest day's label has room on the right", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  for (const c of buildTrends(weekStats(), null, { ...OPTS, center: "median" }).charts) {
    assert.ok(c.layout.margin.r >= 18, c.key);
  }
});

test("faded is true only when a logged day is incomplete", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  assert.equal(buildTrends(weekStats(), null, { ...OPTS, center: "median" }).faded, true);
  const allComplete = weekStats();
  allComplete.daily = allComplete.daily.map((r) => ({ ...r, complete: true }));
  // Days with nothing logged (1 and 3 Dec) draw nothing, so they don't count.
  assert.equal(buildTrends(allComplete, null, { ...OPTS, center: "median" }).faded, false);
});

test("day labels stay level (not tilted)", async () => {
  const { buildTrends } = await import(TRENDS_JS);
  for (const c of buildTrends(weekStats(), null, { ...OPTS, center: "median" }).charts) {
    assert.equal(c.layout.xaxis.tickangle, 0, c.key);
  }
});

// ---- the night / nap gap (#315, #324 point 2 option A) ----

test("night and nap bars have a thin gap in the page's background colour", async () => {
  const { buildTrends, COLORS } = await import(TRENDS_JS);
  const day = chart(buildTrends(weekStats(), null, { ...OPTS, center: "median" }), "sleep");
  for (const bar of day.data) {
    assert.equal(bar.marker.line.color, COLORS.bg);
    assert.ok(bar.marker.line.width > 0 && bar.marker.line.width <= 2);
  }
  // At night the page's own background (opts.colors), not the day one.
  const night = chart(buildTrends(weekStats(), null, { ...OPTS, center: "median", colors: { bg: "#0c0a09" } }), "sleep");
  assert.deepEqual(night.data.map((b) => b.marker.line.color), ["#0c0a09", "#0c0a09"]);
  // The bars' own colours are the page's chart colours (the darker night grey of #324 by day).
  assert.equal(day.data[0].marker.color, COLORS.night);
  assert.equal(day.data[1].marker.color, COLORS.naps);
});

// ---- the headline (#315): this week vs last week, from GET /stats/compare ----

/** A change as GET /stats/compare gives it. */
const change = (metric, direction, diff, kind = "minutes") => ({ metric, kind, direction, diff });
/** GET /stats/compare's `week`, with the vs-last-week changes and a 30-day comparison after. */
function compareWeek(changes, { enough = true, complete = 6, min = 4 } = {}) {
  return {
    start: "2026-12-01", end: "2026-12-07", days: 7, complete_days: complete, min_complete_days: min,
    comparisons: [
      { against: "previous_week", start: "2026-11-24", end: "2026-11-30", days: 7, complete_days: 6, enough_data: enough, changes: enough ? changes : [] },
      // The 30-day comparison never makes the headline, whatever it says.
      { against: "last_30_days", start: "2026-11-01", end: "2026-11-30", days: 30, complete_days: 25, enough_data: true, changes: [change("bedtime", "up", 90)] },
    ],
  };
}
// The phrase of one change: the screen passes the card's own (changeText in app.js).
const HOPTS = {
  phrase: (ch) => `${ch.metric}.${ch.direction}(${Math.abs(ch.diff)})`,
  translate: (key) => `<${key}>`,
};

test("headline: two ups make the large line; the rest is about the same", async () => {
  const { buildHeadline } = await import(TRENDS_JS);
  const h = buildHeadline(compareWeek([
    change("bedtime", "same", 5), change("night_sleep_min", "up", 48),
    change("wake_time", "up", 30), change("night_wakings", "same", 0.2, "count"),
  ]), HOPTS);
  // In the server's order, with its sizes as sent.
  assert.equal(h.big, "night_sleep_min.up(48). wake_time.up(30).");
  assert.equal(h.small, "<trends.headlineRest>.");
  // The small label above says what the changes are against (#355).
  assert.equal(h.label, "<trends.headlineCompared>");
});

test("headline: further changes go on the small line, before 'everything else'", async () => {
  const { buildHeadline } = await import(TRENDS_JS);
  const h = buildHeadline(compareWeek([
    change("bedtime", "down", 20), change("wake_time", "up", 30),
    change("night_wakings", "up", 0.5, "count"), change("nap_min_total", "same", 4),
  ]), HOPTS);
  assert.equal(h.big, "bedtime.down(20). wake_time.up(30).");
  assert.equal(h.small, "night_wakings.up(0.5). <trends.headlineRest>.");
});

test("headline: one down, the rest the same", async () => {
  const { buildHeadline } = await import(TRENDS_JS);
  const h = buildHeadline(compareWeek([
    change("bedtime", "same", 3), change("night_sleep_min", "down", 35), change("wake_time", "same", 2),
  ]), HOPTS);
  assert.equal(h.big, "night_sleep_min.down(35).");
  assert.equal(h.small, "<trends.headlineRest>.");
  assert.equal(h.label, "<trends.headlineCompared>");
});

test("headline: nothing moved says 'about the same as last week'", async () => {
  const { buildHeadline } = await import(TRENDS_JS);
  const h = buildHeadline(compareWeek([change("bedtime", "same", 3), change("wake_time", "same", 2), change("night_sleep_min", null, null)]), HOPTS);
  assert.equal(h.big, "<trends.headlineSame>");
  assert.equal(h.small, "");
  // "About the same as last week" already names last week: no label, so it's said once (#355).
  assert.equal(h.label, "");
});

test("headline: hidden without enough to compare, or when the request failed", async () => {
  const { buildHeadline } = await import(TRENDS_JS);
  // Last week had too few complete days (enough_data false).
  assert.equal(buildHeadline(compareWeek([change("bedtime", "up", 30)], { enough: false }), HOPTS), null);
  // This week has too few complete days.
  assert.equal(buildHeadline(compareWeek([change("bedtime", "up", 30)], { complete: 3 }), HOPTS), null);
  // No completed night yet (week null), or the request failed (the screen passes null).
  assert.equal(buildHeadline(null, HOPTS), null);
  // No vs-last-week comparison at all.
  assert.equal(buildHeadline({ ...compareWeek([]), comparisons: [] }, HOPTS), null);
});
