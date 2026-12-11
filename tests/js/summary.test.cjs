// The weekly summary page (#23), run in node: src/baby_sleep/static/summary.js.
//
// summaryRows only places the API's numbers in the table, and the text / mailto helpers
// only wrap them for the phone's mail app or share sheet:
//   - each cell is the summary field of its week (medians for clock times and the longest
//     stretch, means for the rest), as GET /stats?days=7 gives them;
//   - a week with too few complete days shows "–", never a misleading average, and its
//     "n of 7" count instead;
//   - "Send by email" goes to current members only (not an ended consultant, not oneself);
//   - the mailto: link stays under the length mail apps accept, shortened by whole lines.
// Run by tests/test_weekly_summary_js.py (skipped where node is missing).

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const SUMMARY_JS = pathToFileURL(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "summary.js")).href;

const OPTS = {
  minComplete: 3,
  translate: (key, vars = {}) => `${key}${Object.keys(vars).length ? JSON.stringify(vars) : ""}`,
  fmtDur: (m) => `${m}min`,
  fmtHm: (hms) => hms.slice(0, 5),
  fmtNum: (x) => String(x),
};

/** A WindowSummary as GET /stats/weekly gives it (the fields the page reads). */
function week(start, end, over = {}) {
  return {
    days: 7, start, end, days_with_data: 7, complete_days: 6,
    bedtime_median: "19:30:00", wake_median: "06:40:00", night_sleep_mean_min: 640,
    wakings_mean: 1.4, naps_mean: 2.5, nap_total_mean_min: 150, longest_stretch_median_min: 300,
    total_sleep_mean_min: 790,
    ...over,
  };
}

function data(over = {}) {
  return {
    this_week: week("2026-11-23", "2026-11-29"),
    previous_week: week("2026-11-16", "2026-11-22", {
      bedtime_median: "19:10:00", wake_median: "06:20:00", night_sleep_mean_min: 610,
      wakings_mean: 2, naps_mean: 3, nap_total_mean_min: 170, longest_stretch_median_min: 240,
      complete_days: 5,
    }),
    changes: null,
    comments: [],
    ...over,
  };
}

test("every cell is its week's summary value", async () => {
  const { summaryRows } = await import(SUMMARY_JS);
  const table = summaryRows(data(), OPTS);
  const byKey = Object.fromEntries(table.rows.map((r) => [r.key, [r.current, r.previous]]));
  assert.deepEqual(byKey, {
    bedtime: ["19:30", "19:10"],
    wake_time: ["06:40", "06:20"],
    night_sleep: ["640min", "610min"],
    wakings: ["1.4", "2"],
    naps: ['card.napsValue{"n":"2.5","dur":"150min"}', 'card.napsValue{"n":"3","dur":"170min"}'],
    longest: ["300min", "240min"],
  });
  assert.deepEqual(table.rows.map((r) => r.label), [
    "card.bedtime", "card.wokeUp", "card.nightSleep", "card.wakings", "weekly.naps", "card.longest",
  ]);
  assert.deepEqual(table.complete, {
    current: 'weekly.completeValue{"n":6,"days":7}',
    previous: 'weekly.completeValue{"n":5,"days":7}',
  });
  assert.equal(table.sparse, false);
});

test("a sparse week shows no averages, only its complete-day count", async () => {
  const { summaryRows, NONE } = await import(SUMMARY_JS);
  const d = data();
  d.previous_week.complete_days = 2;
  const table = summaryRows(d, OPTS);
  assert.ok(table.rows.every((r) => r.previous === NONE), JSON.stringify(table.rows));
  assert.ok(table.rows.every((r) => r.current !== NONE));
  assert.equal(table.complete.previous, 'weekly.completeValue{"n":2,"days":7}');
  assert.equal(table.sparse, true);
  // Exactly the minimum is enough.
  d.previous_week.complete_days = 3;
  assert.equal(summaryRows(d, OPTS).sparse, false);
});

test("a value missing all week is a dash, not zero", async () => {
  const { summaryRows, NONE } = await import(SUMMARY_JS);
  const d = data();
  d.this_week.wake_median = null;
  const row = summaryRows(d, OPTS).rows.find((r) => r.key === "wake_time");
  assert.equal(row.current, NONE);
});

test("nothing before the first completed night", async () => {
  const { summaryRows } = await import(SUMMARY_JS);
  assert.equal(summaryRows({ this_week: null, previous_week: null, changes: null, comments: [] }, OPTS), null);
});

test("email goes to current members, not an ended consultant or the sender", async () => {
  const { recipients } = await import(SUMMARY_JS);
  const members = [
    { email: "me@example.com", has_access: true, is_me: true },
    { email: "partner@example.com", has_access: true, is_me: false },
    { email: "consultant@example.com", has_access: true, is_me: false },
    { email: "ended@example.com", has_access: false, is_me: false },
  ];
  assert.deepEqual(recipients(members), ["partner@example.com", "consultant@example.com"]);
  assert.deepEqual(recipients(null), []);
});

test("the text has every row, the changes and the comments", async () => {
  const { summaryRows, summaryText } = await import(SUMMARY_JS);
  const table = summaryRows(data(), OPTS);
  const text = summaryText(table, {
    title: "Gili: weekly summary", range: "23-29 Nov", translate: OPTS.translate,
    changes: ["Bedtime 20m later"], comments: ["Sun 29 Nov · Dana (parent): good night"], notes: [],
  });
  const lines = text.split("\n");
  assert.equal(lines[0], "Gili: weekly summary");
  assert.ok(lines.includes('weekly.textLine{"label":"card.bedtime","current":"19:30","previous":"19:10"}'));
  assert.ok(lines.includes("- Bedtime 20m later"));
  assert.equal(lines.at(-1), "Sun 29 Nov · Dana (parent): good night");
  const empty = summaryText(table, { title: "T", range: "R", translate: OPTS.translate, changes: [], comments: [], notes: [] });
  assert.equal(empty.split("\n").at(-1), "weekly.noComments");
  assert.ok(!empty.includes("week.vs.previous_week"));
});

test("mailto link: recipients, subject and body, CRLF line ends", async () => {
  const { mailtoHref } = await import(SUMMARY_JS);
  const href = mailtoHref({ to: ["a@example.com", "b+x@example.com"], subject: "Gili & week", body: "one\ntwo", shortened: "S" });
  assert.equal(href, "mailto:a@example.com,b%2Bx@example.com?subject=Gili%20%26%20week&body=one%0D%0Atwo");
  // Hebrew is percent-encoded too, and decodes back unchanged.
  const he = mailtoHref({ to: [], subject: "סיכום", body: "שבוע", shortened: "S" });
  assert.equal(decodeURIComponent(he.split("body=")[1]), "שבוע");
});

test("a long summary is shortened by whole lines to fit a mailto link", async () => {
  const { mailtoHref, MAILTO_MAX } = await import(SUMMARY_JS);
  const body = Array.from({ length: 200 }, (_, i) => `line ${i} ${"x".repeat(20)}`).join("\n");
  const href = mailtoHref({ to: ["a@example.com"], subject: "s", body, shortened: "(shortened)" });
  assert.ok(href.length <= MAILTO_MAX, href.length);
  const lines = decodeURIComponent(href.split("body=")[1]).split("\r\n");
  assert.equal(lines.at(-1), "(shortened)");
  assert.equal(lines[0], `line 0 ${"x".repeat(20)}`);
  // Every kept line is whole.
  for (const l of lines.slice(0, -2)) assert.match(l, /^line \d+ x{20}$/);
});
