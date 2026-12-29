// The helpers app.js and trends.js share (#129), run in node: src/baby_sleep/static/shared.js.
//   - noonUtc("YYYY-MM-DD") is 12:00 UTC on that date, so formatting it with timeZone "UTC"
//     prints that date (tests/test_shared_js.py runs this file in zones far east and west of
//     UTC too), and whole days added to it stay on the right dates across the month's end;
//   - typicalLine picks the mean or the median string by the switch and fills in the window's
//     days and the value, through the translate function it is given.
// Run by tests/test_shared_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const { t } = require("./helpers.cjs");

const SHARED_JS = pathToFileURL(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "shared.js")).href;
const load = () => import(SHARED_JS);

test("noonUtc is noon UTC on the given date", async () => {
  const { noonUtc } = await load();
  assert.equal(noonUtc("2026-12-04").toISOString(), "2026-12-04T12:00:00.000Z");
  assert.equal(noonUtc("2026-02-28").toISOString(), "2026-02-28T12:00:00.000Z");
});

test("noonUtc formatted in UTC prints the same date, whatever the process's own zone", async () => {
  const { noonUtc } = await load();
  const fmt = (d) => noonUtc(d).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
  assert.equal(fmt("2026-12-04"), "Fri 4 Dec");
  assert.equal(fmt("2026-03-27"), "Fri 27 Mar"); // Israel's clocks go forward that night
  assert.equal(fmt("2026-10-25"), "Sun 25 Oct"); // and back on this one
});

test("whole days added to noonUtc land on the next dates, across a month's end", async () => {
  const { noonUtc } = await load();
  const d = noonUtc("2026-02-27");
  const out = [];
  for (let i = 0; i < 4; i++) {
    out.push(d.toISOString().slice(0, 10));
    d.setUTCDate(d.getUTCDate() + 1);
  }
  assert.deepEqual(out, ["2026-02-27", "2026-02-28", "2026-03-01", "2026-03-02"]);
});

test("noonUtc of a date that isn't one is an invalid Date, as the written-out form was", async () => {
  const { noonUtc } = await load();
  assert.ok(Number.isNaN(noonUtc("").getTime()));
  assert.ok(Number.isNaN(noonUtc(undefined).getTime()));
});

test("typicalLine picks the median or the mean string and fills days and value", async () => {
  const { typicalLine } = await load();
  assert.equal(typicalLine(t, "median", 7, "11h 20m"), t("card.typicalMedian", { days: 7, value: "11h 20m" }));
  assert.equal(typicalLine(t, "mean", 14, "2"), t("card.typicalMean", { days: 14, value: "2" }));
  assert.notEqual(t("card.typicalMedian", { days: 7, value: "x" }), t("card.typicalMean", { days: 7, value: "x" }));
});

test("typicalLine passes the key and the values to the translate function it is given", async () => {
  const { typicalLine } = await load();
  const calls = [];
  const spy = (key, vars) => { calls.push([key, vars]); return "out"; };
  assert.equal(typicalLine(spy, "mean", 30, "1"), "out");
  assert.equal(typicalLine(spy, "anything else", 7, "2"), "out"); // not "mean": the median, the default
  assert.deepEqual(calls, [["card.typicalMean", { days: 30, value: "1" }], ["card.typicalMedian", { days: 7, value: "2" }]]);
});

// clockText (Yotam, 29 Dec): an hour is always "21:47", with a colon, whatever the phone's own
// locale data writes between the hour and the minutes. Some locales (and some phones' Hebrew)
// write "21.47"; Finnish and Danish do it in every engine, so they stand in for such a phone.
test("clockText puts a colon between hour and minutes, even where the locale writes a dot", async () => {
  const { clockText } = await load();
  const at = new Date("2026-12-29T19:47:00Z");
  const opts = { hour: "2-digit", minute: "2-digit", timeZone: "UTC" };
  assert.equal(new Intl.DateTimeFormat("fi", opts).format(at), "19.47"); // the problem
  assert.equal(clockText(at, "fi", opts), "19:47");
  assert.equal(clockText(at, "da", opts), "19:47");
  assert.equal(clockText(at, "he-IL", opts), "19:47");
  assert.equal(clockText(at, "he-IL", { ...opts, timeZone: "Asia/Jerusalem" }), "21:47");
});

test("clockText keeps the rest of the locale's own form (AM/PM, the date around it)", async () => {
  const { clockText } = await load();
  const at = new Date("2026-12-29T19:47:00Z");
  const opts = { hour: "2-digit", minute: "2-digit", timeZone: "UTC" };
  // (Spaces compared loosely: node may write the one before "PM" as a narrow no-break space.)
  const spaces = (s) => s.replace(/\s/g, " ");
  assert.equal(spaces(clockText(at, "en-US", opts)), spaces(new Intl.DateTimeFormat("en-US", opts).format(at)));
  const stamp = { ...opts, day: "numeric", month: "short" };
  assert.equal(spaces(clockText(at, "he-IL", stamp)), spaces(new Intl.DateTimeFormat("he-IL", stamp).format(at)));
  // A date's own dots stay ("29.12."); only the one between hour and minutes changes.
  const fiStamp = clockText(at, "fi", { ...opts, day: "numeric", month: "numeric" });
  assert.ok(fiStamp.endsWith("19:47") && fiStamp.includes("29.12"), fiStamp);
});
