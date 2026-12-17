// Night mode: which look the app uses at a given hour, run in node with the real functions
// from src/baby_sleep/static/nightmode.js.
//
// At night (20:00 up to, not including, 06:00 on the phone's clock) the app is shown in dim
// red and amber, so a look at the phone in a dark room is gentle on the eyes. The Account
// screen can also keep it always on, or off.
// Run by tests/test_night_mode.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const FILE = pathToFileURL(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "nightmode.js")).href;

test("the night is 20:00 to 06:00", async () => {
  const { NIGHT_START_H, NIGHT_END_H } = await import(FILE);
  assert.equal(NIGHT_START_H, 20);
  assert.equal(NIGHT_END_H, 6);
});

test("isNight: the edges of the night", async () => {
  const { isNight } = await import(FILE);
  assert.equal(isNight(19), false); // 19:59 is still day
  assert.equal(isNight(20), true); // 20:00
  assert.equal(isNight(23), true);
  assert.equal(isNight(0), true);
  assert.equal(isNight(5), true); // 05:59
  assert.equal(isNight(6), false); // 06:00
  assert.equal(isNight(12), false);
});

test("isNight: a night that doesn't cross midnight, and an empty one", async () => {
  const { isNight } = await import(FILE);
  assert.equal(isNight(2, 1, 5), true);
  assert.equal(isNight(5, 1, 5), false);
  assert.equal(isNight(0, 1, 5), false);
  assert.equal(isNight(3, 4, 4), false); // start = end: never night
});

test("themeFor: automatic follows the clock, on and off don't", async () => {
  const { themeFor } = await import(FILE);
  assert.equal(themeFor("auto", 22), "night");
  assert.equal(themeFor("auto", 12), "day");
  assert.equal(themeFor("on", 12), "night");
  assert.equal(themeFor("on", 22), "night");
  assert.equal(themeFor("off", 22), "day");
  assert.equal(themeFor("off", 12), "day");
});

test("normalMode: anything that isn't a known choice is automatic", async () => {
  const { normalMode, MODES } = await import(FILE);
  assert.deepEqual(MODES, ["auto", "on", "off"]);
  for (const m of MODES) assert.equal(normalMode(m), m);
  for (const junk of [null, undefined, "", "ON", "dark", 1]) assert.equal(normalMode(junk), "auto");
  const { themeFor } = await import(FILE);
  assert.equal(themeFor(null, 22), "night"); // nothing saved yet: automatic
});

test("buildTrends draws with the colours it is given", async () => {
  const { buildTrends, COLORS } = await import(FILE.replace("nightmode.js", "trends.js"));
  const days = ["2026-12-01", "2026-12-02", "2026-12-03"];
  const stats = {
    days: 7,
    summary: { days: 7, start: "2026-12-01", end: "2026-12-07", complete_days: 3, days_with_data: 3 },
    centers: { night_sleep_min: { mean: 600, median: 600 } },
    daily: days.map((date) => ({ date, complete: true, bedtime: "19:30:00", wake_time: "06:30:00",
      night_sleep_min: 600, nap_min_total: 120, night_wakings: 1 })),
  };
  const opts = { minComplete: 3, translate: (k) => k, fmtDur: String, fmtHm: String, fmtNum: String, fmtTick: String };
  const night = "#7c3b3b";
  const plain = JSON.stringify(buildTrends(stats, null, opts));
  const red = JSON.stringify(buildTrends(stats, null, { ...opts, colors: { night, grid: "#2a1a16" } }));
  assert.ok(plain.includes(COLORS.night) && !plain.includes(night));
  assert.ok(red.includes(night) && !red.includes(COLORS.night) && !red.includes(COLORS.grid));
  assert.ok(red.includes(COLORS.naps)); // a colour that wasn't given keeps the day value
});
