// The big button sends the phone's tap time and retries once (#16), run in node with a fake
// page and a fake server that keeps the rules of services/sleep.py (its own clock, which may
// differ from the phone's).
//
// The real functions from app.js (onBigButton, saveTap, sendTap, tapThatLanded, cancelTap,
// logStartOrStop, toastLogged, toast, refreshStatus, renderStatus, selectBaby, apiFetch, ...)
// run in a small sandbox. It checks:
//   - SLEEP and WAKE UP send the tap time as `at`, also when the answer is slow (the time is
//     taken at the tap, not when the answer arrives);
//   - a temporary failure (503, no answer, a timeout) says "Couldn't save — trying again…" and
//     retries once, 3 s later, with the same time; a second failure says "Not saved. Tap again."
//     and leaves the button usable; no third request;
//   - no retry after a 409 (already sleeping / not sleeping) or a 422;
//   - the first request reached the server and only its answer was lost: the retry's 409 is
//     recognised as this tap (newest sleep at exactly the tap time), so it counts as saved;
//     a 409 for a sleep with another time (the other parent) is shown as the server's message;
//   - no second tap while a tap is being saved or waits to retry (button disabled, taps ignored,
//     also after a status reload meanwhile);
//   - a baby switch, another screen or signing out cancels the retry;
//   - a phone clock that runs fast: the server refuses the future time, the tap is sent again
//     without one (the server's "now") and is logged;
//   - the #117 Undo is still offered after a SLEEP → WAKE UP double tap, with its real length;
//   - apiFetch's timeout gives up on a request that doesn't answer (status 0, temporary).
// Run by tests/test_tap_time_retry.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` / `async function name` / `class name` in app.js
 *  (see switch_baby_card.test.cjs): from its first line to the first `}` at the start of a line. */
function topLevel(name, kind = "function") {
  const start = new RegExp(`^(?:async\\s+)?${kind}\\s+${name}\\b`, "m").exec(APP_JS);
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
  topLevel("ApiError", "class"),
  ...["latestRequest", "STATUS_RETRY_MS", "UNDO_MS", "MISTAP_MINUTES", "TAP_RETRY_MS", "TAP_TIMEOUT_MS",
    "TAP_MAX_AGE_MS", "CLOCK_REFUSALS", "ALREADY_SLEEPING"].map(constLine),
  ...["toast", "startRequest", "refreshStatus", "hideEarlierLink", "stopStatusRetry", "showStatusFailed",
    "renderStatus", "stopTimer", "logStartOrStop", "toastLogged", "isMistap", "undoMistap", "onBigButton",
    "saveTap", "sendTap", "tapThatLanded", "cancelTap", "isTemporary", "selectBaby", "hideUndo", "apiFetch"].map((n) => topLevel(n)),
  "globalThis.app = { ApiError, onBigButton, refreshStatus, selectBaby, cancelTap, apiFetch, TAP_RETRY_MS, TAP_TIMEOUT_MS };",
].join("\n");

/** A page element with just what these functions touch, children included (the toast). */
function element(tag = "div", id = "") {
  const classes = new Set();
  const listeners = {};
  let text = "";
  return {
    tag, id, hidden: false, disabled: false, innerHTML: "", attrs: {}, children: [], className: "", type: "",
    get textContent() { return text + this.children.map((c) => c.textContent).join(""); },
    set textContent(v) { text = String(v); this.children = []; },
    append(...nodes) { this.children.push(...nodes); },
    classList: {
      add: (c) => classes.add(c), remove: (c) => classes.delete(c),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(ev, fn, opts = {}) { (listeners[ev] ||= []).push({ fn, once: Boolean(opts.once) }); },
    click() {
      const ls = listeners.click || [];
      listeners.click = ls.filter((l) => !l.once);
      for (const l of ls) l.fn();
    },
  };
}

const BABIES = [
  { id: "baby-a", name: "Synthetic A", role: "parent", timezone: "UTC", has_access: true },
  { id: "baby-b", name: "Synthetic B", role: "parent", timezone: "UTC", has_access: true },
];
const T0 = Date.parse("2026-12-07T01:12:00.250Z"); // 03:12 in Israel, the 03:00 tap of the issue

/** A fake server with the start/stop rules of services/sleep.py, on its own clock. */
function fakeServer(clock, ApiError) {
  const sleeps = { "baby-a": [], "baby-b": [] };
  let n = 0;
  const refuse = (msg, status = 409) => { throw new ApiError(msg, status); };
  const open = (baby) => sleeps[baby].find((s) => !s.end_at);
  const out = (s) => ({ ...s, comment_count: 0, notes: null,
    duration_minutes: s.end_at ? (Date.parse(s.end_at) - Date.parse(s.start_at)) / 6e4 : null });
  /** Handle one request (synchronously; the sandbox decides when its answer arrives). */
  function handle(method, url, body) {
    const [, , , baby, , ...rest] = url.split("/");
    const tail = rest.join("/");
    const list = sleeps[baby];
    const now = new Date(clock.server).toISOString();
    if (tail === "status") {
      const cur = open(baby);
      const done = list.filter((s) => s.end_at).sort((a, b) => b.end_at.localeCompare(a.end_at));
      return { is_sleeping: Boolean(cur), current: cur ? out(cur) : null, last_woke_at: done[0]?.end_at ?? null };
    }
    if (url.includes("/sleep?")) { // GET /sleep?limit=1: newest first by start
      return [...list].sort((a, b) => b.start_at.localeCompare(a.start_at)).slice(0, 1).map(out);
    }
    // The server answers in microseconds ("…:00.250000+00:00"), like Pydantic does.
    const at = body?.at ? new Date(body.at).toISOString().replace("Z", "000+00:00") : null;
    if (tail === "start") {
      if (open(baby)) refuse("Baby is already sleeping");
      if (at && Date.parse(at) > clock.server) refuse("Start time cannot be in the future");
      const s = { id: `s${++n}`, baby_id: baby, start_at: at ?? now, end_at: null };
      list.push(s);
      return out(s);
    }
    if (tail === "stop") {
      const s = open(baby);
      if (!s) refuse("Baby is not sleeping");
      if (at && Date.parse(at) > clock.server) refuse("Wake-up time cannot be in the future");
      const end = at ?? now;
      if (Date.parse(end) <= Date.parse(s.start_at)) refuse("Wake-up time must be after the sleep start");
      s.end_at = end;
      return out(s);
    }
    if (tail.endsWith("/discard")) {
      list.splice(list.findIndex((s) => tail.startsWith(s.id)), 1);
      return null;
    }
    throw new Error(`unexpected ${method} ${url}`);
  }
  return { handle, sleeps };
}

/** Date whose now() is the phone's clock (clock.phone). */
function FakeDate(clock) {
  class D extends Date {
    constructor(...a) { if (a.length) super(...a); else super(clock.phone); }
    static now() { return clock.phone; }
  }
  return D;
}

/** The sandbox. `faults` is a list of { match, kind } used up in order by the requests they
 *  match: kind "503", "network" (nothing reached the server), "lost" (the server saved it, the
 *  answer was lost), "422", or "hold" (the answer waits until the test releases it). */
function sandbox() {
  const els = {};
  const $ = (id) => (els[id] ||= element("div", id));
  const clock = { phone: T0, server: T0 };
  const timers = [];
  const requests = [];
  const faults = [];
  const held = [];
  const toasts = [];
  const ctx = {
    $, t: (k) => k,
    document: { createElement: (tag) => element(tag) },
    state: { me: { babies: BABIES }, baby: BABIES[0], status: null, timer: null, statusRetry: null, tap: null },
    store: { set() {} }, fillBabySelects() {},
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    renderDashboard: () => {}, openLog: async () => {},
    fmtTime: (iso) => iso, fmtClock: () => "0:00",
    navigator: {},
    setTimeout: (fn, ms) => { const h = { fn, ms, cleared: false }; timers.push(h); return h; },
    clearTimeout: (h) => { if (h) h.cleared = true; },
    setInterval: () => 1, clearInterval: () => {},
    Date: FakeDate(clock), Promise, Map, Error, Boolean, JSON, AbortController,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  const { ApiError } = ctx.app;
  const server = fakeServer(clock, ApiError);
  ctx.api = (url, opts = {}) => {
    const method = opts.method || "GET";
    requests.push({ method, url, body: opts.body, timeoutMs: opts.timeoutMs });
    const i = faults.findIndex((f) => url.includes(f.match));
    const fault = i >= 0 ? faults.splice(i, 1)[0].kind : null;
    if (fault === "503") return Promise.reject(new ApiError("common.err.server", 503));
    if (fault === "network") return Promise.reject(new ApiError("common.err.network", 0));
    if (fault === "422") return Promise.reject(new ApiError("Input should be a valid datetime", 422));
    if (fault === "lost") {
      try { server.handle(method, url, opts.body); } catch { /* the answer is lost either way */ }
      return Promise.reject(new ApiError("common.err.network", 0));
    }
    if (fault === "hold") {
      return new Promise((resolve, reject) => held.push({ url, release: () => {
        try { resolve(server.handle(method, url, opts.body)); } catch (e) { reject(e); }
      } }));
    }
    try { return Promise.resolve(server.handle(method, url, opts.body)); } catch (e) { return Promise.reject(e); }
  };
  // Record every toast (the real one runs too, for the Undo button).
  const realToast = vm.runInContext("toast", ctx);
  vm.runInContext("toast = (...a) => { globalThis.recordToast(a); return globalThis.realToast(...a); };", Object.assign(ctx, {
    recordToast: (a) => toasts.push({ msg: a[0], ms: a[2] ?? null }), realToast,
  }));
  $("view-main").hidden = false;
  $("view-log").hidden = true;
  const tick = async () => { for (let i = 0; i < 8; i++) await new Promise((r) => setImmediate(r)); };
  const retryTimer = () => timers.find((h) => !h.cleared && !h.fired && h.ms === ctx.app.TAP_RETRY_MS);
  const fireRetry = async () => { const h = retryTimer(); assert.ok(h, "a retry is waiting"); h.fired = true; h.fn(); await tick(); };
  const posts = (part) => requests.filter((r) => r.method === "POST" && r.url.endsWith(part));
  const lastToast = () => toasts.at(-1)?.msg ?? null;
  const undoButton = () => ($("toast").hidden ? null : $("toast").children.find((c) => c.className === "toast-action") ?? null);
  return { ctx, app: ctx.app, $, clock, server, timers, faults, held, requests, toasts, tick, retryTimer, fireRetry, posts, lastToast, undoButton };
}

/** Baby A awake, on the main screen with its status loaded. */
async function awakeOnMain() {
  const s = sandbox();
  await s.app.refreshStatus();
  assert.equal(s.$("big-text").textContent, "main.sleep");
  return s;
}
const iso = (ms) => new Date(ms).toISOString();
/** A request body as a plain value of this realm (the sandbox's objects compare unequal). */
const plain = (x) => JSON.parse(JSON.stringify(x ?? null));

test("SLEEP and WAKE UP send the tap time as `at`; a slow answer keeps the tap time", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "hold" });
  const press = s.app.onBigButton();
  await s.tick();
  assert.equal(s.$("big-btn").disabled, true, "disabled while saving");
  // The answer takes 40 s (a slow first request): both clocks move on meanwhile.
  s.clock.phone += 40_000; s.clock.server += 40_000;
  s.held.shift().release();
  await press; await s.tick();
  assert.deepEqual(s.posts("/start").map((r) => plain(r.body)), [{ at: iso(T0) }]);
  assert.equal(Date.parse(s.server.sleeps["baby-a"][0].start_at), T0, "logged at the tap, not at arrival");
  assert.equal(s.lastToast(), "main.sleepStarted");
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  assert.equal(s.$("big-btn").disabled, false);

  s.clock.phone += 30 * 6e4; s.clock.server += 30 * 6e4;
  const wake = s.clock.phone;
  await s.app.onBigButton(); await s.tick();
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [{ at: iso(wake) }]);
  assert.equal(Date.parse(s.server.sleeps["baby-a"][0].end_at), wake);
  assert.ok(s.posts("/stop")[0].timeoutMs > 0, "the big button's requests have a timeout");
});

for (const kind of ["503", "network"]) {
  test(`a ${kind} failure: "trying again", one retry 3 s later with the same time, saved`, async () => {
    const s = await awakeOnMain();
    s.faults.push({ match: "/sleep/start", kind });
    const press = s.app.onBigButton();
    await s.tick();
    assert.equal(s.lastToast(), "main.tapRetrying");
    assert.ok(s.toasts.at(-1).ms >= s.app.TAP_RETRY_MS, "the message stays through the wait");
    assert.equal(s.retryTimer().ms, 3000);
    assert.equal(s.$("big-btn").disabled, true, "no second tap while the retry waits");
    // A tap anyway (e.g. before the page redrew) is ignored.
    await s.app.onBigButton(); await s.tick();
    assert.equal(s.posts("/start").length, 1);
    s.clock.phone += 3000; s.clock.server += 3000;
    await s.fireRetry();
    await press;
    assert.deepEqual(s.posts("/start").map((r) => plain(r.body)), [{ at: iso(T0) }, { at: iso(T0) }], "same tap time");
    assert.equal(s.server.sleeps["baby-a"].length, 1);
    assert.equal(Date.parse(s.server.sleeps["baby-a"][0].start_at), T0);
    assert.equal(s.lastToast(), "main.sleepStarted");
    assert.equal(s.$("big-text").textContent, "main.wakeUp");
    assert.equal(s.$("big-btn").disabled, false);
  });
}

test("two failures: \"Not saved. Tap again.\", no third request, the button works again", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" }, { match: "/sleep/start", kind: "503" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await press;
  assert.equal(s.posts("/start").length, 2);
  assert.equal(s.retryTimer(), undefined, "no further retry");
  assert.equal(s.lastToast(), "main.tapNotSaved");
  assert.deepEqual(s.server.sleeps["baby-a"], []);
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(s.$("big-btn").disabled, false);
});

test("no retry after a 409 (the other parent pressed first) or a 422", async () => {
  const s = await awakeOnMain();
  // The other parent started a sleep meanwhile: this phone still shows SLEEP.
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 - 6e4), end_at: null });
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.posts("/start").length, 1);
  assert.equal(s.retryTimer(), undefined);
  assert.ok(s.toasts.some((x) => x.msg === "Baby is already sleeping"));
  assert.ok(!s.toasts.some((x) => x.msg === "main.tapRetrying"));
  assert.equal(s.$("big-text").textContent, "main.wakeUp", "the reloaded status shows the truth");

  const u = await awakeOnMain();
  u.faults.push({ match: "/sleep/start", kind: "422" });
  await u.app.onBigButton(); await u.tick();
  assert.equal(u.posts("/start").length, 1);
  assert.equal(u.retryTimer(), undefined);
  assert.equal(u.lastToast(), "Input should be a valid datetime");
});

test("the first start reached the server, its answer was lost: the retry's 409 counts as saved, one sleep", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "lost" });
  const press = s.app.onBigButton();
  await s.tick();
  assert.equal(s.lastToast(), "main.tapRetrying");
  await s.fireRetry();
  await press;
  assert.equal(s.posts("/start").length, 2);
  assert.equal(s.server.sleeps["baby-a"].length, 1, "no duplicate sleep");
  assert.equal(s.lastToast(), "main.sleepStarted", "no error for a tap that was saved");
  assert.ok(!s.toasts.some((x) => x.msg === "Baby is already sleeping"));
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
});

test("a lost WAKE UP after a double tap: the retry's 409 counts as saved, and Undo is still offered (#117)", async () => {
  const s = await awakeOnMain();
  await s.app.onBigButton(); await s.tick();
  s.clock.phone += 1500; s.clock.server += 1500;
  s.faults.push({ match: "/sleep/stop", kind: "lost" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await press;
  assert.equal(s.lastToast(), "main.wokeLogged");
  assert.ok(s.undoButton(), "Undo for the seconds-long sleep");
  assert.ok(s.requests.some((r) => r.url.endsWith("/sleep?limit=1")), "checked the newest sleep");
  s.undoButton().click();
  await s.tick();
  assert.deepEqual(s.server.sleeps["baby-a"], []);
});

test("a retry's 409 for a sleep at another time (the other parent) is shown, not taken as ours", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  // Meanwhile the other parent's phone started a sleep at its own tap time.
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 + 1000), end_at: null });
  await s.fireRetry();
  await press;
  assert.ok(s.toasts.some((x) => x.msg === "Baby is already sleeping"));
  assert.notEqual(s.lastToast(), "main.sleepStarted");
  assert.equal(s.server.sleeps["baby-a"].length, 1);
});

test("a baby switch cancels the retry: nothing is sent for the previous baby", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "503" });
  const press = s.app.onBigButton();
  await s.tick();
  assert.ok(s.retryTimer());
  s.app.selectBaby("baby-b");
  await press; await s.tick();
  assert.equal(s.retryTimer(), undefined, "the retry timer is cleared");
  assert.equal(s.posts("/start").length, 1);
  assert.equal(s.ctx.state.tap, null);
  assert.ok(!s.toasts.some((x) => x.msg === "main.tapNotSaved"), "no message for the previous baby");
  // Baby B's screen then works as usual.
  await s.app.refreshStatus();
  assert.equal(s.$("big-btn").disabled, false);
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.posts("/start").at(-1).url, "/api/babies/baby-b/sleep/start");
});

test("leaving the main screen or signing out cancels the retry (cancelTap is wired)", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  s.app.cancelTap(); // what show("log") / SIGNED_OUT call
  await press; await s.tick();
  assert.equal(s.retryTimer(), undefined);
  assert.equal(s.posts("/start").length, 1);
  assert.match(APP_JS, /if \(view !== "main"\) \{[^}]*cancelTap\(\);/, "show() for another screen cancels");
  assert.match(APP_JS, /if \(event === "SIGNED_OUT"\) \{ cancelTap\(\);/, "sign-out cancels");
  assert.match(topLevel("selectBaby"), /cancelTap\(\);/, "a baby switch cancels");
});

test("a status reload during the wait doesn't free the button for a second tap", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.app.refreshStatus(); // e.g. coming back to the app
  assert.equal(s.$("big-btn").disabled, true);
  await s.fireRetry();
  await press;
  assert.equal(s.$("big-btn").disabled, false);
});

test("no retry for a tap over a minute old (the phone was locked during the wait)", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  s.clock.phone += 20 * 6e4; s.clock.server += 20 * 6e4;
  await s.fireRetry();
  await press;
  assert.equal(s.posts("/start").length, 1);
  assert.equal(s.lastToast(), "main.tapNotSaved");
});

test("a phone clock 2 minutes fast: the future time is refused, the tap is sent without it and logged", async () => {
  const s = await awakeOnMain();
  s.clock.phone = T0 + 2 * 6e4;
  await s.app.onBigButton(); await s.tick();
  const bodies = s.posts("/start").map((r) => plain(r.body));
  assert.deepEqual(bodies, [{ at: iso(T0 + 2 * 6e4) }, null], "then without a time");
  assert.equal(Date.parse(s.server.sleeps["baby-a"][0].start_at), T0, "the server's now");
  assert.equal(s.lastToast(), "main.sleepStarted");
  assert.equal(s.retryTimer(), undefined, "a refusal is not retried");
  // And WAKE UP a second later, from the same fast phone: also logged.
  s.clock.phone += 1000; s.clock.server += 1000;
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.lastToast(), "main.wokeLogged");
  assert.ok(s.undoButton(), "a double tap still gets Undo");
});

test("SLEEP then WAKE UP 1.5 s later: Undo offered, the sleep's real length from the tap times (#117)", async () => {
  const s = await awakeOnMain();
  await s.app.onBigButton(); await s.tick();
  s.clock.phone += 1500;
  // The WAKE UP request is slow: it arrives 20 s later by the server's clock.
  s.clock.server += 21_500;
  await s.app.onBigButton(); await s.tick();
  const sleep = s.server.sleeps["baby-a"][0];
  assert.equal(Date.parse(sleep.end_at) - Date.parse(sleep.start_at), 1500);
  assert.equal(s.lastToast(), "main.wokeLogged");
  assert.ok(s.undoButton());
});

test("apiFetch gives up after timeoutMs: a temporary failure (status 0)", async () => {
  const s = sandbox();
  s.ctx.token = async () => null;
  // A request that never answers until it is aborted.
  s.ctx.fetch = (url, init) => new Promise((resolve, reject) => {
    init.signal.addEventListener("abort", () => reject(new Error("The operation was aborted")));
  });
  const call = s.app.apiFetch("/api/x", { method: "POST", body: {}, timeoutMs: 15000 });
  await s.tick();
  const timer = s.timers.find((h) => h.ms === 15000 && !h.cleared);
  assert.ok(timer, "the timeout is set");
  timer.fn(); // 15 s pass
  await assert.rejects(call, (e) => e.status === 0 && e.message === "common.err.network");
  assert.equal(vm.runInContext("isTemporary", s.ctx)(await call.catch((e) => e)), true);
  // Without timeoutMs no timer is set (every other request is unchanged).
  s.ctx.fetch = async () => ({ status: 204, ok: true });
  const before = s.timers.length;
  await s.app.apiFetch("/api/y");
  assert.equal(s.timers.length, before);
});
