// Undo on the toast after a SLEEP → WAKE UP double tap (#76), and the delete confirmation
// (#18), run in node with a fake page and a fake server that keeps the baby's sleeps the way
// the real one does.
//
// The real functions from app.js (toast, logStartOrStop, isMistap, undoMistap, onBigButton,
// refreshStatus, renderStatus, openDeleteConfirm, deleteWarning, onAuthChange) run in a small sandbox. It checks:
//   - SLEEP then WAKE UP a second later, then Undo: the seconds-long sleep is removed in one
//     tap (POST /discard), no sleep is left and the button says SLEEP again (#76);
//   - no Undo after SLEEP, none after a real WAKE UP, none for a short sleep with a note or
//     comments (only what Yotam approved: the double tap);
//   - the Undo toast stays 8 s (a plain one 3.2 s), a newer toast replaces it and its button,
//     a double tap on Undo sends one request, and an Undo tapped more than 8 s after it was
//     shown (a frozen page, the timer paused) does nothing;
//   - the "Earlier…" sheet's stop has no Undo; an Undo after switching baby acts on the baby
//     it was for and leaves the new baby's screen alone;
//   - the Undo toast goes when the app goes to the background or another baby is chosen
//     (hideUndo), a plain toast doesn't;
//   - signing out (onAuthChange's SIGNED_OUT) hides the toast, so an Undo can't be sent after
//     it (review on #117);
//   - the delete confirmation: Delete is disabled until the fresh note and comment count are
//     read, and the warning uses those, not the log's older values (#18); a fresh read that
//     returns another sleep, or nothing, leaves the log's own values (#130);
//   - "Still asleep: reopen" (#18) is offered only where the server's `can_reopen` says yes (#175:
//     not on a sleep stopped automatically or past its automatic stop time), and a reopen the
//     server refuses (a stale screen) shows a translated message, hides the button and keeps the
//     sheet open (#29); a reopen of a sleep deleted meanwhile (404) closes the sheet, toasts in
//     the app's words and reloads the log (#412).
// Run by tests/test_undo_toast_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

const { topLevel, constLine } = require("./helpers.cjs");

const CODE = [
  constLine("latestRequest"),
  constLine("STATUS_RETRY_MS"),
  constLine("UNDO_MS"),
  constLine("MISTAP_MINUTES"),
  ...["toastHome", "toast", "startRequest", "refreshStatus", "drawBigLinks", "hideEarlierLink", "stopStatusRetry", "showStatusFailed",
    "renderStatus", "stopTimer", "logStartOrStop", "toastLogged", "isMistap", "undoMistap", "onBigButton", "logChanged", "saveTap",
    "sendTap", "tapThatLanded", "lastLook", "tapSaved", "noteTimeout", "tapPause", "postStartOrStop", "noAnswer", "cancelTap", "isTemporary", "deleteWarning", "openDeleteConfirm", "hideUndo",
    "openSleep", "onReopenSleep", "isSleepGone", "closeGoneSleep", "askOverdue", "answerOverdue", "mayHaveLanded", "onAuthChange", "forgetUnsentComments"].map(topLevel),
  ...["TAP_RETRY_MS", "TAP_TIMEOUT_MS", "TAP_MAX_AGE_MS", "TAP_CHECK_WAIT_MS", "TAP_CHECK_TIMEOUT_MS", "TAP_RECHECK_MS", "FUTURE_REFUSALS", "ALREADY_SLEEPING", "WAKE_BEFORE_START"].map(constLine),
  /^class ApiError [^]*?^\}/m.exec(APP_JS)[0],
  "let deleting = null;",
  "globalThis.app = { toast, logStartOrStop, onBigButton, deleteWarning, openDeleteConfirm, hideUndo, openSleep, onReopenSleep, onAuthChange };",
].join("\n");

/** A page element with just what these functions touch, children included (the toast's
 *  text and button). Setting textContent removes the children, as in a browser. */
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
    showModal() { this.open = true; }, close() { this.open = false; }, reset() {},
    addEventListener(ev, fn, opts = {}) { (listeners[ev] ||= []).push({ fn, once: Boolean(opts.once) }); },
    click() {
      const ls = listeners.click || [];
      listeners.click = ls.filter((l) => !l.once);
      for (const l of ls) l.fn();
    },
  };
}

const BABIES = [
  { id: "baby-a", name: "Synthetic A", role: "parent", timezone: "UTC" },
  { id: "baby-b", name: "Synthetic B", role: "parent", timezone: "UTC" },
];

/** A fake server for the sleep endpoints, with the same rules as services/sleep.py. */
function fakeServer(clock) {
  const sleeps = { "baby-a": [], "baby-b": [] };
  const requests = [];
  let n = 0;
  const conflict = (msg) => Promise.reject(Object.assign(new Error(msg), { status: 409 }));
  const open = (baby) => sleeps[baby].find((s) => !s.end_at);
  const isLatest = (baby, s) => !sleeps[baby].some((x) => x !== s && x.start_at > s.start_at);
  const out = (s) => ({ ...s, duration_minutes: s.end_at ? (Date.parse(s.end_at) - Date.parse(s.start_at)) / 6e4 : null });
  function api(url, opts = {}) {
    const method = opts.method || "GET";
    requests.push(`${method} ${url}`);
    const [, , , baby, , ...rest] = url.split("/");
    const tail = rest.join("/");
    const list = sleeps[baby];
    const now = new Date(clock.now).toISOString();
    if (tail === "status") {
      const cur = open(baby);
      const done = list.filter((s) => s.end_at).sort((a, b) => b.end_at.localeCompare(a.end_at));
      return Promise.resolve({ is_sleeping: Boolean(cur), current: cur ? out(cur) : null, last_woke_at: done[0]?.end_at ?? null });
    }
    if (tail === "start") {
      if (open(baby)) return conflict("Baby is already sleeping");
      const s = { id: `s${++n}`, baby_id: baby, start_at: opts.body?.at ?? now, end_at: null, notes: clock.startNote ?? null, comment_count: 0 };
      list.push(s);
      return Promise.resolve(out(s));
    }
    if (tail === "stop") {
      const s = open(baby);
      if (!s) return conflict("Baby is not sleeping");
      s.end_at = opts.body?.at ?? now;
      return Promise.resolve(out(s));
    }
    const [id, action] = tail.split("/");
    const s = list.find((x) => x.id === id);
    if (!s) return Promise.reject(Object.assign(new Error("Sleep entry not found"), { status: 404 }));
    if (action === "reopen") {
      if (!s.end_at || open(baby)) return conflict("Baby is already sleeping");
      if (!isLatest(baby, s)) return conflict("Only the most recent sleep can be reopened");
      // services/sleep.py: past start + its age limit, a reopen would be stopped again (#29).
      if (s.auto_stop_at && Date.parse(s.auto_stop_at) <= clock.now) return conflict("This sleep is past its automatic stop time; edit its end time instead");
      s.end_at = null;
      return Promise.resolve(out(s));
    }
    if (action === "discard") {
      if (!s.end_at) return conflict("Only a finished sleep can be undone");
      if (s.notes || s.comment_count) return conflict("This sleep has a note or comments");
      if (!isLatest(baby, s)) return conflict("Only the most recent sleep can be undone");
      if (s.end_at && Date.parse(s.end_at) - Date.parse(s.start_at) >= 6e4) return conflict("Only a sleep shorter than a minute can be undone");
      list.splice(list.indexOf(s), 1);
      return Promise.resolve(null);
    }
    throw new Error(`unexpected ${method} ${url}`);
  }
  return { api, sleeps, requests };
}

/** Date whose now() is the test's clock, so "8 s after the toast" can be simulated. */
function FakeDate(clock) {
  class D extends Date {
    constructor(...a) { if (a.length) super(...a); else super(clock.now); }
    static now() { return clock.now; }
  }
  return D;
}

function sandbox() {
  const els = {};
  const $ = (id) => (els[id] ||= element("div", id));
  const clock = { now: Date.parse("2026-12-06T13:00:00Z") };
  const server = fakeServer(clock);
  const timers = [];
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    $, t: (k) => k, tn: (k, count) => (count === 1 ? `${k}.one` : k),
    // No sheet open: toastHome() puts the toast in the body (#151, toast_over_sheet.test.cjs).
    document: { createElement: (tag) => element(tag), body: element("body"), activeElement: null, querySelectorAll: () => [] },
    state: { me: { babies: BABIES }, baby: BABIES[0], status: null, timer: null, statusRetry: null, log: null,
      // onAuthChange's SIGNED_OUT drops a comment's unsent text (#525): the real forgetUnsentComments.
      commentsSending: new Set(), unsentComments: new Map(), signOuts: 0 },
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    renderDashboard: () => {}, openLog: async () => { ctx.logReloads = (ctx.logReloads || 0) + 1; },
    // The offline queue (#26) has its own tests (tap_queue / tap_time_retry): nothing waits here.
    withQueued: (s) => s, renderSyncStatus() {}, queuedTaps: () => [], keepTap: () => false,
    offerSleepTags() {}, // the where/how chips card (#21) has its own test (sleep_tags.test.cjs)
    // Today's bars (#311) have their own tests (today_bars.test.cjs, e2e/test_today.py).
    loadTodayBars() {}, drawTodayBars() {},
    fmtTime: (iso) => iso, sinceText: (iso) => `since(${iso})`, bigIcon: (name) => `icon:${name}`,
    fmtDay: (iso) => iso, fmtDur: (m) => `${m}m`, isParent: () => true, loadThread: async () => {},
    // The comment box of the sheet (#525) has its own tests (e2e/test_late_comments.py).
    threadKey: () => "thread", openCommentBox() {},
    sleepTagsText: () => null, // the where/how text (#21) has its own test
    busy: (btn, on) => { if (btn) btn.disabled = on; },
    // What onAuthChange's SIGNED_OUT calls besides the toast; their own effects are tested elsewhere
    // (session_refresh.test.cjs). cancelTap is the real one: it reads the "when" sheet's mode.
    when: { mode: null }, hideTapRetrying() {}, stopSync() {}, forgetCard() {}, applyTheme() {},
    setBabySex() {}, // the Hebrew wording by sex (#549) has its own test
    forgetBabyDetailsForms() {}, // the baby details forms (#455): e2e/test_baby_details.py
    showAuth: (msg) => { ctx.authShown = msg; }, show() {}, retryOffline() {},
    navigator: {},
    setTimeout: (fn, ms) => { const h = { fn, ms, cleared: false }; timers.push(h); return h; },
    clearTimeout: (h) => { if (h) h.cleared = true; },
    setInterval: () => 1, clearInterval: () => {},
    Date: FakeDate(clock), Promise, Map, Error, Boolean, URLSearchParams,
    api: (url, opts) => (ctx.hold && ctx.hold(url) ? new Promise((resolve, reject) => ctx.held.push({ url, resolve, reject })) : server.api(url, opts)),
    held: [], hold: null,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  $("view-main").hidden = false;
  $("view-log").hidden = true;
  const tick = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };
  const toastBox = () => $("toast");
  const undoButton = () => (toastBox().hidden ? null : toastBox().children.find((c) => c.className === "toast-action") ?? null);
  const toastText = () => (toastBox().hidden ? null : toastBox().children[0]?.textContent ?? null);
  /** The newest live timer (the toast's hide timer is the last one set). */
  const toastTimer = () => timers.filter((h) => !h.cleared).at(-1);
  const press = async () => { await ctx.app.onBigButton(); await tick(); };
  return { ctx, app: ctx.app, $, clock, server, press, tick, undoButton, toastText, toastTimer };
}

/** Baby A awake, on the main screen with its status loaded. */
async function awakeOnMain() {
  const s = sandbox();
  await vm.runInContext("refreshStatus()", s.ctx);
  assert.equal(s.$("big-text").textContent, "main.sleep");
  return s;
}

test("SLEEP then WAKE UP a second later, then Undo: no sleep saved, button back to SLEEP (#76)", async () => {
  const s = await awakeOnMain();
  await s.press();
  assert.equal(s.toastText(), "main.sleepStarted");
  assert.equal(s.undoButton(), null, "no Undo after SLEEP");
  s.clock.now += 1500; // the second tap
  await s.press();
  assert.equal(s.toastText(), "main.wokeLogged");
  assert.ok(s.undoButton(), "Undo after the double tap's WAKE UP");
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.$("big-text").textContent, "main.sleep");

  s.clock.now += 3000;
  s.undoButton().click();
  await s.tick();
  assert.deepEqual(s.server.sleeps["baby-a"], [], "the seconds-long sleep is gone");
  assert.equal(s.server.requests.filter((r) => r.includes("/discard")).length, 1);
  assert.equal(s.server.requests.filter((r) => r.includes("/reopen")).length, 0);
  assert.equal(s.toastText(), "main.undoneMistap");
  assert.equal(s.undoButton(), null, "the result toast has no Undo of its own");
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(s.ctx.state.status.is_sleeping, false);
});

test("no Undo after a real WAKE UP: the sleep stays (reopen is only in the log)", async () => {
  const s = await awakeOnMain();
  await s.press();
  s.clock.now += 40 * 6e4;
  await s.press();
  assert.equal(s.toastText(), "main.wokeLogged");
  assert.equal(s.undoButton(), null);
});

test("a short sleep with a note or comments gets no Undo", async () => {
  const s = await awakeOnMain();
  s.clock.startNote = "synthetic note";
  await s.press();
  s.clock.now += 1000;
  await s.press();
  assert.equal(s.undoButton(), null);
  const mistap = (sleep) => vm.runInContext(`isMistap(${JSON.stringify(sleep)})`, s.ctx);
  assert.equal(mistap({ notes: null, comment_count: 0, duration_minutes: 0.02 }), true);
  assert.equal(mistap({ notes: null, comment_count: 1, duration_minutes: 0.02 }), false);
  assert.equal(mistap({ notes: "x", comment_count: 0, duration_minutes: 0.02 }), false);
  assert.equal(mistap({ notes: null, comment_count: 0, duration_minutes: 1 }), false);
  assert.equal(mistap({ notes: null, comment_count: 0, duration_minutes: null }), false, "never an open sleep");
});

/** Baby A after a double tap, with the Undo toast on screen. */
async function afterDoubleTap() {
  const s = await awakeOnMain();
  await s.press();
  s.clock.now += 1000;
  await s.press();
  assert.ok(s.undoButton());
  return s;
}

test("the Undo toast stays 8 s, a plain toast 3.2 s; a newer toast replaces the button", async () => {
  const s = await afterDoubleTap();
  const timer = s.toastTimer();
  assert.equal(timer.ms, 8000);
  timer.fn();
  assert.equal(s.undoButton(), null);
  assert.equal(s.$("toast").hidden, true);
  const t = await afterDoubleTap();
  t.app.toast("plain");
  assert.equal(t.toastTimer().ms, 3200);
  assert.equal(t.undoButton(), null, "a newer toast takes the Undo away");
});

test("a double tap on Undo sends one request", async () => {
  const s = await afterDoubleTap();
  const btn = s.undoButton();
  btn.click(); btn.click();
  await s.tick();
  assert.equal(s.server.requests.filter((r) => r.includes("/discard")).length, 1);
});

test("an Undo tapped more than 8 s after the toast appeared does nothing (frozen page)", async () => {
  const s = await afterDoubleTap();
  // The phone locked: timers paused, so the toast is still there when it is unlocked later.
  s.clock.now += 3 * 3600e3;
  s.undoButton().click();
  await s.tick();
  assert.equal(s.server.requests.filter((r) => r.includes("/discard")).length, 0);
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.$("toast").hidden, true);
});

test("the Earlier… sheet's stop has no Undo", async () => {
  const s = await awakeOnMain();
  await s.press();
  s.clock.now += 1000;
  await s.app.logStartOrStop(true, new Date(s.clock.now).toISOString());
  assert.equal(s.toastText(), "main.wokeLogged");
  assert.equal(s.undoButton(), null);
});

test("an Undo after switching baby acts on the baby it was for, and leaves the new baby's screen", async () => {
  const s = await afterDoubleTap();
  const undo = s.undoButton();
  s.ctx.state.baby = BABIES[1];
  s.ctx.state.status = { is_sleeping: false, current: null, last_woke_at: null };
  const before = s.server.requests.length;
  undo.click();
  await s.tick();
  assert.deepEqual(s.server.sleeps["baby-a"], []);
  assert.deepEqual(s.server.requests.slice(before), ["POST /api/babies/baby-a/sleep/s1/discard"], "no status reload for baby B");
});

test("a refused Undo shows the server's message and reloads the status", async () => {
  const s = await afterDoubleTap();
  // The consultant commented on it meanwhile: the server refuses to remove it.
  s.server.sleeps["baby-a"][0].comment_count = 1;
  s.undoButton().click();
  await s.tick();
  assert.equal(s.toastText(), "This sleep has a note or comments");
  assert.equal(s.server.sleeps["baby-a"].length, 1);
});

test("hideUndo takes an Undo toast away, not a plain one (background, baby switch)", async () => {
  const s = await afterDoubleTap();
  s.app.hideUndo();
  assert.equal(s.$("toast").hidden, true);
  assert.equal(s.undoButton(), null);
  s.app.toast("plain");
  s.app.hideUndo();
  assert.equal(s.$("toast").hidden, false, "a plain message stays");
});

test("hideUndo is wired to going to the background and to the baby list on More (#310)", () => {
  assert.match(APP_JS, /visibilitychange", \(\) => \{ if \(document\.visibilityState === "hidden"\) hideUndo\(\); \}\)/);
  assert.match(APP_JS, /\{ hideUndo\(\); show\("main"\); selectBaby\(row\.dataset\.id\); \}/);
});

test("signing out hides the Undo toast (review on #117)", async () => {
  const s = await afterDoubleTap();
  s.app.onAuthChange("SIGNED_OUT");
  assert.equal(s.$("toast").hidden, true, "no toast over the log-in screen");
  assert.equal(s.undoButton(), null, "no Undo to tap after signing out");
  assert.equal(s.ctx.authShown, "auth.err.loginAgain", "the log-in screen is shown");
  assert.equal(s.ctx.state.baby, null);
});

// ---------------- delete confirmation (#18) ----------------
const LOGGED = { id: "s9", baby_id: "baby-a", start_at: "2026-12-06T11:30:00.123456+00:00", end_at: "2026-12-06T12:30:00+00:00", notes: null, comment_count: 0 };

test("Delete stays disabled until the fresh note and comments are read", async () => {
  const s = sandbox();
  s.ctx.hold = (url) => url.includes("/sleep?");
  const open = s.app.openDeleteConfirm(LOGGED);
  assert.equal(s.$("delete-dialog").open, true);
  assert.equal(s.$("delete-confirm").disabled, true, "disabled while the fresh read is pending");
  const [req] = s.ctx.held;
  const q = new URL(req.url, "http://x").searchParams;
  assert.equal(q.get("limit"), "1");
  assert.ok(Date.parse(q.get("until")) > Date.parse(LOGGED.start_at), "the row itself is included");
  req.resolve([{ ...LOGGED }]);
  await open;
  assert.equal(s.$("delete-confirm").disabled, false);
  assert.equal(s.$("delete-warning").hidden, true, "nothing to warn about");
});

test("the warning uses the fresh comment count and note, not the log's", async () => {
  const s = sandbox();
  s.ctx.hold = (url) => url.includes("/sleep?");
  // The log said: no note, no comments. Since then: 2 comments.
  let open = s.app.openDeleteConfirm(LOGGED);
  s.ctx.held.shift().resolve([{ ...LOGGED, comment_count: 2 }]);
  await open;
  assert.equal(s.$("delete-warning").hidden, false);
  assert.equal(s.$("delete-warning").textContent, "deleteSleep.comments");
  // And a note added by the other parent, with 1 comment.
  open = s.app.openDeleteConfirm(LOGGED);
  s.ctx.held.shift().resolve([{ ...LOGGED, notes: "added meanwhile", comment_count: 1 }]);
  await open;
  assert.equal(s.$("delete-warning").textContent, "deleteSleep.noteAndComments.one");
});

test("if the fresh read fails, the log's values still give the warning", async () => {
  const s = sandbox();
  s.ctx.hold = (url) => url.includes("/sleep?");
  const open = s.app.openDeleteConfirm({ ...LOGGED, notes: "logged note" });
  s.ctx.held.shift().reject(new Error("Offline"));
  await open;
  assert.equal(s.$("delete-confirm").disabled, false);
  assert.equal(s.$("delete-warning").textContent, "deleteSleep.note");
});

test("a fresh read that returns another sleep leaves the log's values (#130)", async () => {
  // The sleep was deleted meanwhile (or its start changed): the newest row before it is another
  // sleep, with 2 comments. Those aren't this sleep's: the log said none, so no warning.
  const s = sandbox();
  s.ctx.hold = (url) => url.includes("/sleep?");
  const open = s.app.openDeleteConfirm(LOGGED);
  s.ctx.held.shift().resolve([{ ...LOGGED, id: "s8", start_at: "2026-12-06T09:00:00+00:00", notes: "other note", comment_count: 2 }]);
  await open;
  assert.equal(s.$("delete-confirm").disabled, false);
  assert.equal(s.$("delete-warning").hidden, true, "the other sleep's note and comments are not this one's");
});

test("a fresh read that returns no sleep leaves the log's values (#130)", async () => {
  const s = sandbox();
  s.ctx.hold = (url) => url.includes("/sleep?");
  const open = s.app.openDeleteConfirm({ ...LOGGED, notes: "logged note", comment_count: 1 });
  s.ctx.held.shift().resolve([]);
  await open;
  assert.equal(s.$("delete-confirm").disabled, false);
  assert.equal(s.$("delete-warning").textContent, "deleteSleep.noteAndComments.one", "the log's note and comment");
});

test("the delete confirmation's warning texts (#18)", () => {
  const s = sandbox();
  assert.equal(s.app.deleteWarning(false, 0), null);
  assert.equal(s.app.deleteWarning(true, 0), "deleteSleep.note");
  assert.equal(s.app.deleteWarning(false, 1), "deleteSleep.comments.one");
  assert.equal(s.app.deleteWarning(false, 3), "deleteSleep.comments");
  assert.equal(s.app.deleteWarning(true, 1), "deleteSleep.noteAndComments.one");
  assert.equal(s.app.deleteWarning(true, 2), "deleteSleep.noteAndComments");
});


// ---------------- "Still asleep: reopen": only where the server allows it (#29, #175) ----------------
/** The log on screen with one finished sleep as its newest row; returns the row. `can_reopen`
 * is the server's answer for that row (GET /sleep, the same rule as POST /reopen, #175). */
function logWith(s, sleep, canReopen) {
  s.server.sleeps["baby-a"].push(sleep);
  const row = { ...sleep, duration_minutes: 60, comment_count: 0, can_reopen: canReopen };
  s.ctx.state.log = { babyId: "baby-a", rows: [row] };
  return row;
}
const H = 3600e3;

test("reopen is not offered on a sleep the app stopped automatically (#29)", async () => {
  const s = sandbox();
  const auto = logWith(s, { id: "a1", baby_id: "baby-a", start_at: new Date(s.clock.now - 5 * H).toISOString(),
    end_at: new Date(s.clock.now - 3 * H).toISOString(), end_reason: "auto_limit", notes: null }, false);
  await s.app.openSleep(auto);
  assert.equal(s.$("sleep-reopen").hidden, true);
  // A sleep ended with WAKE UP a few minutes ago, which the server allows: still offered.
  const t = sandbox();
  const woke = logWith(t, { id: "b1", baby_id: "baby-a", start_at: new Date(t.clock.now - 40 * 6e4).toISOString(),
    end_at: new Date(t.clock.now - 5 * 6e4).toISOString(), end_reason: "button", notes: null }, true);
  await t.app.openSleep(woke);
  assert.equal(t.$("sleep-reopen").hidden, false);
});

test("reopen is not offered on a typed sleep past its automatic stop time (#175)", async () => {
  // The issue's case: the newest sleep, typed in, not stopped automatically, but past its stop
  // time, so the server says it can't be reopened.
  const s = sandbox();
  const row = logWith(s, { id: "b1", baby_id: "baby-a", start_at: new Date(s.clock.now - 5 * H).toISOString(),
    end_at: new Date(s.clock.now - 3.5 * H).toISOString(), end_reason: "manual", notes: null }, false);
  await s.app.openSleep(row);
  assert.equal(s.$("sleep-reopen").hidden, true);
});

test("a row without the server's flag offers no reopen (#175)", async () => {
  // A log cached by an older version of the app has no can_reopen: no button rather than a refusal.
  const s = sandbox();
  const row = logWith(s, { id: "b1", baby_id: "baby-a", start_at: new Date(s.clock.now - 40 * 6e4).toISOString(),
    end_at: new Date(s.clock.now - 5 * 6e4).toISOString(), end_reason: "button", notes: null }, undefined);
  await s.app.openSleep(row);
  assert.equal(s.$("sleep-reopen").hidden, true);
});

test("a reopen refused on a stale screen shows a translated message and hides the button (#29, #175)", async () => {
  // The log was read before the stop time; the parent taps after it.
  const s = sandbox();
  const row = logWith(s, { id: "b1", baby_id: "baby-a", start_at: new Date(s.clock.now - 4 * H).toISOString(),
    end_at: new Date(s.clock.now - 3.5 * H).toISOString(), end_reason: "manual", notes: null,
    auto_stop_at: new Date(s.clock.now - H).toISOString() }, true);
  await s.app.openSleep(row);
  assert.equal(s.$("sleep-reopen").hidden, false);
  await s.app.onReopenSleep(); await s.tick();
  assert.equal(s.$("sleep-error").textContent, "sleep.reopenRefused", "translated, never the server's English");
  assert.equal(s.$("sleep-dialog").open, true, "the sheet stays, so the parent can tap Edit");
  assert.equal(s.$("sleep-reopen").hidden, true, "not offered again");
  assert.notEqual(s.toastText(), "sleep.reopened");
  assert.equal(s.server.sleeps["baby-a"][0].end_at, row.end_at);
  assert.equal(s.ctx.logReloads ?? 0, 0);
  assert.equal(s.$("sleep-reopen").disabled, false);
});

test("a reopen that fails for another reason (offline) keeps its own message and the button", async () => {
  const s = sandbox();
  const row = logWith(s, { id: "b1", baby_id: "baby-a", start_at: new Date(s.clock.now - 40 * 6e4).toISOString(),
    end_at: new Date(s.clock.now - 5 * 6e4).toISOString(), end_reason: "button", notes: null }, true);
  await s.app.openSleep(row);
  s.ctx.hold = (url) => url.endsWith("/reopen");
  const tap = s.app.onReopenSleep();
  s.ctx.held.shift().reject(Object.assign(new Error("common.offline"), { status: 0 }));
  await tap; await s.tick();
  assert.equal(s.$("sleep-error").textContent, "common.offline");
  assert.equal(s.$("sleep-reopen").hidden, false, "worth another try");
});

test("a reopen of a sleep deleted meanwhile closes the sheet, says so and reloads the log (#412)", async () => {
  // The other parent deleted the sleep while this sheet was open: the server answers 404.
  const s = sandbox();
  const row = logWith(s, { id: "b1", baby_id: "baby-a", start_at: new Date(s.clock.now - 40 * 6e4).toISOString(),
    end_at: new Date(s.clock.now - 5 * 6e4).toISOString(), end_reason: "button", notes: null }, true);
  s.$("view-log").hidden = false; s.$("view-main").hidden = true;
  await s.app.openSleep(row);
  s.ctx.hold = (url) => url.endsWith("/reopen");
  const tap = s.app.onReopenSleep();
  s.ctx.held.shift().reject(vm.runInContext('new ApiError("Sleep entry not found", 404)', s.ctx));
  await tap; await s.tick();
  assert.equal(s.$("sleep-dialog").open, false, "nothing left to do on that sleep");
  assert.equal(s.toastText(), "comments.sleepGone", "the app's words, never the server's English");
  assert.equal(s.$("sleep-error").textContent, "");
  assert.equal(s.ctx.logReloads, 1, "the log reloads, so the deleted sleep leaves it");
  assert.equal(s.$("sleep-reopen").disabled, false);
});
