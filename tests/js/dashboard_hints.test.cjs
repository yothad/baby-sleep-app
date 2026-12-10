// "Some days look incomplete" on the dashboard card (#36), run in node with the real
// hintsHtml() from app.js and the real English strings. The server decides every hint
// (GET /stats/hints, tested in tests/test_stats_hints.py); this checks only the wording:
//   - nothing to say (or the hints didn't load) -> no block at all;
//   - a long time awake names the day, the stretch and the usual limit for the age;
//   - an automatic stop says nap or night; an open sleep past its limit reads as stopped too
//     (the consultant's log shows it stopped, #176);
//   - a parent is told how to fix a stop and gets the footer; a consultant (can't edit) not;
//   - hints from both lists are in day order, oldest first;
//   - a malformed answer gives no block instead of throwing (the card must still show).
// Run by tests/test_dashboard_hints_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");
const EN = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "en.json"), "utf8"));

/** Source of a top-level `function name` in app.js (as in the other node tests). */
function topLevel(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}
/** A one-line top-level `const name = ...;` from app.js. */
function constLine(name) {
  const m = new RegExp(`^const ${name} = .*;$`, "m").exec(APP_JS);
  assert.ok(m, `const ${name} not found in app.js`);
  return m[0];
}

const CODE = [
  constLine("fmtSleepDay"),
  ...["escapeHtml", "fmtDur", "hintsHtml"].map(topLevel),
  "globalThis.hintsHtml = hintsHtml;",
].join("\n");

/** t() over the real en.json, filling {placeholders} like i18n.js. */
function t(key, vars = {}) {
  assert.ok(key in EN, `missing string ${key}`);
  return EN[key].replace(/\{(\w+)\}/g, (_, k) => String(vars[k]));
}

function load() {
  const ctx = { t, locale: () => "en-GB", Date, Math, String, document: undefined };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return ctx.hintsHtml;
}
const items = (html) => [...html.matchAll(/<li>([^<]*)<\/li>/g)].map((m) => m[1]);
const none = { long_awake: [], auto_stopped: [] };
const stop = (o) => ({ sleep_id: "x", start_at: "", end_at: "", night: false, running: false, ...o });

test("no block when there is nothing to say or the hints failed to load", () => {
  const hintsHtml = load();
  assert.equal(hintsHtml(null), "");
  assert.equal(hintsHtml(none), "");
});

test("a long time awake names the day, the stretch and the usual limit", () => {
  const html = load()({ ...none, long_awake: [{ date: "2026-11-28", longest_awake_min: 570, usual_max_min: 330 }] }, { canEdit: true, baby: "Gili" });
  assert.match(html, /Some days look incomplete/);
  assert.deepEqual(items(html), ["Sat 28 Nov: awake 9h 30m in one stretch (usually up to 5h 30m). A sleep may be missing from the log."]);
  assert.match(html, /Fixing these in the log/);
});

const PARENT = { canEdit: true, baby: "Gili" };
const FIX = " Tap it in the log to set when Gili woke up.";

test("automatic stops say nap or night; a parent is told how to fix them", () => {
  const html = load()({
    ...none,
    auto_stopped: [
      stop({ date: "2026-12-01", minutes: 180 }),
      stop({ date: "2026-12-02", minutes: 810, night: true }),
      stop({ date: "2026-12-03", minutes: 180, running: true }),
    ],
  }, PARENT);
  assert.deepEqual(items(html), [
    `Tue 1 Dec: a nap was stopped automatically after 3h 00m, so its end time is a guess.${FIX}`,
    `Wed 2 Dec: the night was stopped automatically after 13h 30m, so its end time is a guess.${FIX}`,
    `Thu 3 Dec: a nap was stopped automatically after 3h 00m, so its end time is a guess.${FIX}`,
  ]);
  assert.match(html, /Fixing these in the log/);
});

test("a consultant gets the facts only: no how-to, no footer", () => {
  const html = load()({ ...none, auto_stopped: [stop({ date: "2026-12-03", minutes: 180, running: true })] }, { canEdit: false });
  assert.deepEqual(items(html), ["Thu 3 Dec: a nap was stopped automatically after 3h 00m, so its end time is a guess."]);
  assert.doesNotMatch(html, /Fixing these|Tap it/);
});

test("both kinds together, oldest day first", () => {
  const html = load()({
    long_awake: [{ date: "2026-11-30", longest_awake_min: 400, usual_max_min: 330 }, { date: "2026-12-02", longest_awake_min: 340, usual_max_min: 330 }],
    auto_stopped: [stop({ date: "2026-12-01", minutes: 180 })],
  }, PARENT);
  assert.deepEqual(items(html).map((s) => s.slice(0, 9)), ["Mon 30 No", "Tue 1 Dec", "Wed 2 Dec"]);
});

test("a malformed answer gives no block instead of throwing", () => {
  const hintsHtml = load();
  assert.equal(hintsHtml({ long_awake: null }, PARENT), "");
  assert.equal(hintsHtml({}, PARENT), "");
  assert.equal(hintsHtml("oops", PARENT), "");
});
