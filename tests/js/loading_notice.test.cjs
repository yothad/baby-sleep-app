// The loading screen while the server wakes up (#137), run in node with a fake page.
//
// The real code from app.js (startLoadingNotice, stopLoadingNotice) runs in a small sandbox with
// fake timers. It checks:
//   - at first only the logo shows: no text, no "Try again" (a normal start is quick, and a
//     flash of text would look jumpy);
//   - after LOADING_SLOW_MS the "waking up the server" line appears;
//   - after LOADING_STUCK_MS the line says it's taking longer than usual and "Try again" shows;
//   - opening any other screen stops both timers, so nothing changes behind it later.
// Run by tests/test_loading_notice.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` in app.js (see offline_retry.test.cjs). */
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
  ...["LOADING_SLOW_MS", "LOADING_STUCK_MS", "loadingNotice"].map(constLine),
  ...["startLoadingNotice", "stopLoadingNotice"].map(topLevel),
  "globalThis.app = { startLoadingNotice, stopLoadingNotice, LOADING_SLOW_MS, LOADING_STUCK_MS };",
].join("\n");

const WORDS = { "loading.slow": "Waking up the server…", "loading.stuck": "Taking longer than usual." };

/** A fresh sandbox: the loading screen's elements and fake timers that run on `advance(ms)`. */
function sandbox() {
  const els = {
    "loading-text": { hidden: true, textContent: WORDS["loading.slow"] },
    "loading-retry": { hidden: true },
  };
  let now = 0;
  const timers = [];
  const ctx = {
    $: (id) => els[id],
    t: (key) => WORDS[key] ?? key,
    setTimeout: (fn, ms) => { timers.push({ fn, at: now + ms, done: false }); return timers.length - 1; },
    clearTimeout: (id) => { if (id != null && timers[id]) timers[id].done = true; },
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  const advance = (ms) => {
    now += ms;
    for (const x of timers) if (!x.done && x.at <= now) { x.done = true; x.fn(); }
  };
  const live = () => timers.filter((x) => !x.done);
  return { app: ctx.app, els, advance, live };
}

test("a quick start shows only the logo", () => {
  const s = sandbox();
  s.app.startLoadingNotice();
  s.advance(s.app.LOADING_SLOW_MS - 1);
  assert.equal(s.els["loading-text"].hidden, true);
  assert.equal(s.els["loading-retry"].hidden, true);
});

test("the slow wait is a couple of seconds and the stuck one about a minute", () => {
  const s = sandbox();
  assert.ok(s.app.LOADING_SLOW_MS >= 1000 && s.app.LOADING_SLOW_MS <= 5000);
  assert.ok(s.app.LOADING_STUCK_MS >= 45000 && s.app.LOADING_STUCK_MS <= 90000);
});

test("after a couple of seconds it says the server is waking up", () => {
  const s = sandbox();
  s.app.startLoadingNotice();
  s.advance(s.app.LOADING_SLOW_MS);
  assert.equal(s.els["loading-text"].hidden, false);
  assert.equal(s.els["loading-text"].textContent, WORDS["loading.slow"]);
  assert.equal(s.els["loading-retry"].hidden, true, "no Try again yet: the server is still waking");
});

test("after about a minute it offers Try again", () => {
  const s = sandbox();
  s.app.startLoadingNotice();
  s.advance(s.app.LOADING_STUCK_MS);
  assert.equal(s.els["loading-text"].hidden, false);
  assert.equal(s.els["loading-text"].textContent, WORDS["loading.stuck"]);
  assert.equal(s.els["loading-retry"].hidden, false);
});

test("another screen opening stops both timers", () => {
  const s = sandbox();
  s.app.startLoadingNotice();
  s.app.stopLoadingNotice();
  assert.equal(s.live().length, 0);
  s.advance(s.app.LOADING_STUCK_MS);
  assert.equal(s.els["loading-text"].hidden, true);
  assert.equal(s.els["loading-retry"].hidden, true);
});

test("stopping before starting does nothing", () => {
  const s = sandbox();
  s.app.stopLoadingNotice();
  assert.equal(s.live().length, 0);
});

test("the waits count from when the app was opened, not from when app.js ran", () => {
  // With the server asleep the service worker waits ~3 s before it opens the saved page, so
  // app.js starts late: the line must then show at once, not 2.5 s later.
  const s = sandbox();
  s.app.startLoadingNotice(3000);
  s.advance(0);
  assert.equal(s.els["loading-text"].hidden, false);
  assert.equal(s.els["loading-retry"].hidden, true);
  s.advance(s.app.LOADING_STUCK_MS - 3000 - 1);
  assert.equal(s.els["loading-retry"].hidden, true);
  s.advance(1);
  assert.equal(s.els["loading-retry"].hidden, false);
});

test("app.js starting just after opening still waits the rest of the time", () => {
  const s = sandbox();
  s.app.startLoadingNotice(1000);
  s.advance(s.app.LOADING_SLOW_MS - 1000 - 1);
  assert.equal(s.els["loading-text"].hidden, true);
  s.advance(1);
  assert.equal(s.els["loading-text"].hidden, false);
});
