// The "can't reach the server" screen after a retry (#99), run in node with a fake page.
//
// The real offline code from app.js (showOffline, retryOffline, stopOfflineRetry) runs in a
// small sandbox with fake timers. It checks:
//   - the screen opens with an empty status line;
//   - a retry shows "Connecting…"; when it fails, "Still can't connect" stays on screen
//     instead of an empty line, and the button works again;
//   - the automatic retries keep their schedule (3 s, then 6 s, 12 s, ... up to 30 s), and a
//     failed automatic retry says "Still can't connect" too (same function, same words);
//   - a retry that gets through leaves the screen and stops the timer;
//   - a retry that throws (instead of showing the screen again) still resets the "retrying"
//     flag and the button, so a later, separate opening of the screen starts with an empty line.
// Run by tests/test_offline_boot.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` / `async function name` in app.js (see switch_baby_card.test.cjs). */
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
  constLine("offline"),
  // forgetFailedRefresh() is about supabase-js (tests/js/session_refresh.test.cjs); not signed in here.
  "const state = { sb: null };",
  ...["showOffline", "retryOffline", "stopOfflineRetry", "busy", "forgetFailedRefresh"].map(topLevel),
  "globalThis.app = { showOffline, retryOffline, offline };",
].join("\n");

/** A fresh sandbox: page elements, a show() that records the screen, fake timers. */
function sandbox() {
  const els = { "offline-status": { textContent: "" }, "offline-retry": { disabled: false } };
  const timers = [];
  const page = { view: null };
  const ctx = {
    $: (id) => els[id],
    t: (key) => ({ "offline.trying": "Connecting…", "offline.still": "Still can't connect" })[key] ?? key,
    // Like app.js's show(): any other screen stops the retries.
    show: (view) => { page.view = view; if (view !== "offline") ctx.stopOfflineRetry(); },
    setTimeout: (fn, ms) => { timers.push({ fn, ms, cleared: false }); return timers.length - 1; },
    clearTimeout: (id) => { if (id != null && timers[id]) timers[id].cleared = true; },
  };
  vm.createContext(ctx);
  vm.runInContext(`${CODE}\nglobalThis.stopOfflineRetry = stopOfflineRetry;`, ctx);
  const show = ctx.show;
  const status = () => els["offline-status"].textContent;
  const button = els["offline-retry"];
  const live = () => timers.filter((x) => !x.cleared);
  return { app: ctx.app, page, show, status, button, timers, live };
}

test("the screen opens with an empty status line", () => {
  const s = sandbox();
  s.app.showOffline(async () => {});
  assert.equal(s.page.view, "offline");
  assert.equal(s.status(), "");
});

test("a tap on Try again that fails says Still can't connect", async () => {
  const s = sandbox();
  let release;
  const failing = () => new Promise((r) => { release = r; }).then(() => s.app.showOffline(failing));
  s.app.showOffline(failing);
  const tap = s.app.retryOffline();
  assert.equal(s.status(), "Connecting…");
  assert.equal(s.button.disabled, true);
  release();
  await tap;
  assert.equal(s.page.view, "offline");
  assert.equal(s.status(), "Still can't connect");
  assert.equal(s.button.disabled, false, "the button works again");
});

test("automatic retries keep their schedule, and a failed one says Still can't connect too", async () => {
  const s = sandbox();
  const failing = async () => s.app.showOffline(failing);
  s.app.showOffline(failing);
  const delays = [];
  for (let i = 0; i < 6; i++) {
    const [timer] = s.live();
    assert.ok(timer, "a retry is scheduled");
    delays.push(timer.ms);
    await timer.fn();
    assert.equal(s.status(), "Still can't connect");
  }
  assert.deepEqual(delays, [3000, 6000, 12000, 24000, 30000, 30000]);
  assert.equal(s.live().length, 1, "one retry waiting, never several");
});

test("a retry that gets through leaves the screen and stops retrying", async () => {
  const s = sandbox();
  s.app.showOffline(async () => s.show("main"));
  await s.app.retryOffline();
  assert.equal(s.page.view, "main");
  assert.equal(s.live().length, 0);
});

test("a retry that throws still resets the flag and the button", async () => {
  const s = sandbox();
  s.app.showOffline(async () => { throw new Error("unexpected"); });
  await assert.rejects(s.app.retryOffline(), /unexpected/);
  assert.equal(s.app.offline.retrying, false, "the flag is reset in finally");
  assert.equal(s.button.disabled, false, "the button works again");
  // A later, separate opening of the screen is not a failed retry: the line starts empty.
  s.show("main");
  s.app.showOffline(async () => {});
  assert.equal(s.status(), "");
});
