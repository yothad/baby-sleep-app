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
//   - on the retry, a 409 "must be after the sleep start" / "overlaps" (the other parent tapped
//     meanwhile) is never resent without a time: the tap counts as saved only when the first
//     request landed (one of the 2 newest sleeps at exactly the tap time), else the message
//     shows; the first send falls back only on "in the future" (review on #122);
//   - after both tries failed, one last look (QA on #122): a slow server that saved the tap
//     late counts as saved; a failed look, or a try given up on while in flight, says
//     "Couldn't confirm it was saved" (not "Not saved"); a cancel hides "trying again…" and
//     drops any later toast of the cancelled tap;
//   - round 4: a tap too old to retry (locked phone) still gets the last look; a baby switch
//     or another screen during the final status reload drops the result toast; a failed
//     "did it land?" read after a retry's 409 says "Couldn't confirm"; after "Couldn't
//     confirm" the status is reloaded once more 8 s later, unless cancelled;
//   - apiFetch's time limit covers the token, the request and the 401 refresh + resend, and its
//     timer is cleared after a normal answer.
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
    "TAP_MAX_AGE_MS", "TAP_CHECK_WAIT_MS", "TAP_CHECK_TIMEOUT_MS", "TAP_RECHECK_MS", "FUTURE_REFUSALS", "ALREADY_SLEEPING", "WAKE_BEFORE_START"].map(constLine),
  ...["toast", "startRequest", "refreshStatus", "hideEarlierLink", "stopStatusRetry", "showStatusFailed",
    "renderStatus", "stopTimer", "logStartOrStop", "toastLogged", "isMistap", "undoMistap", "onBigButton",
    "saveTap", "sendTap", "tapThatLanded", "lastLook", "tapSaved", "noteTimeout", "tapPause", "postStartOrStop", "noAnswer", "cancelTap", "isTemporary", "selectBaby", "hideUndo", "apiFetch", "withTimeLimit", "beforeDeadline"].map((n) => topLevel(n)),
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
    if (url.includes("/sleep?")) { // GET /sleep?limit=n: newest first by start
      const limit = Number(new URL(url, "http://x").searchParams.get("limit"));
      return [...list].sort((a, b) => Date.parse(b.start_at) - Date.parse(a.start_at)).slice(0, limit).map(out);
    }
    // The server answers in microseconds ("…:00.250000+00:00"), like Pydantic does.
    const at = body?.at ? new Date(body.at).toISOString().replace("Z", "000+00:00") : null;
    if (tail === "start") {
      if (open(baby)) refuse("Baby is already sleeping");
      if (at && Date.parse(at) > clock.server) refuse("Start time cannot be in the future");
      // _check_overlap: an open sleep from here on may not start inside a finished one.
      const start = Date.parse(at ?? now);
      if (list.some((x) => x.end_at && Date.parse(x.end_at) > start)) refuse("Overlaps an existing sleep entry");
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
  const late = [];
  const ctx = {
    $, t: (k) => k,
    document: { createElement: (tag) => element(tag) },
    state: { me: { babies: BABIES }, baby: BABIES[0], status: null, timer: null, statusRetry: null, tap: null },
    store: { set() {} }, fillBabySelects() {},
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    renderDashboard: () => {}, openLog: async () => {},
    offerSleepTags() {}, // the where/how chips card (#21) has its own test (sleep_tags.test.cjs)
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
    if (fault === "late") { // the app gives up (time limit); the server saves it later, on s.landLate()
      late.push(() => { try { server.handle(method, url, opts.body); } catch { /* e.g. a 409 */ } });
      return Promise.reject(Object.assign(new ApiError("common.err.network", 0), { timedOut: true }));
    }
    if (fault === "409x") return Promise.reject(new ApiError("Some other conflict", 409));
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
  const checkTimer = () => timers.find((h) => !h.cleared && !h.fired && h.ms === 2000);
  const fireCheck = async () => { const h = checkTimer(); assert.ok(h, "the last look is waiting"); h.fired = true; h.fn(); await tick(); };
  const fireRetry = async () => { const h = retryTimer(); assert.ok(h, "a retry is waiting"); h.fired = true; h.fn(); await tick(); };
  const posts = (part) => requests.filter((r) => r.method === "POST" && r.url.endsWith(part));
  const lastToast = () => toasts.at(-1)?.msg ?? null;
  const undoButton = () => ($("toast").hidden ? null : $("toast").children.find((c) => c.className === "toast-action") ?? null);
  return { ctx, app: ctx.app, $, clock, server, timers, faults, checkTimer, fireCheck, landLate: () => late.shift()(), held, requests, toasts, tick, retryTimer, fireRetry, posts, lastToast, undoButton };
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
  await s.fireCheck(); // the last look: the server answers, no such sleep
  await press;
  assert.ok(s.requests.some((r) => r.url.endsWith("/sleep?limit=2")), "looked once more");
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
  assert.ok(s.requests.some((r) => r.url.endsWith("/sleep?limit=2")), "checked the newest sleep");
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
  await s.fireCheck(); // the last look: no such sleep, and the try failed outright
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

// ---------------- round 2 (review on #122) ----------------
/** Baby A asleep since 20 min before T0 (logged by this phone), on the main screen. */
async function asleepOnMain() {
  const s = sandbox();
  s.server.sleeps["baby-a"].push({ id: "s0", baby_id: "baby-a", start_at: iso(T0 - 20 * 6e4), end_at: null });
  await s.app.refreshStatus();
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  return s;
}

test("race: WAKE UP landed (answer lost), the other parent taps SLEEP, the retry is refused: saved, their sleep untouched", async () => {
  const s = await asleepOnMain();
  s.faults.push({ match: "/sleep/stop", kind: "lost" });
  const press = s.app.onBigButton();
  await s.tick();
  // 2 s later the other parent's phone starts a new sleep.
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 + 2000), end_at: null });
  s.clock.phone += 3000; s.clock.server += 3000;
  await s.fireRetry();
  await press;
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [{ at: iso(T0) }, { at: iso(T0) }], "never resent without a time");
  const rows = s.server.sleeps["baby-a"];
  assert.equal(Date.parse(rows[0].end_at), T0, "our sleep ended at the tap");
  assert.equal(rows[1].end_at, null, "the other parent's sleep is still open");
  assert.equal(s.lastToast(), "main.wokeLogged");
  assert.equal(s.undoButton(), null, "a 20-minute sleep: no Undo");
  assert.equal(s.$("big-text").textContent, "main.wakeUp", "the status shows their new sleep");
});

test("race: WAKE UP didn't land, the other parent stopped and started a new sleep: the message shows, nothing changed", async () => {
  const s = await asleepOnMain();
  s.faults.push({ match: "/sleep/stop", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  s.server.sleeps["baby-a"][0].end_at = iso(T0 + 1000);
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 + 2000), end_at: null });
  await s.fireRetry();
  await press;
  assert.equal(s.posts("/stop").length, 2);
  assert.ok(s.toasts.some((x) => x.msg === "Wake-up time must be after the sleep start"));
  assert.notEqual(s.lastToast(), "main.wokeLogged");
  assert.equal(s.server.sleeps["baby-a"][1].end_at, null, "their sleep is not ended");
});

test("race: SLEEP landed (answer lost), the other parent taps WAKE UP, the retry overlaps: saved, no second sleep", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "lost" });
  const press = s.app.onBigButton();
  await s.tick();
  s.server.sleeps["baby-a"][0].end_at = iso(T0 + 2000); // the other parent's WAKE UP
  s.clock.phone += 3000; s.clock.server += 3000;
  await s.fireRetry();
  await press;
  assert.deepEqual(s.posts("/start").map((r) => plain(r.body)), [{ at: iso(T0) }, { at: iso(T0) }], "never resent without a time");
  assert.equal(s.server.sleeps["baby-a"].length, 1, "no second sleep");
  assert.equal(s.lastToast(), "main.sleepStarted");
  assert.equal(s.$("big-text").textContent, "main.sleep", "the status shows their wake-up");
});

test("race: SLEEP didn't land, the other parent logged a sleep over the tap time: the message shows, one sleep", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 + 1000), end_at: iso(T0 + 2000) });
  await s.fireRetry();
  await press;
  assert.equal(s.posts("/start").length, 2);
  assert.ok(s.toasts.some((x) => x.msg === "Overlaps an existing sleep entry"));
  assert.notEqual(s.lastToast(), "main.sleepStarted");
  assert.equal(s.server.sleeps["baby-a"].length, 1);
});

test("first send from a slow phone clock: \"before the start\" / \"overlaps\" are shown, never resent without a time", async () => {
  const s = sandbox();
  // The other parent's phone started a sleep 30 s ago; this phone runs 2 minutes slow.
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 - 30_000), end_at: null });
  await s.app.refreshStatus();
  s.clock.phone = T0 - 2 * 6e4;
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.posts("/stop").length, 1);
  assert.equal(s.lastToast(), "Wake-up time must be after the sleep start");
  assert.equal(s.server.sleeps["baby-a"][0].end_at, null);

  const u = sandbox();
  u.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 - 6e4), end_at: iso(T0 - 30_000) });
  await u.app.refreshStatus();
  u.clock.phone = T0 - 2 * 6e4;
  await u.app.onBigButton(); await u.tick();
  assert.equal(u.posts("/start").length, 1);
  assert.equal(u.lastToast(), "Overlaps an existing sleep entry");
  assert.equal(u.server.sleeps["baby-a"].length, 1);
});

test("a retry's 409 with another message is not taken as a tap that landed", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "lost" }, { match: "/sleep/start", kind: "409x" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await press;
  assert.ok(!s.requests.some((r) => r.url.includes("/sleep?limit")), "no landed check");
  assert.ok(s.toasts.some((x) => x.msg === "Some other conflict"));
  assert.notEqual(s.lastToast(), "main.sleepStarted");
});

test("a fast-clock fallback is not sent after the tap was cancelled", async () => {
  const s = await awakeOnMain();
  s.clock.phone = T0 + 2 * 6e4;
  s.faults.push({ match: "/sleep/start", kind: "hold" });
  const press = s.app.onBigButton();
  await s.tick();
  s.app.cancelTap(); // e.g. another baby chosen while the first request is out
  s.held.shift().release(); // refused: in the future
  await press; await s.tick();
  assert.equal(s.posts("/start").length, 1, "no second request for a cancelled tap");
  assert.deepEqual(s.server.sleeps["baby-a"], []);
});

test("\"Try again\" (status failed) stays disabled while a tap is still pending", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  s.ctx.state.status = null;
  s.faults.push({ match: "/sleep/status", kind: "503" });
  await s.app.refreshStatus();
  assert.equal(s.$("big-text").textContent, "main.retry");
  assert.equal(s.$("big-btn").disabled, true);
  await s.fireRetry();
  await press;
  assert.equal(s.$("big-btn").disabled, false);
});

/** apiFetch in the sandbox with a fake Supabase client and fetch. */
function fetchWorld(s, { tokenHangs = false } = {}) {
  s.ctx.token = () => (tokenHangs ? new Promise(() => {}) : Promise.resolve("token-1"));
  s.ctx.refreshFailure = () => null;
  s.ctx.state.sb = { auth: {
    refreshSession: async () => ({ data: { session: { access_token: "token-2" } }, error: null }),
    signOut: async () => {},
  } };
  const limit = () => s.timers.find((h) => h.ms === 15000 && !h.cleared);
  return { limit };
}
const hangUntilAborted = (init) => new Promise((resolve, reject) => {
  init.signal.addEventListener("abort", () => reject(new Error("aborted")));
});

test("apiFetch's time limit also covers getting the token (a slow Supabase refresh)", async () => {
  const s = sandbox();
  const { limit } = fetchWorld(s, { tokenHangs: true });
  let fetched = false;
  s.ctx.fetch = async () => { fetched = true; return { status: 200, ok: true }; };
  const call = s.app.apiFetch("/api/x", { method: "POST", body: {}, timeoutMs: 15000 });
  await s.tick();
  limit().fn();
  await assert.rejects(call, (e) => e.status === 0);
  assert.equal(fetched, false);
});

test("apiFetch's time limit covers the resend after a 401 (it keeps the same limit)", async () => {
  const s = sandbox();
  const { limit } = fetchWorld(s);
  let n = 0;
  s.ctx.fetch = (url, init) => (n++ === 0 ? Promise.resolve({ status: 401, ok: false }) : hangUntilAborted(init));
  const call = s.app.apiFetch("/api/x", { method: "POST", body: {}, timeoutMs: 15000 });
  await s.tick();
  assert.equal(n, 2, "resent with the new token");
  assert.equal(s.timers.filter((h) => h.ms === 15000).length, 1, "one limit for the whole call");
  limit().fn();
  await assert.rejects(call, (e) => e.status === 0 && e.message === "common.err.network");
});

test("apiFetch clears its time limit after a normal answer", async () => {
  const s = sandbox();
  fetchWorld(s);
  s.ctx.fetch = async () => ({ status: 204, ok: true });
  await s.app.apiFetch("/api/x", { method: "POST", body: {}, timeoutMs: 15000 });
  const timers = s.timers.filter((h) => h.ms === 15000);
  assert.equal(timers.length, 1);
  assert.equal(timers[0].cleared, true);
});

// ---------------- round 3 (QA on #122) ----------------
for (const kind of ["start", "stop"]) {
  test(`a slow server saves the ${kind} after both tries timed out: the last look finds it, saved`, async () => {
    const s = kind === "start" ? await awakeOnMain() : await asleepOnMain();
    s.faults.push({ match: `/sleep/${kind}`, kind: "late" }, { match: `/sleep/${kind}`, kind: "late" });
    const press = s.app.onBigButton();
    await s.tick();
    await s.fireRetry();
    // ~33 s: both tries given up on. The server now finishes the first request.
    s.landLate();
    await s.fireCheck();
    await press;
    s.landLate(); // the retry finishes too: refused (409), harmless
    const rows = s.server.sleeps["baby-a"];
    assert.equal(rows.length, 1, "one sleep");
    const field = kind === "start" ? "start_at" : "end_at";
    assert.equal(Date.parse(rows[0][field]), T0, "at the tap time");
    assert.equal(s.lastToast(), kind === "start" ? "main.sleepStarted" : "main.wokeLogged");
    assert.ok(!s.toasts.some((x) => x.msg === "main.tapNotSaved"), "never \"Not saved\" for a saved tap");
    const lookups = s.requests.filter((r) => r.url.endsWith("/sleep?limit=2"));
    assert.equal(lookups.length, 1, "one last look");
    assert.equal(lookups[0].timeoutMs, 8000, "under its own short limit");
    assert.equal(s.$("big-text").textContent, kind === "start" ? "main.wakeUp" : "main.sleep");
  });
}

test("the last look itself fails: \"Couldn't confirm it was saved\", and the status is reloaded", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "network" }, { match: "/sleep/start", kind: "network" },
    { match: "/sleep?limit", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  const statusBefore = s.requests.filter((r) => r.url.endsWith("/status")).length;
  await s.fireCheck();
  await press;
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
  assert.ok(!s.toasts.some((x) => x.msg === "main.tapNotSaved"));
  assert.equal(s.requests.filter((r) => r.url.endsWith("/status")).length, statusBefore + 1, "status reloaded");
  assert.equal(s.$("big-btn").disabled, false);
});

test("a try was given up on in flight and the last look finds nothing (yet): unconfirmed, not \"Not saved\"", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "late" }, { match: "/sleep/start", kind: "503" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await s.fireCheck();
  await press;
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
});

test("a fast-clock tap (sent without a time) that fails twice: unconfirmed, no lookup by time", async () => {
  const s = await awakeOnMain();
  s.clock.phone = T0 + 2 * 6e4;
  // 1st: refused (future), then the fallback fails; the retry (without a time) fails too.
  s.faults.push({ match: "/sleep/start", kind: "pass" /* reaches the server: refused as in the future */ }, { match: "/sleep/start", kind: "network" },
    { match: "/sleep/start", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await s.fireCheck();
  await press;
  assert.ok(!s.requests.some((r) => r.url.includes("/sleep?limit")));
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
});

test("a cancel hides \"trying again…\" (baby switch, leaving the screen); other toasts stay", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "503" });
  const press = s.app.onBigButton();
  await s.tick();
  assert.equal(s.$("toast").hidden, false);
  s.app.selectBaby("baby-b");
  await press; await s.tick();
  assert.equal(s.$("toast").hidden, true, "no \"trying again\" over baby B");

  const u = await awakeOnMain();
  u.faults.push({ match: "/sleep/start", kind: "network" });
  const p2 = u.app.onBigButton();
  await u.tick();
  vm.runInContext('toast("plain")', u.ctx); // e.g. another message meanwhile
  u.app.cancelTap(); // what show("log") calls
  await p2; await u.tick();
  assert.equal(u.$("toast").hidden, false, "a different toast is left alone");
});

test("a cancelled tap shows no late toast: neither the success nor the refusal", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "hold" });
  const press = s.app.onBigButton();
  await s.tick();
  s.app.cancelTap(); // baby switch / sign-out while the request is out
  const before = s.toasts.length;
  s.held.shift().release(); // the server saved it: correct, but not shown
  await press; await s.tick();
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.toasts.length, before, "no \"Sleep started\" on the next screen");

  const u = await awakeOnMain();
  u.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 - 6e4), end_at: null });
  u.faults.push({ match: "/sleep/start", kind: "hold" });
  const p2 = u.app.onBigButton();
  await u.tick();
  u.app.cancelTap();
  const n = u.toasts.length;
  u.held.shift().release(); // refused: already sleeping
  await p2; await u.tick();
  assert.equal(u.toasts.length, n, "no late refusal either");
});

test("the token refresh after a 401 never answers: the time limit ends the call (temporary)", async () => {
  const s = sandbox();
  const { limit } = fetchWorld(s);
  s.ctx.state.sb.auth.refreshSession = () => new Promise(() => {});
  let n = 0;
  s.ctx.fetch = async () => { n++; return { status: 401, ok: false }; };
  const call = s.app.apiFetch("/api/x", { method: "POST", body: {}, timeoutMs: 15000 });
  await s.tick();
  assert.equal(n, 1);
  limit().fn();
  await assert.rejects(call, (e) => e.status === 0 && e.timedOut === true);
  assert.equal(n, 1, "no resend without a new token");
});

// ---------------- round 4 (review round 3 on #122) ----------------
test("locked phone: the first try timed out and was saved later, the retry is too old: the last look says saved", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "late" });
  const press = s.app.onBigButton();
  await s.tick();
  s.landLate(); // the slow server saves it
  s.clock.phone += 5 * 6e4; s.clock.server += 5 * 6e4; // locked 5 min during the wait
  await s.fireRetry();
  await s.fireCheck();
  await press;
  assert.equal(s.posts("/start").length, 1, "too old to send again");
  assert.equal(s.lastToast(), "main.sleepStarted");
  assert.ok(!s.toasts.some((x) => x.msg === "main.tapNotSaved"));
});

test("locked phone, the timed-out try isn't on the server (yet): \"Couldn't confirm\", not \"Not saved\"", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "late" });
  const press = s.app.onBigButton();
  await s.tick();
  s.clock.phone += 5 * 6e4; s.clock.server += 5 * 6e4;
  await s.fireRetry();
  await s.fireCheck();
  await press;
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
});

for (const how of ["switch", "log"]) {
  test(`a ${how === "switch" ? "baby switch" : "another screen"} during the final status reload: no result toast there`, async () => {
    const s = await awakeOnMain();
    s.faults.push({ match: "/sleep/start", kind: "network" }, { match: "/sleep/start", kind: "network" },
      { match: "/sleep/status", kind: "hold" });
    const press = s.app.onBigButton();
    await s.tick();
    await s.fireRetry();
    await s.fireCheck(); // nothing found: would be "Not saved. Tap again."
    const reload = s.held.shift();
    assert.ok(reload.url.includes("baby-a/sleep/status"), "the final reload is out");
    if (how === "switch") s.app.selectBaby("baby-b");
    else s.$("view-main").hidden = true; // e.g. the log opened (show() hides the main view)
    reload.release();
    await press; await s.tick();
    assert.ok(!s.toasts.some((x) => x.msg === "main.tapNotSaved"), "never on another baby or screen");
  });
}

test("the retry's 409 and the \"did it land?\" read fails: \"Couldn't confirm\", not the server's 409", async () => {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "lost" }, { match: "/sleep?limit", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await press;
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
  assert.ok(!s.toasts.some((x) => x.msg === "Baby is already sleeping"));
  assert.equal(s.server.sleeps["baby-a"].length, 1);
});

/** Baby A after a tap that ended "Couldn't confirm" (both tries timed out, nothing found). */
async function unconfirmed() {
  const s = await awakeOnMain();
  s.faults.push({ match: "/sleep/start", kind: "late" }, { match: "/sleep/start", kind: "late" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await s.fireCheck();
  await press;
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
  return s;
}
const recheck = (s) => s.timers.find((h) => !h.cleared && !h.fired && h.ms === 8000);

test("after \"Couldn't confirm\", the status is reloaded once more 8 s later and shows a late save", async () => {
  const s = await unconfirmed();
  const h = recheck(s);
  assert.ok(h, "a later reload is waiting");
  s.landLate(); // the slow server finishes the first try
  const before = s.requests.filter((r) => r.url.endsWith("/status")).length;
  h.fired = true; h.fn(); await s.tick();
  assert.equal(s.requests.filter((r) => r.url.endsWith("/status")).length, before + 1);
  assert.equal(s.$("big-text").textContent, "main.wakeUp", "the late sleep shows without a tap");
  assert.equal(recheck(s), undefined, "only once");
});

for (const how of ["switch", "leave", "sign-out"]) {
  test(`the later reload after "Couldn't confirm" is cancelled by ${how}`, async () => {
    const s = await unconfirmed();
    assert.ok(recheck(s));
    if (how === "switch") s.app.selectBaby("baby-b");
    else s.app.cancelTap(); // what show() for another screen and SIGNED_OUT call
    assert.equal(recheck(s), undefined);
  });
}
