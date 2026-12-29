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
//     timer is cleared after a normal answer;
//   - #29: WAKE UP on a sleep past its automatic-stop limit asks "end it now, or at the
//     automatic stop time?" before sending anything: "now" sends the WAKE UP's tap time, "at the limit" sends
//     the limit as the tap's time; both retry and match a lost answer like any tap, also when the
//     server had already stopped the sleep at the limit; Cancel or a cancel (baby switch,
//     another screen) sends nothing; a sleep within its limit asks nothing.
//   - #261: Log out with this person's taps waiting asks first ("N taps ... will be deleted");
//     Log out anyway deletes only their waiting taps and not-saved list, then signs out; Cancel
//     and ✕ change nothing; with nothing waiting it logs out at once (and still forgets their
//     not-saved list); a sync running meanwhile adds nothing back.
//   - #194: a question about the log (#30) whose answer arrives after a tap on this phone
//     (saved, or kept offline) or an Undo doesn't open, and isn't counted as shown.
//   - #253: the big button's toast and the "Earlier…" sheet show a refusal in the app's words
//     (the four codes as the Add / Edit sheet says them, "already sleeping" / "not sleeping"
//     by their text); a refusal without a code, a lost connection and a 5xx as before. The
//     fake server sends the same codes as services/sleep.py.
// Run by tests/test_tap_time_retry.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");
// The offline queue's module (#26), which app.js imports: its exports become plain names here.
const QUEUE_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "tapqueue.js"), "utf8")
  .replace(/^export /gm, "");

/** Source of a top-level `function name` / `async function name` / `class name` in app.js
 *  (see switch_baby_card.test.cjs): from its first line to the first `}` at the start of a line. */
function topLevel(name, kind = "function") {
  const start = new RegExp(`^(?:async\\s+)?${kind}\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}
const { constLine, constDecl } = require("./helpers.cjs");

const CODE = [
  QUEUE_JS,
  "function hideUnread() {} // the unread-comments badge (#20) has its own test",
  topLevel("ApiError", "class"),
  ...["latestRequest", "STATUS_RETRY_MS", "UNDO_MS", "MISTAP_MINUTES", "TAP_RETRY_MS", "TAP_TIMEOUT_MS",
    "TAP_MAX_AGE_MS", "TAP_CHECK_WAIT_MS", "TAP_CHECK_TIMEOUT_MS", "TAP_RECHECK_MS", "FUTURE_REFUSALS", "ALREADY_SLEEPING", "WAKE_BEFORE_START", "SLEEP_ENDED_MEANWHILE", "TAP_REFUSAL_KEYS", "when",
    "tapQueue", "droppedTaps", "SYNC_RETRY_MS", "SYNC_RETRY_MAX_MS", "sync",
    // The questions about the log (#30), for a question that arrives after a tap (#194).
    "ALREADY_ANSWERED", "promptKey", "promptPath"].map(constLine),
  constDecl("BULK_PROBLEM_KEYS"),
  ...["toastHome", "toast", "startRequest", "refreshStatus", "drawBigLinks", "hideEarlierLink", "stopStatusRetry", "showStatusFailed",
    "renderStatus", "stopTimer", "logStartOrStop", "toastLogged", "isMistap", "undoMistap", "onBigButton", "logChanged",
    "saveTap", "sendTap", "tapThatLanded", "lastLook", "tapSaved", "noteTimeout", "tapPause", "postStartOrStop", "noAnswer", "cancelTap", "hideTapRetrying", "isTemporary", "selectBaby", "holdCardSpace", "forgetCard", "hideUndo", "apiFetch", "withTimeLimit", "beforeDeadline",
    "askOverdue", "answerOverdue", "fmtDur", "refusedTap", "autoStoppedSleep", "fixAutoStop", "whenProblem",
    "onWhenSubmit", "saveWhen", "endedMeanwhile", "isSleepGone", "closeGoneSleep", "showSheetError",
    // A refusal in the app's words (#253): the Add / Edit sheet's words for its code.
    "startStopRefusalText", "sleepRefusalText",
    // The offline queue (#26).
    "mayHaveLanded", "queuedTaps", "withQueued", "keepTap", "renderSyncStatus", "scheduleSync", "syncTaps", "sendQueued", "stopSync", "ownTap",
    "renderDroppedTaps", "dismissDroppedTaps",
    // A question that arrives after a tap on this phone is dropped (#194).
    "mainScreenBusy", "checkPrompt", "openGapPrompt", "openReview", "answerReview",
    // Log out with taps waiting (#261), and the rest of the person it deletes (#363).
    "onLogOutButton", "onSwitchAccount", "onLogOutAnyway", "forgetPhoneTaps", "forgetPerson", "forgetBabyOnPhone", "logOut"].map((n) => topLevel(n)),
  // "Tell us about {baby}" (#455): its own test.
  "function checkDetailsPrompt() {}",
  // Which Log out the question is for (#522).
  constLine("logOutChoice"),
  // Log out and its question's buttons, wired as at the bottom of app.js (#261).
  ...APP_JS.split("\n").filter((line) => line.startsWith('$("logout-') || line.startsWith('$("invite-switch")')),
  // The "not saved" notice's Dismiss button, wired as at the bottom of app.js (#231).
  ...APP_JS.split("\n").filter((line) => line.startsWith('$("dropped-')),
  // The overdue sheet's buttons, wired as at the bottom of app.js (#29).
  ...APP_JS.split("\n").filter((line) => line.startsWith('$("overdue-')),
  // The "Earlier…" sheet's Save and Cancel, which the "stopped automatically" question reuses.
  ...APP_JS.split("\n").filter((line) => ['$("when-form")', '$("when-cancel")', '$("when-close")'].some((p) => line.startsWith(p))),
  "globalThis.app = { ApiError, checkPrompt, onBigButton, refreshStatus, selectBaby, cancelTap, apiFetch, TAP_RETRY_MS, TAP_TIMEOUT_MS, when, syncTaps, sync, tapQueue, stopSync, droppedTaps };",
].join("\n");

/** A page element with just what these functions touch, children included (the toast). */
function element(tag = "div", id = "") {
  const classes = new Set();
  const listeners = {};
  let text = "";
  return {
    tag, id, hidden: false, disabled: false, innerHTML: "", attrs: {}, children: [], className: "", type: "",
    style: {}, offsetHeight: 0, // holdCardSpace measures the card on a baby switch (#108)
    // How often a sheet was scrolled to this element (showSheetError, #463).
    scrolled: 0, scrollIntoView() { this.scrolled += 1; },
    get textContent() { return text + this.children.map((c) => c.textContent).join(""); },
    set textContent(v) { text = String(v); this.children = []; },
    append(...nodes) { this.children.push(...nodes); },
    classList: {
      add: (c) => classes.add(c), remove: (c) => classes.delete(c),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(ev, fn, opts = {}) { (listeners[ev] ||= []).push({ fn, once: Boolean(opts.once) }); },
    dispatch(ev) {
      const ls = listeners[ev] || [];
      listeners[ev] = ls.filter((l) => !l.once);
      for (const l of ls) l.fn();
    },
    click() { this.dispatch("click"); },
    // A <dialog>: closing it fires "close", as in the browser (#29's overdue sheet).
    open: false,
    showModal() { this.open = true; },
    close() { if (!this.open) return; this.open = false; this.dispatch("close"); },
    querySelectorAll: () => [], // the "Earlier…" sheet's quick buttons (#30), not clicked here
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
  // A 409 may carry a fixed code (#112), like the real one's ``code``.
  // What GET /sleep/prompt answers (#30): set by a test, null for no question.
  const questions = { prompt: null };
  const refuse = (msg, status = 409, code = null) => { throw Object.assign(new ApiError(msg, status), code ? { code } : {}); };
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
      return { is_sleeping: Boolean(cur), current: cur ? out(cur) : null, last_woke_at: done[0]?.end_at ?? null,
        auto_stop_at: cur?.auto_stop_at ?? null };
    }
    if (tail === "prompt") return { prompt: questions.prompt };
    if (url.includes("/sleep?")) { // GET /sleep?limit=n: newest first by start
      const limit = Number(new URL(url, "http://x").searchParams.get("limit"));
      return [...list].sort((a, b) => Date.parse(b.start_at) - Date.parse(a.start_at)).slice(0, limit).map(out);
    }
    // The server answers in microseconds ("…:00.250000+00:00"), like Pydantic does.
    const at = body?.at ? new Date(body.at).toISOString().replace("Z", "000+00:00") : null;
    if (tail === "start") {
      if (open(baby)) refuse("Baby is already sleeping");
      if (at && Date.parse(at) > clock.server) refuse("Start time cannot be in the future", 409, "start_in_future");
      // _check_overlap: an open sleep from here on may not start inside a finished one.
      const start = Date.parse(at ?? now);
      if (list.some((x) => x.end_at && Date.parse(x.end_at) > start)) refuse("Overlaps an existing sleep entry", 409, "overlaps_existing");
      const s = { id: `s${++n}`, baby_id: baby, start_at: at ?? now, end_at: null };
      list.push(s);
      return out(s);
    }
    if (tail === "stop") {
      // Never replaces an automatic stop (#29, Yotam on PR #157): only an open sleep.
      const s = open(baby);
      if (!s) refuse("Baby is not sleeping");
      // A waiting WAKE UP names the sleep it saw (Yotam on #231): another open sleep is refused.
      if (body?.sleep_id && body.sleep_id !== s.id) refuse("A different sleep is running now", 409, "different_sleep_open");
      if (at && Date.parse(at) > clock.server) refuse("Wake-up time cannot be in the future", 409, "end_in_future");
      const end = at ?? now;
      if (Date.parse(end) <= Date.parse(s.start_at)) refuse("Wake-up time must be after the sleep start", 409, "end_before_start");
      s.end_at = end;
      // The popup's "At the automatic stop time" says so explicitly (#189); the server still
      // checks the time against the limit.
      s.end_reason = body?.at_limit && at && Date.parse(at) === Date.parse(s.auto_stop_at) ? "auto_limit" : "button";
      return out(s);
    }
    if (method === "PATCH") { // the edit (update_session), here only a new end time
      const s = list.find((x) => x.id === tail);
      const end = new Date(body.end_at).toISOString();
      if (Date.parse(end) > clock.server) refuse("Wake-up time cannot be in the future", 409, "end_in_future");
      if (Date.parse(end) <= Date.parse(s.start_at)) refuse("Wake-up time must be after the sleep start", 409, "end_before_start");
      if (list.some((x) => x !== s && x.end_at && Date.parse(x.start_at) < Date.parse(end) && Date.parse(x.end_at) > Date.parse(s.start_at))) {
        refuse("Overlaps an existing sleep entry", 409, "overlaps_existing");
      }
      s.end_at = end;
      s.end_reason = "manual";
      return out(s);
    }
    if (tail.endsWith("/discard")) {
      list.splice(list.findIndex((s) => tail.startsWith(s.id)), 1);
      return null;
    }
    throw new Error(`unexpected ${method} ${url}`);
  }
  return { handle, sleeps, questions };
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
function sandbox({ store = null, userId = null } = {}) {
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
    $,
    // No sheet open: toastHome() puts the toast in the body (#151, toast_over_sheet.test.cjs).
    document: { createElement: (tag) => element(tag), body: element("body"), activeElement: null, querySelectorAll: () => [],
      // checkPrompt's "another sheet is open" (#30): the first open sheet, if any.
      querySelector: () => Object.values(els).find((e) => e.open) || null },
    state: { me: { id: userId, babies: BABIES }, baby: BABIES[0], status: null, timer: null, statusRetry: null, tap: null,
      prompt: null, promptsShown: new Set(), logChanges: 0 },
    // `store`: localStorage for the offline queue (#26). The default keeps nothing, like a
    // phone in private mode: the queue can't keep a tap, so the #16 messages stay as they were.
    store: store ?? { get: () => null, set() {}, del() {} }, fillBabyList() {}, applyTheme() {},
    // Sign-out's clean-up of the baby details forms (#455): tested in e2e/test_baby_details.py.
    forgetBabyDetailsForms() {},
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    renderDashboard: () => {}, openLog: async () => {}, isParent: () => true,
    offerSleepTags() {}, // the where/how chips card (#21) has its own test (sleep_tags.test.cjs)
    // Today's bars (#311) have their own tests (today_bars.test.cjs, e2e/test_today.py).
    loadTodayBars() {}, drawTodayBars() {},
    fmtSleepDay: (d) => `sleepDay(${d})`,
    fmtTime: (iso) => iso, sinceText: (iso) => `since(${iso})`, bigIcon: (name) => `icon:${name}`, fmtDur: (m) => `${m}m`, fmtDay: (iso) => `day(${iso})`,
    // The sheet's picker on the baby's clock (UTC here), to the minute; and back.
    toBabyInput: (d) => new Date(typeof d === "string" ? Date.parse(d) : Number(d)).toISOString().slice(0, 16),
    fromBabyInput: (v) => (v ? Date.parse(`${v}:00Z`) : NaN),
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    t: (k, vars) => (vars ? `${k} ${JSON.stringify(vars)}` : k),
    tn: (k, n) => `${k} ${n}`,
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
    if (fault?.status) { // a given refusal, with its code if any
      return Promise.reject(Object.assign(new ApiError(fault.message, fault.status), fault.code ? { code: fault.code } : {}));
    }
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
  $("when-form").at = { value: "", max: "", min: "" }; // the sheet's time picker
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
  assert.ok(s.toasts.some((x) => x.msg === "main.tapAlreadyAsleep"), "in the app's words (#253)");
  assert.ok(!s.toasts.some((x) => x.msg === "Baby is already sleeping"), "never the server's English");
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
  assert.ok(s.toasts.some((x) => x.msg === "main.tapAlreadyAsleep"), "in the app's words (#253)");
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
  assert.ok(s.toasts.some((x) => x.msg === "bulk.err.endBeforeStart"), "its code in the app's words (#253)");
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
  assert.ok(s.toasts.some((x) => x.msg === "bulk.err.overlapsLog"), "its code in the app's words (#253)");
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
  assert.equal(s.lastToast(), "bulk.err.endBeforeStart");
  assert.equal(s.server.sleeps["baby-a"][0].end_at, null);

  const u = sandbox();
  u.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 - 6e4), end_at: iso(T0 - 30_000) });
  await u.app.refreshStatus();
  u.clock.phone = T0 - 2 * 6e4;
  await u.app.onBigButton(); await u.tick();
  assert.equal(u.posts("/start").length, 1);
  assert.equal(u.lastToast(), "bulk.err.overlapsLog");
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

test("the later reload after \"Couldn't confirm\" is an automatic one: if it fails, no extra 5 s retry is chained (#107)", async () => {
  const s = await unconfirmed();
  const h = recheck(s);
  assert.ok(h);
  s.ctx.state.status = null; // nothing on screen to keep, so a failed reload shows "Try again"
  s.faults.push({ match: "/sleep/status", kind: "network" });
  h.fired = true; h.fn(); await s.tick();
  const statusRetry = s.timers.find((t) => !t.cleared && !t.fired && t.ms === 5000);
  assert.equal(statusRetry, undefined, "a failed recheck schedules no further status retry");
});

test("two taps in a row that each end \"Couldn't confirm\": one later reload waiting, not two", async () => {
  const s = await unconfirmed();
  assert.ok(recheck(s));
  s.faults.push({ match: "/sleep/start", kind: "late" }, { match: "/sleep/start", kind: "late" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await s.fireCheck();
  await press;
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
  const waiting = s.timers.filter((t) => !t.cleared && !t.fired && t.ms === 8000);
  assert.equal(waiting.length, 1, "the first tap's later reload was replaced, not left running");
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


// ---------------- #29: WAKE UP on a sleep past its automatic-stop limit ----------------
const NAP_START = T0 - 9 * 3600e3; // 9 h ago
const LIMIT = T0 - 6 * 3600e3; // the 3 h nap limit ran out 6 h ago
/** Baby A asleep since NAP_START, its status loaded before the limit (the phone kept it on
 *  screen), so WAKE UP comes after the limit. ``stoppedMeanwhile``: another read (the other
 *  parent) has since stopped it at the limit on the server. */
async function overdueOnMain({ stoppedMeanwhile = false } = {}) {
  const s = sandbox();
  const nap = { id: "nap", baby_id: "baby-a", start_at: iso(NAP_START), end_at: null, auto_stop_at: iso(LIMIT) };
  s.server.sleeps["baby-a"].push(nap);
  await s.app.refreshStatus();
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  if (stoppedMeanwhile) Object.assign(nap, { end_at: iso(LIMIT), end_reason: "auto_limit" });
  return { s, nap };
}
/** Tap WAKE UP: the question is asked and nothing is sent yet. Returns { press }, the pending
 *  press (wrapped: an async function returning it would wait for it). */
async function tapAndAsk(s) {
  const press = s.app.onBigButton();
  await s.tick();
  assert.equal(s.$("overdue-dialog").open, true, "the question is asked");
  assert.match(s.$("overdue-question").textContent, /^overdue\.question /);
  const vars = JSON.parse(s.$("overdue-question").textContent.slice("overdue.question ".length));
  assert.equal(vars.time, iso(LIMIT), "the automatic stop time");
  // fmtDur keeps a duration whole with no-break spaces (#78), here in the fake t()'s text too.
  assert.equal(vars.dur, "dur.hm\u00a0{\"h\":9,\"m\":\"00\"}", "running 9 h");
  assert.equal(s.$("overdue-limit").textContent, `overdue.endAtLimit {"time":"${iso(LIMIT)}"}`);
  assert.equal(s.posts("/stop").length, 0, "nothing sent before the answer");
  assert.equal(s.$("big-btn").disabled, true);
  return { press };
}

test("overdue WAKE UP, \"End it now\": the WAKE UP's tap time is sent and logged", async () => {
  const { s, nap } = await overdueOnMain();
  const { press } = await tapAndAsk(s);
  // The parent reads the question for 20 s: the wake-up is still the moment of the tap.
  s.clock.phone += 20_000; s.clock.server += 20_000;
  s.$("overdue-now").click();
  await press; await s.tick();
  assert.equal(s.$("overdue-dialog").open, false);
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [{ at: iso(T0) }]);
  assert.equal(nap.end_at, iso(T0).replace("Z", "000+00:00"));
  assert.equal(nap.end_reason, "button");
  assert.equal(s.server.sleeps["baby-a"].length, 1, "no second sleep");
  assert.equal(s.lastToast(), "main.wokeLogged");
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(s.$("big-btn").disabled, false);
});

test("overdue WAKE UP, \"At the automatic stop time\": the limit is the tap's time; a lost answer and its retry save it once", async () => {
  const { s, nap } = await overdueOnMain();
  const { press } = await tapAndAsk(s);
  s.faults.push({ match: "/sleep/stop", kind: "lost" }); // saved, but the answer is lost
  s.$("overdue-limit").click();
  await s.tick();
  assert.equal(s.lastToast(), "main.tapRetrying");
  await s.fireRetry();
  await press; await s.tick();
  // The retry got "not sleeping" and found the newest sleep ending at exactly the limit.
  // Both say it is the popup's choice (#189), so the server saves it as an automatic stop.
  const sent = { at: iso(LIMIT), at_limit: true };
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [sent, sent]);
  assert.equal(Date.parse(nap.end_at), LIMIT);
  assert.equal(nap.end_reason, "auto_limit");
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.lastToast(), "main.wokeLogged");
  assert.ok(!s.toasts.some((x) => x.msg === "Baby is not sleeping"));
  assert.equal(s.$("big-btn").disabled, false);
});

// ---- #29, Yotam on PR #157: a WAKE UP never replaces an automatic stop; the app asks instead ----
/** "End it now" on a sleep another read has already stopped at the limit: the server says
 *  "not sleeping", and the "stopped automatically: when did the baby wake up?" sheet opens. */
async function endNowOnAutoStopped() {
  const { s, nap } = await overdueOnMain({ stoppedMeanwhile: true });
  const { press } = await tapAndAsk(s);
  s.clock.phone += 20_000; s.clock.server += 20_000; // reading the question takes 20 s
  s.$("overdue-now").click();
  await press; await s.tick();
  return { s, nap };
}

test("overdue WAKE UP, \"End it now\" after the app stopped it: the sheet asks when the baby woke, with the tap time", async () => {
  const { s, nap } = await endNowOnAutoStopped();
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [{ at: iso(T0) }], "sent once, not retried");
  assert.equal(s.$("when-dialog").open, true);
  assert.equal(s.app.when.mode, "fixEnd");
  assert.equal(s.$("when-title").textContent,
    `when.autoStoppedTitle {"time":"${iso(LIMIT)}","baby":"Synthetic A"}`);
  assert.equal(s.$("when-pick-label").textContent, "when.wokeAt");
  assert.equal(s.$("when-options").innerHTML, "", "no quick buttons");
  assert.equal(s.$("when-form").at.value, iso(T0).slice(0, 16), "the tap time, not the answer's");
  assert.equal(s.$("when-form").at.min, iso(NAP_START).slice(0, 16));
  // The automatic end is untouched, and nothing says "not saved" or "not sleeping".
  assert.deepEqual([nap.end_at, nap.end_reason], [iso(LIMIT), "auto_limit"]);
  assert.ok(!s.toasts.some((x) => ["Baby is not sleeping", "main.tapNotSaved"].includes(x.msg) || /tapNotSavedEnded/.test(x.msg)));
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(s.$("big-btn").disabled, false);
});

test("the sheet's Save edits the end to the exact tap time (the server's edit: manual)", async () => {
  const { s, nap } = await endNowOnAutoStopped();
  s.ctx.onWhenSubmit({ preventDefault() {} });
  await s.tick();
  const patches = s.requests.filter((r) => r.method === "PATCH");
  assert.equal(patches.length, 1);
  assert.ok(patches[0].url.endsWith("/sleep/nap"));
  assert.deepEqual(plain(patches[0].body), { end_at: iso(T0) }, "the tap's own minute: its exact time");
  assert.deepEqual([nap.end_at, nap.end_reason], [iso(T0), "manual"]);
  assert.equal(s.$("when-dialog").open, false);
  assert.equal(s.lastToast(), "when.endUpdated");
});

test("the sheet's Save with another picked time sends that time", async () => {
  const { s, nap } = await endNowOnAutoStopped();
  s.$("when-form").at.value = iso(T0 - 2 * 3600e3).slice(0, 16);
  s.ctx.onWhenSubmit({ preventDefault() {} });
  await s.tick();
  const [patch] = s.requests.filter((r) => r.method === "PATCH");
  assert.deepEqual(plain(patch.body), { end_at: new Date(Math.floor((T0 - 2 * 3600e3) / 6e4) * 6e4).toISOString() });
  assert.equal(nap.end_reason, "manual");
});

test("the sheet's Save refused by the server: its message shows, the sheet stays, nothing changes", async () => {
  const { s, nap } = await endNowOnAutoStopped();
  // The other parent logged a sleep meanwhile that the tap time would overlap.
  s.server.sleeps["baby-a"].push({ id: "later", baby_id: "baby-a", start_at: iso(T0 - 3600e3), end_at: iso(T0 - 1800e3) });
  s.ctx.onWhenSubmit({ preventDefault() {} });
  await s.tick();
  assert.equal(s.$("when-error").textContent, "bulk.err.overlapsLog", "in the app's words (#253)");
  assert.equal(s.$("when-error").scrolled, 1, "brought into view, also on a short screen (#463)");
  assert.equal(s.$("when-dialog").open, true);
  assert.deepEqual([nap.end_at, nap.end_reason], [iso(LIMIT), "auto_limit"]);
});

test("the sheet's checks before sending: before the start, or in the future", async () => {
  const { s } = await endNowOnAutoStopped();
  s.$("when-form").at.value = iso(NAP_START - 6e4).slice(0, 16);
  s.ctx.onWhenSubmit({ preventDefault() {} });
  assert.match(s.$("when-error").textContent, /^when\.err\.beforeStart /);
  assert.equal(s.$("when-error").scrolled, 1, "each refusal is brought into view (#463)");
  s.$("when-form").at.value = iso(s.clock.phone + 3600e3).slice(0, 16);
  s.ctx.onWhenSubmit({ preventDefault() {} });
  assert.equal(s.$("when-error").textContent, "when.err.pickPast");
  assert.equal(s.$("when-error").scrolled, 2);
  await s.tick();
  assert.equal(s.requests.filter((r) => r.method === "PATCH").length, 0);
});

test("the sheet's Cancel (or a baby switch) keeps the automatic end", async () => {
  for (const how of ["cancel", "switch"]) {
    const { s, nap } = await endNowOnAutoStopped();
    if (how === "cancel") s.$("when-cancel").click(); else s.app.selectBaby("baby-b");
    await s.tick();
    assert.equal(s.$("when-dialog").open, false);
    assert.equal(s.requests.filter((r) => r.method === "PATCH").length, 0);
    assert.deepEqual([nap.end_at, nap.end_reason], [iso(LIMIT), "auto_limit"]);
  }
});

test("the sheet has a ✕ that keeps the automatic end, like Cancel (#159)", async () => {
  const s0 = await overdueOnMain({ stoppedMeanwhile: true });
  s0.s.$("when-close").hidden = true; // as the page starts
  const { press } = await tapAndAsk(s0.s);
  s0.s.$("overdue-now").click();
  await press; await s0.s.tick();
  const { s, nap } = s0;
  assert.equal(s.$("when-close").hidden, false, "the ✕ is shown on this sheet");
  s.$("when-close").click();
  await s.tick();
  assert.equal(s.$("when-dialog").open, false);
  assert.equal(s.requests.filter((r) => r.method === "PATCH").length, 0);
  assert.deepEqual([nap.end_at, nap.end_reason], [iso(LIMIT), "auto_limit"]);
});

test("both WAKE UP tries failed, then the sheet opens: \"trying again…\" is taken away (#159)", async () => {
  const { s, nap } = await overdueOnMain({ stoppedMeanwhile: true });
  const { press } = await tapAndAsk(s);
  s.faults.push({ match: "/sleep/stop", kind: "503" }, { match: "/sleep/stop", kind: "503" });
  s.$("overdue-now").click();
  await s.tick();
  assert.equal(s.lastToast(), "main.tapRetrying");
  s.clock.phone += 3000; s.clock.server += 3000;
  await s.fireRetry();
  await s.fireCheck(); // the last look: the server answers, the tap isn't there
  await press; await s.tick();
  assert.equal(s.app.when.mode, "fixEnd");
  assert.equal(s.$("when-dialog").open, true, "the sheet asks when the baby woke");
  assert.equal(s.$("toast").hidden, true, "no \"trying again…\" left behind the sheet");
  assert.deepEqual([nap.end_at, nap.end_reason], [iso(LIMIT), "auto_limit"]);
});

test("the sheet's Save offers the where/how chips for that wake-up, like a WAKE UP just logged (#159)", async () => {
  const { s, nap } = await endNowOnAutoStopped();
  const offered = [];
  s.ctx.offerSleepTags = (sleep) => offered.push(sleep);
  s.ctx.onWhenSubmit({ preventDefault() {} });
  await s.tick();
  assert.equal(nap.end_reason, "manual");
  assert.equal(offered.length, 1);
  assert.deepEqual([offered[0].id, offered[0].baby_id, offered[0].end_at], ["nap", "baby-a", iso(T0)]);
});

test("the sheet's Save answered after a baby switch: no chips for the new baby (#159)", async () => {
  const { s } = await endNowOnAutoStopped();
  const offered = [];
  s.ctx.offerSleepTags = (sleep) => offered.push(sleep);
  s.faults.push({ match: "/sleep/nap", kind: "hold" });
  s.ctx.onWhenSubmit({ preventDefault() {} });
  await s.tick();
  s.app.selectBaby("baby-b");
  s.held.shift().release();
  await s.tick();
  assert.ok(!offered.some(Boolean), "no chips card for baby A's sleep on baby B's screen");
});

test("the sheet's Save answered after another screen opened: no chips on the main screen later (#159)", async () => {
  const { s } = await endNowOnAutoStopped();
  const offered = [];
  s.ctx.offerSleepTags = (sleep) => offered.push(sleep);
  s.faults.push({ match: "/sleep/nap", kind: "hold" });
  s.ctx.onWhenSubmit({ preventDefault() {} });
  await s.tick();
  s.$("view-main").hidden = true; s.app.cancelTap(); // what show() for another screen does
  s.held.shift().release();
  await s.tick();
  assert.ok(!offered.some(Boolean), "no chips card for a screen no longer shown");
});

/** "Edit start time" of the open nap: the "Earlier…" sheet in editStart mode, open. */
function editingStart(s, nap) {
  Object.assign(s.app.when, { mode: "editStart", sleep: nap, busy: false });
  s.$("when-dialog").showModal();
}

test("an edit of the start refused because the sleep ended meanwhile: sheet closed, a plain message, status reloaded (#159)", async () => {
  // Mom's phone shows the nap running; dad's phone has just stopped it automatically.
  const { s, nap } = await overdueOnMain({ stoppedMeanwhile: true });
  editingStart(s, nap);
  const ended = vm.runInContext("SLEEP_ENDED_MEANWHILE", s.ctx);
  s.faults.push({ match: "/sleep/nap", kind: { status: 409, message: ended } });
  const statusReads = () => s.requests.filter((r) => r.url.endsWith("/status")).length;
  const before = statusReads();
  await s.ctx.saveWhen(iso(T0 - 3600e3)); await s.tick();
  assert.equal(s.$("when-dialog").open, false, "no sheet left open on a sleep that has ended");
  assert.equal(s.$("when-error").textContent, "");
  assert.equal(s.lastToast(), "when.endedMeanwhile");
  assert.ok(!s.toasts.some((x) => x.msg === ended), "never the server's own words");
  assert.equal(statusReads(), before + 1, "the status is read again");
  assert.equal(s.$("big-text").textContent, "main.sleep", "the main screen now shows the baby awake");
});

test("an edit of the start from a phone that still showed the sleep running (it ended a while ago): the same (#159)", async () => {
  // Dad's phone stopped the nap a while ago; mom's phone still shows it running. Her PATCH
  // finds it ended, so the server gives its usual refusal for a start after the end.
  const { s, nap } = await overdueOnMain({ stoppedMeanwhile: true });
  editingStart(s, nap);
  s.faults.push({ match: "/sleep/nap", kind: { status: 409, message: "Wake-up time must be after the sleep start" } });
  await s.ctx.saveWhen(iso(T0 - 3600e3)); await s.tick();
  assert.equal(s.$("when-dialog").open, false);
  assert.equal(s.$("when-error").textContent, "");
  assert.equal(s.lastToast(), "when.endedMeanwhile");
  assert.equal(s.$("big-text").textContent, "main.sleep");
});

test("an edit of the start refused for another reason: the message stays in the sheet, as before", async () => {
  const { s, nap } = await overdueOnMain();
  editingStart(s, nap);
  s.faults.push({ match: "/sleep/nap", kind: "409x" });
  await s.ctx.saveWhen(iso(T0 - 3600e3)); await s.tick();
  // Still running on the server (the status read says so): a real refusal of this time.
  assert.equal(s.$("when-dialog").open, true);
  assert.equal(s.$("when-error").textContent, "Some other conflict");
  assert.equal(s.$("when-error").scrolled, 1, "brought into view (#463)");
});

test("a WAKE UP within the limit, or \"End it now\", never sends the popup's at_limit (#189)", async () => {
  const s = sandbox();
  s.server.sleeps["baby-a"].push({ id: "nap", baby_id: "baby-a", start_at: iso(NAP_START), end_at: null, auto_stop_at: iso(T0 + 3600e3) });
  await s.app.refreshStatus();
  await s.app.onBigButton(); await s.tick();
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [{ at: iso(T0) }]);
  assert.equal(s.server.sleeps["baby-a"][0].end_reason, "button");
});

test("overdue WAKE UP, \"At the automatic stop time\" after the app stopped it there: logged, no question", async () => {
  const { s, nap } = await overdueOnMain({ stoppedMeanwhile: true });
  const { press } = await tapAndAsk(s);
  s.$("overdue-limit").click();
  await press; await s.tick();
  assert.equal(s.$("when-dialog").open, false);
  assert.equal(s.lastToast(), "main.wokeLogged");
  assert.deepEqual([nap.end_at, nap.end_reason], [iso(LIMIT), "auto_limit"]);
  assert.equal(s.requests.filter((r) => r.method === "PATCH").length, 0);
});

test("a WAKE UP whose sleep the other parent ended (not automatically): the message, no question", async () => {
  const { s, nap } = await overdueOnMain();
  Object.assign(nap, { end_at: iso(LIMIT - 3600e3), end_reason: "button" });
  const { press } = await tapAndAsk(s);
  s.$("overdue-now").click();
  await press; await s.tick();
  assert.equal(s.$("when-dialog").open, false);
  assert.equal(s.lastToast(), `main.tapNotSavedEnded {"time":"${iso(LIMIT - 3600e3)}"}`);
});

test("the newest sleep was stopped automatically, but it isn't the one tapped for: no sheet, the message instead (#159)", async () => {
  // The tapped nap was stopped automatically; meanwhile a newer sleep (another one, also
  // stopped automatically) is the baby's newest. Fixing it with this tap's time would edit
  // a sleep the parent never pressed WAKE UP for.
  const { s, nap } = await overdueOnMain({ stoppedMeanwhile: true });
  const newer = { id: "newer", baby_id: "baby-a", start_at: iso(LIMIT + 3600e3),
    end_at: iso(LIMIT + 2 * 3600e3), end_reason: "auto_limit" };
  s.server.sleeps["baby-a"].push(newer);
  const { press } = await tapAndAsk(s);
  s.$("overdue-now").click();
  await press; await s.tick();
  assert.equal(s.$("when-dialog").open, false, "no \"when did the baby wake up?\" sheet");
  assert.equal(s.requests.filter((r) => r.method === "PATCH").length, 0);
  assert.deepEqual([nap.end_reason, newer.end_reason], ["auto_limit", "auto_limit"]);
  assert.equal(s.lastToast(), `main.tapNotSavedEnded {"time":"${iso(LIMIT + 2 * 3600e3)}"}`);
});

for (const how of ["switch", "leave"]) {
  test(`${how === "switch" ? "a baby switch" : "another screen"} while the app looks for the automatic stop: no sheet (#159)`, async () => {
    const { s, nap } = await overdueOnMain({ stoppedMeanwhile: true });
    const { press } = await tapAndAsk(s);
    s.faults.push({ match: "/sleep?limit=1", kind: "hold" }); // autoStoppedSleep's read waits
    s.$("overdue-now").click();
    await s.tick();
    const look = s.held.find((h) => h.url.endsWith("/baby-a/sleep?limit=1"));
    assert.ok(look, "the app is looking for baby A's newest sleep");
    // The tap itself is over (state.tap is null), so cancelTap has nothing to cancel here:
    // only the check after this read keeps the sheet off the new screen.
    if (how === "switch") s.app.selectBaby("baby-b");
    else { s.$("view-main").hidden = true; s.app.cancelTap(); } // what show() for another screen calls
    look.release();
    await press; await s.tick();
    assert.equal(s.$("when-dialog").open, false, "no sheet for a baby or a screen no longer shown");
    assert.equal(s.requests.filter((r) => r.method === "PATCH").length, 0);
    assert.deepEqual([nap.end_at, nap.end_reason], [iso(LIMIT), "auto_limit"]);
    assert.ok(!s.toasts.some((x) => /tapNotSaved/.test(x.msg)), "no result toast on the new screen");
  });
}

test("overdue WAKE UP, \"End it now\" after a 503: one retry with the same tap time", async () => {
  const { s, nap } = await overdueOnMain();
  const { press } = await tapAndAsk(s);
  s.faults.push({ match: "/sleep/stop", kind: "503" });
  s.$("overdue-now").click();
  await s.tick();
  s.clock.phone += 3000; s.clock.server += 3000;
  await s.fireRetry();
  await press; await s.tick();
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [{ at: iso(T0) }, { at: iso(T0) }]);
  assert.equal(Date.parse(nap.end_at), T0);
  assert.equal(s.lastToast(), "main.wokeLogged");
});

test("overdue WAKE UP, Cancel (or the sheet closed): nothing is sent, the button works again", async () => {
  for (const how of ["cancel", "close"]) {
    const { s, nap } = await overdueOnMain();
    const { press } = await tapAndAsk(s);
    if (how === "cancel") s.$("overdue-cancel").click(); else s.$("overdue-dialog").close();
    await press; await s.tick();
    assert.equal(s.$("overdue-dialog").open, false);
    assert.equal(s.posts("/stop").length, 0);
    assert.equal(nap.end_at, null);
    assert.equal(s.$("big-text").textContent, "main.wakeUp");
    assert.equal(s.$("big-btn").disabled, false, "usable again");
    // Asked again on the next tap.
    const { press: again } = await tapAndAsk(s);
    s.$("overdue-now").click();
    await again;
    assert.equal(s.posts("/stop").length, 1);
  }
});

test("overdue WAKE UP: a baby switch or another screen while asked closes it and sends nothing", async () => {
  for (const how of ["switch", "leave"]) {
    const { s } = await overdueOnMain();
    const { press } = await tapAndAsk(s);
    if (how === "switch") s.app.selectBaby("baby-b");
    else { s.$("view-main").hidden = true; s.app.cancelTap(); } // what show() for another screen calls
    await press; await s.tick();
    assert.equal(s.$("overdue-dialog").open, false);
    assert.equal(s.posts("/stop").length, 0);
    assert.ok(!s.toasts.some((x) => x.msg === "main.wokeLogged"));
  }
});

test("WAKE UP within the limit asks nothing", async () => {
  const s = sandbox();
  s.server.sleeps["baby-a"].push({ id: "nap", baby_id: "baby-a", start_at: iso(T0 - 3600e3), end_at: null, auto_stop_at: iso(T0 + 1) });
  await s.app.refreshStatus();
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.$("overdue-dialog").open, false);
  assert.deepEqual(s.posts("/stop").map((r) => plain(r.body)), [{ at: iso(T0) }]);
});

test("overdue WAKE UP, both tries fail and the last look's read stops it: the sheet asks when the baby woke, never \"Tap again\"", async () => {
  const { s, nap } = await overdueOnMain();
  const { press } = await tapAndAsk(s);
  s.faults.push({ match: "/sleep/stop", kind: "network" }, { match: "/sleep/stop", kind: "network" });
  s.$("overdue-now").click();
  await s.tick();
  await s.fireRetry();
  // The real server's GET /sleep (the last look) stops the overdue sleep at its limit (#29).
  Object.assign(nap, { end_at: iso(LIMIT), end_reason: "auto_limit" });
  await s.fireCheck();
  await press; await s.tick();
  assert.equal(s.$("big-text").textContent, "main.sleep", "the button now reads SLEEP");
  assert.equal(s.$("when-dialog").open, true);
  assert.equal(s.$("when-form").at.value, iso(T0).slice(0, 16));
  assert.ok(!s.toasts.some((x) => x.msg === "main.tapNotSaved"), "never \"Tap again\" over a SLEEP button");
});

test("both tries fail on a sleep still open: still \"Not saved. Tap again.\"", async () => {
  const { s } = await overdueOnMain();
  const { press } = await tapAndAsk(s);
  s.faults.push({ match: "/sleep/stop", kind: "network" }, { match: "/sleep/stop", kind: "network" });
  s.$("overdue-now").click();
  await s.tick();
  await s.fireRetry();
  await s.fireCheck();
  await press; await s.tick();
  assert.equal(s.lastToast(), "main.tapNotSaved");
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
});

// ---------------- the offline queue (#26) ----------------
// A tap that still failed after the retry (or made with the phone offline, or behind taps
// already waiting) is kept on the phone and sent later in order, with its own tap time.

/** localStorage as the app's `store` wraps it; `broken`: keeps nothing (private mode). */
function memoryStore({ broken = false } = {}) {
  const data = {};
  return { data, get: (k) => (k in data ? data[k] : null), set: (k, v) => { if (!broken) data[k] = String(v); }, del: (k) => { delete data[k]; } };
}
/** Baby A awake on the main screen, signed in as u1, with a working localStorage. */
async function queueOnMain(opts = {}) {
  const store = opts.store ?? memoryStore();
  const s = sandbox({ store, userId: "u1" });
  await s.app.refreshStatus();
  return Object.assign(s, { store, queued: () => s.app.tapQueue.forUser("u1") });
}
/** A tap whose two tries and last look all get no answer: it ends up queued. */
async function tapWhileUnreachable(s) {
  s.faults.push({ match: "/sleep/st", kind: "network" }, { match: "/sleep/st", kind: "network" },
    { match: "/sleep?limit=2", kind: "network" }, { match: "/sleep/status", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  await s.fireCheck();
  await press; await s.tick();
}

test("queue: SLEEP then WAKE UP with the server unreachable, then back: one sleep with both tap times", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  assert.equal(s.lastToast(), "sync.queued");
  assert.deepEqual(s.queued().map((i) => [i.babyId, i.isSleeping, i.at]), [["baby-a", false, iso(T0)]]);
  assert.equal(s.$("big-text").textContent, "main.wakeUp", "the button follows the waiting tap");
  assert.equal(s.$("big-btn").disabled, false);
  assert.equal(s.$("sync-status").hidden, false);
  assert.equal(s.$("sync-status").textContent, "sync.waiting 1");

  // WAKE UP 20 min later, still unreachable: queued at once behind the SLEEP; the sync that
  // starts right away tries the SLEEP first, fails, and so never sends the WAKE UP.
  s.clock.phone += 20 * 6e4; s.clock.server += 20 * 6e4;
  const wake = s.clock.phone;
  const starts = s.posts("/start").length;
  s.faults.push({ match: "/sleep/start", kind: "network" }, { match: "/sleep/status", kind: "network" });
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.posts("/start").length, starts + 1, "the waiting SLEEP was tried first");
  assert.equal(s.posts("/stop").length, 0, "no WAKE UP ahead of its SLEEP");
  assert.equal(s.lastToast(), "sync.queuedBehind");
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(s.$("sync-status").textContent, "sync.waiting 2");
  assert.ok(s.timers.some((h) => !h.cleared && !h.fired && h.fn === s.app.syncTaps), "another try is scheduled");

  // Back online: both sent in order, with their tap times.
  s.clock.phone += 5 * 6e4; s.clock.server += 5 * 6e4;
  await s.app.syncTaps(); await s.tick();
  const [sleep, ...more] = s.server.sleeps["baby-a"];
  assert.deepEqual(more, [], "exactly one sleep");
  assert.equal(Date.parse(sleep.start_at), T0);
  assert.equal(Date.parse(sleep.end_at), wake);
  assert.deepEqual(s.queued(), []);
  assert.equal(s.$("sync-status").hidden, true);
  assert.equal(s.lastToast(), "sync.done");
  assert.equal(s.$("big-text").textContent, "main.sleep", "the server's status, reloaded");
});

test("queue: the tap landed but every answer was lost; the sync's 409 is matched: no duplicate", async () => {
  const s = await queueOnMain();
  s.faults.push({ match: "/sleep/start", kind: "lost" }, { match: "/sleep/start", kind: "lost" },
    { match: "/sleep?limit=2", kind: "network" }, { match: "/sleep/status", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick(); await s.fireRetry(); await s.fireCheck(); await press; await s.tick();
  assert.equal(s.lastToast(), "sync.queued");
  assert.equal(s.queued().length, 1);
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.server.sleeps["baby-a"].length, 1, "no second sleep");
  assert.deepEqual(s.queued(), []);
  assert.equal(s.lastToast(), "sync.done");
  // A second sync (another tab, the timer) has nothing to send.
  const n = s.posts("/start").length;
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.posts("/start").length, n);
});

test("queue: a sync whose answer is lost is matched on the next sync (sent twice, saved once)", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.faults.push({ match: "/sleep/start", kind: "lost" });
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.queued().length, 1, "kept: the answer never came");
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(Date.parse(s.server.sleeps["baby-a"][0].start_at), T0);
  assert.deepEqual(s.queued(), []);
});

test("queue: the phone says it is offline: queued at once, no request, no retry", async () => {
  const s = await queueOnMain();
  s.ctx.navigator.onLine = false;
  s.faults.push({ match: "/sleep/status", kind: "network" });
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.posts("/start").length, 0);
  assert.equal(s.retryTimer(), undefined);
  assert.equal(s.lastToast(), "sync.queued");
  assert.equal(s.queued().length, 1);
});

test("queue: a baby switch keeps the waiting tap for its own baby and sends it there", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.app.selectBaby("baby-b");
  await s.app.refreshStatus(); await s.tick();
  assert.equal(s.$("big-text").textContent, "main.sleep", "baby B's own status");
  assert.equal(s.$("sync-status").hidden, true, "the line counts this baby's taps only");
  assert.equal(s.app.tapQueue.forUser("u1").length, 1, "still waiting, for baby A");
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.server.sleeps["baby-b"].length, 0);
  assert.equal(s.$("big-text").textContent, "main.sleep", "baby B still awake on screen");
});

for (const [fault, kind] of [
  [{ status: 403, message: "No access to this baby" }, "access"],
  [{ status: 404, message: "Baby not found" }, "access"],
  [{ status: 409, message: "Start time cannot be in the future" }, "future"],
  [{ status: 422, message: "Input should be a valid datetime" }, "refused"],
]) {
  test(`queue: a waiting tap refused with ${fault.status} is dropped with the "${kind}" message`, async () => {
    const s = await queueOnMain();
    await tapWhileUnreachable(s);
    s.faults.push({ match: "/sleep/start", kind: fault });
    const n = s.posts("/start").length;
    await s.app.syncTaps(); await s.tick();
    assert.equal(s.posts("/start").length, n + 1, "never resent (e.g. without its time)");
    assert.deepEqual(s.queued(), []);
    assert.equal(s.lastToast(), `sync.dropped.${kind}`);
    assert.equal(s.$("sync-status").hidden, true);
    assert.deepEqual(s.server.sleeps["baby-a"], []);
  });
}

test("queue: a waiting SLEEP refused because the other parent already started one is dropped", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 + 6e4), end_at: null });
  await s.app.syncTaps(); await s.tick();
  assert.deepEqual(s.queued(), []);
  assert.equal(s.lastToast(), "sync.dropped.refused");
  assert.equal(s.server.sleeps["baby-a"].length, 1, "their sleep untouched");
});

test("queue: still unreachable: kept, and tried again later, less often each time", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.faults.push({ match: "/sleep/start", kind: "network" });
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.queued().length, 1);
  const waits = () => s.timers.filter((h) => !h.cleared && !h.fired && h.fn === s.app.syncTaps).map((h) => h.ms);
  assert.deepEqual(waits(), [10000], "5 s after the tap, then 10 s");
  s.faults.push({ match: "/sleep/start", kind: "503" });
  await s.app.syncTaps(); await s.tick();
  assert.deepEqual(waits(), [20000]);
  await s.app.syncTaps(); await s.tick();
  assert.deepEqual(s.queued(), []);
  assert.deepEqual(waits(), [], "nothing left: no timer");
});

test("queue: another account's waiting taps are never sent or counted", async () => {
  const store = memoryStore();
  const s = await queueOnMain({ store });
  s.app.tapQueue.add({ userId: "someone-else", babyId: "baby-a", isSleeping: false, at: iso(T0 - 6e4) });
  s.app.refreshStatus(); await s.tick();
  assert.equal(s.$("sync-status").hidden, true);
  assert.equal(s.$("big-text").textContent, "main.sleep");
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.posts("/start").length, 0);
  assert.equal(s.app.tapQueue.all().length, 1);
});

test("queue: a phone that can't store anything keeps the #16 message (no false promise)", async () => {
  const s = await queueOnMain({ store: memoryStore({ broken: true }) });
  await tapWhileUnreachable(s);
  assert.equal(s.lastToast(), "main.tapUnconfirmed");
  assert.equal(s.$("sync-status").hidden, true);
  assert.equal(s.$("big-text").textContent, "main.sleep");
});

test("queue: the waiting taps survive a reload (the same storage, a new app)", async () => {
  const store = memoryStore();
  const s = await queueOnMain({ store });
  await tapWhileUnreachable(s);
  const again = sandbox({ store, userId: "u1" });
  again.faults.push({ match: "/sleep/status", kind: "network" });
  await again.app.refreshStatus(); await again.tick();
  assert.equal(again.$("big-text").textContent, "main.wakeUp", "the waiting SLEEP, without the server");
  assert.equal(again.$("sync-status").textContent, "sync.waiting 1");
  await again.app.syncTaps(); await again.tick();
  assert.equal(Date.parse(again.server.sleeps["baby-a"][0].start_at), T0);
  assert.deepEqual(again.app.tapQueue.all(), []);
});

test("queue: with the phone online, a tap behind waiting taps is sent at once, in order, not after the backoff", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s); // SLEEP waiting; the server is back now
  s.clock.phone += 20 * 6e4; s.clock.server += 20 * 6e4;
  const wake = s.clock.phone;
  const shown = s.toasts.length;
  await s.app.onBigButton(); await s.tick();
  const [sleep, ...more] = s.server.sleeps["baby-a"];
  assert.deepEqual(more, []);
  assert.equal(Date.parse(sleep.start_at), T0);
  assert.equal(Date.parse(sleep.end_at), wake);
  assert.deepEqual(s.queued(), []);
  assert.ok(!s.toasts.slice(shown).some((x) => x.msg === "sync.queued"), "never \"No connection\" when there is one");
  assert.equal(s.posts("/start").length + s.posts("/stop").length, 4, "2 failed tries, then SLEEP and WAKE UP once each");
  assert.equal(s.lastToast(), "sync.done");
});

test("queue: the status loads fine while a SLEEP still waits: the button still offers WAKE UP", async () => {
  const store = memoryStore();
  const s = await queueOnMain({ store });
  await tapWhileUnreachable(s);
  // Reopened: the status GET answers (the server has no sleep yet), the sync's POST fails.
  const again = sandbox({ store, userId: "u1" });
  again.faults.push({ match: "/sleep/start", kind: "503" });
  await again.app.refreshStatus(); await again.tick();
  assert.ok(again.requests.some((r) => r.url.endsWith("/sleep/status")), "the status was loaded");
  assert.equal(again.$("big-text").textContent, "main.wakeUp");
  assert.equal(again.$("big-btn").classList.contains("sleeping"), true);
  await again.app.syncTaps(); await again.tick();
  assert.equal(again.app.tapQueue.forUser("u1").length, 1, "kept after the 503");
  await again.app.refreshStatus(); await again.tick();
  assert.equal(again.$("big-text").textContent, "main.wakeUp", "still, after another reload");
});

test("queue: another person signs in during a sync: the first person's next tap is neither sent nor dropped (QA on #231)", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.clock.phone += 20 * 6e4; s.clock.server += 20 * 6e4;
  s.ctx.navigator.onLine = false; // the WAKE UP joins the queue without a sync
  s.faults.push({ match: "/sleep/status", kind: "network" });
  await s.app.onBigButton(); await s.tick();
  s.ctx.navigator.onLine = true;
  s.faults.push({ match: "/sleep/start", kind: "hold" });
  const syncing = s.app.syncTaps(); await s.tick();
  // u1 logs out, u2 signs in, then the SLEEP's answer arrives.
  s.ctx.state.me = { id: "u2", babies: BABIES };
  s.held.shift().release();
  await syncing; await s.tick();
  assert.equal(s.posts("/stop").length, 0, "u1's WAKE UP is not sent with u2's sign-in");
  assert.deepEqual(s.app.tapQueue.forUser("u1").map((i) => i.isSleeping), [true], "and still waits for u1");
  assert.ok(!s.toasts.some((x) => /sync\.dropped/.test(x.msg)));
});

test("queue: one sync at a time, and one timer at a time", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.faults.push({ match: "/sleep/start", kind: "hold" });
  const starts = s.posts("/start").length;
  const first = s.app.syncTaps(); await s.tick();
  await s.app.syncTaps(); await s.tick(); // e.g. the online event during the first
  assert.equal(s.held.length, 1, "the second call sent nothing");
  assert.equal(s.posts("/start").length, starts + 1, "one POST for the two calls (review on #231)");
  s.held.shift().release();
  await first; await s.tick();
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  // A tap kept twice before the timer fires leaves one timer.
  const t = await queueOnMain();
  t.ctx.navigator.onLine = false;
  for (let i = 0; i < 2; i++) {
    t.faults.push({ match: "/sleep/status", kind: "network" });
    await t.app.onBigButton(); await t.tick();
    t.clock.phone += 6e4; t.clock.server += 6e4;
  }
  assert.equal(t.timers.filter((h) => !h.cleared && !h.fired && h.fn === t.app.syncTaps).length, 1);
});

test("queue: signing out stops the sync timer and starts the backoff afresh", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  const timer = s.timers.find((h) => !h.cleared && !h.fired && h.fn === s.app.syncTaps);
  assert.ok(timer);
  s.app.stopSync();
  assert.equal(timer.cleared, true);
  assert.equal(s.app.sync.timer, null);
  assert.equal(s.app.sync.delayMs, 0);
});

test("queue: another person with their own waiting tap signs in during a sync: theirs is tried next (QA on #231)", async () => {
  const s = await queueOnMain();
  // u2's SLEEP for baby B waits from an earlier session on this phone.
  s.app.tapQueue.add({ userId: "u2", babyId: "baby-b", isSleeping: false, at: iso(T0 - 6e4) });
  await tapWhileUnreachable(s); // u1's SLEEP for baby A
  s.faults.push({ match: "/sleep/start", kind: "hold" });
  const syncing = s.app.syncTaps(); await s.tick();
  s.ctx.state.me = { id: "u2", babies: BABIES };
  await s.app.syncTaps(); await s.tick(); // u2's app opens: a sync is still running
  s.held.shift().release();
  await syncing; await s.tick();
  const timer = s.timers.find((h) => !h.cleared && !h.fired && h.fn === s.app.syncTaps);
  assert.ok(timer, "a try is planned for u2");
  timer.fired = true; await timer.fn(); await s.tick();
  assert.equal(s.server.sleeps["baby-b"].length, 1, "u2's SLEEP sent");
  assert.deepEqual(s.app.tapQueue.forUser("u2"), []);
});

test("queue: a waiting tap's request never answers a 401 for someone else (no refresh, no sign-out; review on #231)", async () => {
  const s = sandbox();
  fetchWorld(s);
  let refreshed = false, signedOut = false, n = 0;
  s.ctx.state.sb.auth.refreshSession = async () => { refreshed = true; return { data: { session: { access_token: "token-b" } }, error: null }; };
  s.ctx.state.sb.auth.signOut = async () => { signedOut = true; };
  s.ctx.fetch = async () => { n++; return { status: 401, ok: false }; };
  await assert.rejects(s.app.apiFetch("/api/x", { method: "POST", body: {}, onlyIf: () => false }), (e) => e.status === 0);
  assert.equal(n, 1, "not resent");
  assert.equal(refreshed, false, "the other person's session is not refreshed");
  assert.equal(signedOut, false, "nobody is signed out");
  // Still the same person: the usual refresh and resend.
  s.ctx.fetch = async () => (n++ === 1 ? { status: 401, ok: false } : { status: 200, ok: true });
  await s.app.apiFetch("/api/x", { method: "POST", body: {}, onlyIf: () => true });
  assert.equal(refreshed, true);
});

test("queue: a waiting tap is sent with a check that its person is still the one signed in", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  const checks = [];
  const api = s.ctx.api;
  s.ctx.api = (url, opts = {}) => { if (url.endsWith("/sleep/start")) checks.push(opts.onlyIf); return api(url, opts); };
  await s.app.syncTaps(); await s.tick();
  assert.equal(checks.length, 1);
  assert.equal(checks[0](), true);
  s.ctx.state.me = { id: "u2", babies: BABIES };
  assert.equal(checks[0](), false);
});

// ---------- a waiting WAKE UP names its sleep; refused taps listed on the phone (Yotam on #231) ----------

/** Baby A asleep in sleep ``id`` (started an hour before T0), on the main screen as u1. */
async function asleepOnQueue(id = "seen") {
  const s = await queueOnMain();
  s.server.sleeps["baby-a"].push({ id, baby_id: "baby-a", start_at: iso(T0 - 60 * 6e4), end_at: null });
  await s.app.refreshStatus();
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  return s;
}

test("queue (c): a waiting WAKE UP never ends the other parent's newer sleep; it is listed as not saved", async () => {
  const s = await asleepOnQueue();
  await tapWhileUnreachable(s); // WAKE UP at T0, kept
  assert.deepEqual(s.queued().map((i) => [i.isSleeping, i.sleepId]), [[true, "seen"]], "names the sleep on screen");
  // Meanwhile the other parent ended that sleep and started a new one.
  s.server.sleeps["baby-a"][0].end_at = iso(T0 - 30 * 6e4);
  s.server.sleeps["baby-a"].push({ id: "newer", baby_id: "baby-a", start_at: iso(T0 - 10 * 6e4), end_at: null });

  await s.app.syncTaps(); await s.tick();
  assert.deepEqual(plain(s.posts("/stop").at(-1).body), { at: iso(T0), sleep_id: "seen" });
  assert.equal(s.server.sleeps["baby-a"][1].end_at, null, "their new sleep is still running");
  assert.deepEqual(s.queued(), []);
  assert.equal(s.lastToast(), "sync.dropped.otherSleep");
  // The notice on the phone (question a): how many, and each tap's kind and time.
  assert.equal(s.$("dropped-taps").hidden, false);
  assert.equal(s.$("dropped-title").textContent, "sync.notSaved 1");
  assert.deepEqual(s.$("dropped-list").children.map((li) => li.textContent),
    [`sync.notSavedItem ${JSON.stringify({ kind: "main.wakeUp", when: `day(${iso(T0)}) ${iso(T0)}`, why: "sync.why.otherSleep" })}`]);
});

test("queue (c): SLEEP and WAKE UP both waiting: the WAKE UP names the sleep its SLEEP just made", async () => {
  const s = await queueOnMain();
  s.ctx.navigator.onLine = false; // both taps go straight to the queue
  await s.app.onBigButton(); await s.tick();
  s.clock.phone += 20 * 6e4; s.clock.server += 20 * 6e4;
  await s.app.onBigButton(); await s.tick();
  assert.deepEqual(s.queued().map((i) => [i.isSleeping, i.sleepId]), [[false, null], [true, null]],
    "the sleep on screen was itself waiting: no id yet");
  s.ctx.navigator.onLine = true;
  await s.app.syncTaps(); await s.tick();
  const [sleep] = s.server.sleeps["baby-a"];
  assert.equal(plain(s.posts("/stop").at(-1).body).sleep_id, sleep.id);
  assert.equal(Date.parse(sleep.end_at), s.clock.phone);
  assert.equal(s.lastToast(), "sync.done");
  assert.equal(s.$("dropped-taps").hidden, true);
});

test("queue (c): a WAKE UP that landed, then a newer sleep by the other parent: counted as sent, not listed", async () => {
  const s = await asleepOnQueue();
  s.ctx.navigator.onLine = false;
  await s.app.onBigButton(); await s.tick();
  // It reached the server after all (only the answer was lost), and the other parent started again.
  s.server.sleeps["baby-a"][0].end_at = iso(T0).replace("Z", "000+00:00");
  s.server.sleeps["baby-a"].push({ id: "newer", baby_id: "baby-a", start_at: iso(T0 + 6e4), end_at: null });
  s.clock.phone += 5 * 6e4; s.clock.server += 5 * 6e4;
  s.ctx.navigator.onLine = true;
  await s.app.syncTaps(); await s.tick();
  assert.deepEqual(s.queued(), []);
  assert.equal(s.lastToast(), "sync.done");
  assert.equal(s.$("dropped-taps").hidden, true);
  assert.equal(s.server.sleeps["baby-a"][1].end_at, null);
});

test("queue (a): the not-saved notice is per baby, and Dismiss clears it without asking the server", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.faults.push({ match: "/sleep/start", kind: { status: 403, message: "No access to this baby" } });
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.$("dropped-taps").hidden, false);
  assert.equal(s.$("dropped-list").children.length, 1);
  assert.match(s.$("dropped-list").children[0].textContent, /main\.sleep.*sync\.why\.access/);

  s.app.selectBaby("baby-b");
  await s.app.refreshStatus(); await s.tick();
  assert.equal(s.$("dropped-taps").hidden, true, "baby B has nothing dropped");
  s.app.selectBaby("baby-a");
  await s.app.refreshStatus(); await s.tick();
  assert.equal(s.$("dropped-taps").hidden, false, "still there for baby A until dismissed");

  const before = s.requests.length;
  s.$("dropped-dismiss").click(); await s.tick();
  assert.equal(s.$("dropped-taps").hidden, true);
  assert.deepEqual(s.app.droppedTaps.all(), []);
  assert.equal(s.requests.length, before, "nothing sent: the list lives on the phone only");
});

test("queue (a): another person signed in on the phone doesn't see the first one's not-saved taps", async () => {
  const s = await queueOnMain();
  await tapWhileUnreachable(s);
  s.faults.push({ match: "/sleep/start", kind: { status: 404, message: "Baby not found" } });
  await s.app.syncTaps(); await s.tick();
  assert.equal(s.$("dropped-taps").hidden, false);
  s.ctx.state.me = { id: "u2", babies: BABIES };
  await s.app.refreshStatus(); await s.tick();
  assert.equal(s.$("dropped-taps").hidden, true);
});

// ---------------- Log out with taps waiting (#261) ----------------

/** u1 on the main screen with a SLEEP waiting for baby A and a WAKE UP for baby B, one
 *  not-saved tap; u2 (the other parent, signed out) with a waiting tap and a not-saved tap of
 *  their own on the same phone. ``s.signOuts`` counts what Log out asked Supabase for; like the
 *  real SIGNED_OUT handler, a sign-out forgets who was signed in. */
async function logOutWorld() {
  const s = await queueOnMain();
  const q = s.app.tapQueue;
  q.add({ userId: "u2", babyId: "baby-a", isSleeping: false, at: iso(T0 - 9 * 6e4) });
  q.add({ userId: "u1", babyId: "baby-a", isSleeping: false, at: iso(T0 - 5 * 6e4) });
  q.add({ userId: "u1", babyId: "baby-b", isSleeping: true, at: iso(T0 - 4 * 6e4) });
  s.app.droppedTaps.add({ userId: "u1", babyId: "baby-a", isSleeping: true, at: iso(T0 - 60 * 6e4) }, "refused");
  s.app.droppedTaps.add({ userId: "u2", babyId: "baby-a", isSleeping: true, at: iso(T0 - 70 * 6e4) }, "access");
  s.signOuts = 0;
  s.ctx.state.sb = { auth: { signOut: async () => { s.signOuts += 1; s.ctx.state.me = null; return { error: null }; } } };
  // u1's other items (#363): the invite they opened, the last baby, and per baby of theirs the
  // last sleep tags and the hidden invite card; the same for baby-z, which isn't u1's; and the
  // phone's settings, which are nobody's.
  Object.assign(s.store.data, { pendingInvite: "tok-u1", babyId: "baby-b",
    "sleepTags:baby-a": '{"where":"crib","how":null}', "inviteCardDismissed:baby-b": "1",
    "sleepTags:baby-z": '{"where":"stroller","how":null}', "inviteCardDismissed:baby-z": "1",
    lang: "en", nightMode: "never", trendsDays: "7", dashCenter: "mean", installHintDismissed: "installed" });
  s.u1Keys = ["pendingInvite", "babyId", "sleepTags:baby-a", "inviteCardDismissed:baby-b"];
  s.othersKeys = ["sleepTags:baby-z", "inviteCardDismissed:baby-z", "lang", "nightMode", "trendsDays", "dashCenter", "installHintDismissed"];
  s.others = () => Object.fromEntries(s.othersKeys.map((k) => [k, s.store.data[k]]));
  s.othersBefore = s.others();
  s.$("account-dialog").open = true;
  const u2 = (key) => JSON.stringify(JSON.parse(s.store.data[key]).filter((x) => x.userId === "u2"));
  s.u2Before = { queue: u2("tapQueue"), dropped: u2("droppedTaps") };
  s.u2 = () => ({ queue: s.store.data.tapQueue, dropped: s.store.data.droppedTaps });
  return s;
}

test("Log out with taps waiting asks first, counting this person's taps for all their babies", async () => {
  const s = await logOutWorld();
  s.$("logout-btn").click(); await s.tick();
  assert.equal(s.$("account-dialog").open, false, "Account closes");
  assert.equal(s.$("logout-dialog").open, true, "the question");
  assert.equal(s.$("logout-waiting").textContent, "logout.waiting 2", "u1's 2 taps, babies A and B; not u2's");
  assert.equal(s.signOuts, 0, "not signed out yet");
  assert.equal(s.app.tapQueue.forUser("u1").length, 2, "nothing cleared yet");
});

for (const button of ["logout-cancel", "logout-close"]) {
  test(`Log out with taps waiting, then ${button === "logout-cancel" ? "Cancel" : "the ✕"}: still signed in, nothing cleared`, async () => {
    const s = await logOutWorld();
    const before = { ...s.store.data };
    s.$("logout-btn").click(); await s.tick();
    s.$(button).click(); await s.tick();
    assert.equal(s.$("logout-dialog").open, false);
    assert.equal(s.signOuts, 0);
    assert.equal(s.ctx.state.me?.id, "u1");
    assert.deepEqual(s.store.data, before, "the phone's storage as it was");
  });
}

test("Log out anyway: only this person's waiting taps and not-saved list go, then signed out", async () => {
  const s = await logOutWorld();
  s.$("logout-btn").click(); await s.tick();
  s.$("logout-anyway").click(); await s.tick();
  assert.equal(s.$("logout-dialog").open, false);
  assert.equal(s.signOuts, 1);
  assert.deepEqual(s.app.tapQueue.all().filter((i) => i.userId === "u1"), [], "u1's waiting taps, every baby");
  assert.deepEqual(s.app.droppedTaps.all().filter((x) => x.userId === "u1"), [], "u1's not-saved list");
  assert.deepEqual(s.u2(), s.u2Before, "the other parent's items, byte for byte");
  assert.deepEqual(s.u1Keys.filter((k) => k in s.store.data), [], "the invite opened, the last baby, u1's babies' items (#363)");
  assert.deepEqual(s.others(), s.othersBefore, "another baby's items and the phone's settings stay");
  assert.equal(s.ctx.state.loggingOut, false);
});

test("Log out with nothing waiting: no question, signed out, and the not-saved list goes too", async () => {
  const s = await logOutWorld();
  s.app.tapQueue.forgetUser("u1"); // the taps synced; the not-saved notice is still there
  s.$("logout-btn").click(); await s.tick();
  assert.equal(s.$("logout-dialog").open, false, "no question");
  assert.equal(s.signOuts, 1);
  assert.deepEqual(s.app.droppedTaps.all().filter((x) => x.userId === "u1"), []);
  assert.deepEqual(s.u2(), s.u2Before);
  assert.deepEqual(s.u1Keys.filter((k) => k in s.store.data), [], "#363's items go without the question too");
  assert.deepEqual(s.others(), s.othersBefore);
});

test("Log out anyway after a forced sign-out meanwhile: nothing cleared (a forced sign-out keeps the taps)", async () => {
  const s = await logOutWorld();
  s.$("logout-btn").click(); await s.tick();
  s.ctx.state.me = null; // SIGNED_OUT: Supabase refused the session while the question was open
  const before = { ...s.store.data };
  s.$("logout-anyway").click(); await s.tick();
  assert.equal(s.$("logout-dialog").open, false);
  assert.equal(s.signOuts, 0);
  assert.deepEqual(s.store.data, before);
});

test("Log out anyway while a sync is running: the sync adds nothing back", async () => {
  const s = await logOutWorld();
  // The sync sends u1's baby-A SLEEP (refused for real: it would join the not-saved list) and
  // waits for the answer to the baby-B WAKE UP while the parent logs out.
  s.faults.push({ match: "/sleep/start", kind: { status: 404, message: "Baby not found" } },
    { match: "/sleep/stop", kind: "hold" });
  const syncing = s.app.syncTaps(); await s.tick();
  assert.equal(s.held.length, 1, "the WAKE UP is out");
  s.$("logout-btn").click(); await s.tick();
  assert.equal(s.$("logout-waiting").textContent, "logout.waiting 1");
  s.$("logout-anyway").click(); await s.tick();
  s.held.shift().release();
  await syncing; await s.tick();
  assert.deepEqual(s.app.tapQueue.all().filter((i) => i.userId === "u1"), []);
  assert.deepEqual(s.app.droppedTaps.all().filter((x) => x.userId === "u1"), [], "the refused SLEEP isn't listed after Log out");
  assert.deepEqual(s.u2(), s.u2Before);
});

// ---------------- Log out and switch account (#522) ----------------
// The invitation refusal screen's button: a deliberate Log out that keeps the opened invitation.

test("Log out and switch account with taps waiting: the question, then everything but the invitation goes", async () => {
  const s = await logOutWorld();
  s.$("invite-switch").click(); await s.tick();
  assert.equal(s.$("logout-dialog").open, true, "the same question as Account → Log out");
  assert.equal(s.$("logout-waiting").textContent, "logout.waiting 2");
  s.$("logout-anyway").click(); await s.tick();
  assert.equal(s.signOuts, 1);
  assert.deepEqual(s.app.tapQueue.all().filter((i) => i.userId === "u1"), [], "u1's waiting taps");
  assert.deepEqual(s.app.droppedTaps.all().filter((x) => x.userId === "u1"), [], "u1's not-saved list");
  assert.equal(s.store.data.pendingInvite, "tok-u1", "the opened invitation stays");
  assert.deepEqual(s.u1Keys.filter((k) => k !== "pendingInvite" && k in s.store.data), [], "the rest of #363's items go");
  assert.deepEqual(s.u2(), s.u2Before);
  assert.deepEqual(s.others(), s.othersBefore);
});

test("Log out and switch account with nothing waiting: no question, signed out, the invitation kept", async () => {
  const s = await logOutWorld();
  s.app.tapQueue.forgetUser("u1");
  s.$("invite-switch").click(); await s.tick();
  assert.equal(s.$("logout-dialog").open, false, "no question");
  assert.equal(s.signOuts, 1);
  assert.equal(s.store.data.pendingInvite, "tok-u1");
  assert.equal(s.store.data.babyId, undefined);
});

test("Log out and switch account, Cancel, then Account → Log out anyway: the invitation goes (#363)", async () => {
  const s = await logOutWorld();
  const before = { ...s.store.data };
  s.$("invite-switch").click(); await s.tick();
  s.$("logout-cancel").click(); await s.tick();
  assert.equal(s.signOuts, 0, "still signed in");
  assert.deepEqual(s.store.data, before, "nothing deleted");
  s.$("logout-btn").click(); await s.tick();
  s.$("logout-anyway").click(); await s.tick();
  assert.equal(s.signOuts, 1);
  assert.equal(s.store.data.pendingInvite, undefined, "Account's Log out still deletes it");
});

test("a tap that fails while Log out is running isn't kept under the person logging out", async () => {
  // Today the Account sheet is only reached through another screen, which cancels the tap
  // first (show() → cancelTap); this pins keepTap's own guard (review on #361), for the day
  // Log out is reachable over Today.
  const s = await queueOnMain();
  let signedOut;
  s.ctx.state.sb = { auth: { signOut: () => new Promise((r) => { signedOut = () => { s.ctx.state.me = null; r({ error: null }); }; }) } };
  s.faults.push({ match: "/sleep/st", kind: "network" }, { match: "/sleep/st", kind: "network" },
    { match: "/sleep?limit=2", kind: "network" }, { match: "/sleep/status", kind: "network" });
  const press = s.app.onBigButton();
  await s.tick();
  await s.fireRetry();
  s.$("logout-btn").click(); await s.tick(); // nothing waiting yet: no question, signOut() pending
  assert.equal(s.$("logout-dialog").open, false);
  await s.fireCheck(); // the tap's last look fails too, while Log out is running
  await press; await s.tick();
  assert.deepEqual(s.queued(), [], "not kept");
  signedOut(); await s.tick();
  assert.ok(!("tapQueue" in s.store.data), "nothing of u1's on the phone");
  assert.equal(s.ctx.state.loggingOut, false);
});

// ---------------- a question that arrives after a tap on this phone (#194) ----------------
// The app asks GET /sleep/prompt when the main screen opens (#30). On a slow connection the
// answer can arrive after the parent has already tapped SLEEP: the server worked the question
// out before the tap, so it no longer applies, and answering it would end in a misleading
// "Already answered on another phone". Such an answer is dropped, and not marked as shown, so
// the next check (next open, or back to the front) asks it again if it still applies.

const FORGOT = { kind: "forgot_sleep", gap_key: "s0", awake_since: iso(T0 - 370 * 6e4),
  suggested_start: iso(T0 - 205 * 6e4), suggested_end: iso(T0 - 6e4) };
const NIGHT = { kind: "missing_night", gap_key: "2026-12-06", night_date: "2026-12-06",
  suggested_start: iso(T0 - 9 * 3600e3), suggested_end: iso(T0 - 3600e3) };
const REVIEW = { kind: "review_auto_stop", gap_key: "s0", night: false, can_still_asleep: false,
  sleep: { id: "s0", start_at: iso(T0 - 5 * 3600e3), end_at: iso(T0 - 2 * 3600e3), duration_minutes: 180, end_reason: "auto_limit" } };

/** Start checkPrompt() with the server's answer (`prompt`) held on its way. Returns a function
 *  that lets the answer arrive and waits for checkPrompt() to finish. */
async function heldQuestion(s, prompt) {
  s.server.questions.prompt = prompt;
  s.faults.push({ match: "/sleep/prompt", kind: "hold" });
  const asking = s.app.checkPrompt();
  await s.tick();
  const i = s.held.findIndex((h) => h.url.endsWith("/sleep/prompt"));
  assert.ok(i >= 0, "the question's request is on its way");
  const [request] = s.held.splice(i, 1);
  return async () => { request.release(); await asking; await s.tick(); };
}
const asked = (s, p) => s.ctx.state.promptsShown.has(`baby-a:${p.kind}:${p.gap_key}`);

test("#194: nothing changed while the question was on its way: it opens, as before", async () => {
  const s = await awakeOnMain();
  const arrive = await heldQuestion(s, FORGOT);
  await arrive();
  assert.equal(s.$("prompt-dialog").open, true);
  assert.ok(asked(s, FORGOT));
});

for (const [label, prompt] of [["forgot_sleep", FORGOT], ["missing_night", NIGHT]]) {
  test(`#194: a SLEEP tap saved while the ${label} question was on its way: the question doesn't open`, async () => {
    const s = await awakeOnMain();
    const arrive = await heldQuestion(s, prompt);
    await s.app.onBigButton(); await s.tick();
    assert.equal(s.lastToast(), "main.sleepStarted");
    await arrive();
    assert.equal(s.$("prompt-dialog").open, false, "no question over 'Asleep since…'");
    assert.equal(s.$("big-text").textContent, "main.wakeUp");
    assert.equal(asked(s, prompt), false, "not marked as shown");
    assert.deepEqual(s.posts("/forgot-sleep").concat(s.posts("/missing-night")), [], "nothing answered");
    // Not marked as shown: if the server still has it at the next check, it is asked then.
    await s.app.checkPrompt(); await s.tick();
    assert.equal(s.$("prompt-dialog").open, true);
  });
}

test("#194: a SLEEP tap kept on the phone (offline) while the question was on its way: it doesn't open", async () => {
  const s = await queueOnMain();
  const arrive = await heldQuestion(s, FORGOT);
  s.ctx.navigator.onLine = false;
  s.faults.push({ match: "/sleep/status", kind: "network" });
  await s.app.onBigButton(); await s.tick();
  assert.equal(s.queued().length, 1, "kept on the phone, no server answer");
  assert.equal(s.posts("/start").length, 0);
  await arrive();
  assert.equal(s.$("prompt-dialog").open, false);
  assert.equal(asked(s, FORGOT), false);
});

test("#194: 'Was this right?' arriving after a tap doesn't open the Earlier sheet over the new state", async () => {
  const s = await awakeOnMain();
  const arrive = await heldQuestion(s, REVIEW);
  await s.app.onBigButton(); await s.tick();
  await arrive();
  assert.equal(s.$("when-dialog").open, false);
  assert.equal(s.ctx.app.when.mode === "review", false, "the sheet wasn't set up for the question");
  assert.equal(asked(s, REVIEW), false);
});

test("#194: an Undo while the question was on its way: it doesn't open", async () => {
  const s = await awakeOnMain();
  await s.app.onBigButton(); await s.tick();
  s.clock.phone += 1500; s.clock.server += 1500;
  await s.app.onBigButton(); await s.tick();
  const arrive = await heldQuestion(s, FORGOT);
  s.undoButton().click(); await s.tick();
  assert.deepEqual(s.server.sleeps["baby-a"], [], "the double tap was undone");
  await arrive();
  assert.equal(s.$("prompt-dialog").open, false);
  assert.equal(asked(s, FORGOT), false);
});

// ---------- #253: refusals in the app's words (the "Earlier…" sheet, the big button's toast) ----------

/** The "Earlier…" sheet open in ``mode`` ("start" / "stop"), as the link opens it. */
function earlierSheet(s, mode) {
  Object.assign(s.app.when, { mode, sleep: null, busy: false });
  s.$("when-dialog").showModal();
}

test("#253 \"Woke up earlier…\" from a phone whose clock runs fast: the sheet says it in the app's words", async () => {
  const s = await asleepOnMain();
  s.clock.phone = T0 + 20 * 6e4; // the issue's steps: the phone runs 20 minutes fast
  earlierSheet(s, "stop");
  await s.ctx.saveWhen(iso(s.clock.phone - 5 * 6e4)); await s.tick(); // "5 min ago"
  assert.equal(s.$("when-error").textContent, "bulk.err.endFuture");
  assert.equal(s.$("when-dialog").open, true, "the sheet stays open");
  assert.equal(s.server.sleeps["baby-a"][0].end_at, null, "the sleep keeps running");
});

test("#253 \"Woke up earlier…\" before the start (the start moved on the other phone): the app's words", async () => {
  const s = await asleepOnMain();
  s.server.sleeps["baby-a"][0].start_at = iso(T0 - 5 * 6e4); // the other parent fixed the start
  earlierSheet(s, "stop");
  await s.ctx.saveWhen(iso(T0 - 10 * 6e4)); await s.tick();
  assert.equal(s.$("when-error").textContent, "bulk.err.endBeforeStart");
  assert.equal(s.server.sleeps["baby-a"][0].end_at, null);
});

test("#253 \"Fell asleep earlier…\" over a sleep the other parent logged: the app's words", async () => {
  const s = await awakeOnMain();
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 - 30 * 6e4), end_at: iso(T0 - 10 * 6e4) });
  earlierSheet(s, "start");
  await s.ctx.saveWhen(iso(T0 - 20 * 6e4)); await s.tick();
  assert.equal(s.$("when-error").textContent, "bulk.err.overlapsLog");
  assert.equal(s.server.sleeps["baby-a"].length, 1, "nothing saved");
});

test("#253 the sheet after the other parent's SLEEP / WAKE UP: \"already asleep\" / \"not asleep\" in the app's words", async () => {
  const s = await awakeOnMain();
  s.server.sleeps["baby-a"].push({ id: "other", baby_id: "baby-a", start_at: iso(T0 - 6e4), end_at: null });
  earlierSheet(s, "start");
  await s.ctx.saveWhen(iso(T0 - 20 * 6e4)); await s.tick();
  assert.equal(s.$("when-error").textContent, "main.tapAlreadyAsleep");

  const u = await asleepOnMain();
  u.server.sleeps["baby-a"][0].end_at = iso(T0 - 6e4);
  earlierSheet(u, "stop");
  await u.ctx.saveWhen(iso(T0 - 2 * 6e4)); await u.tick();
  assert.equal(u.$("when-error").textContent, "main.tapNotAsleep");
});

test("#253 the sheet: a refusal without a code, a lost connection and a 5xx show what they showed before", async () => {
  for (const [kind, shown] of [["409x", "Some other conflict"], ["network", "common.err.network"], ["503", "common.err.server"]]) {
    const s = await asleepOnMain();
    earlierSheet(s, "stop");
    s.faults.push({ match: "/sleep/stop", kind });
    await s.ctx.saveWhen(iso(T0 - 6e4)); await s.tick();
    assert.equal(s.$("when-error").textContent, shown, kind);
  }
});

test("#253 the big button: \"not sleeping\" on a WAKE UP is \"ended\" (no toast yet); a code without words keeps the server's text", async () => {
  const s = await asleepOnMain();
  const { ApiError } = s.app;
  const notSleeping = vm.runInContext("NOT_SLEEPING", s.ctx);
  const before = s.toasts.length;
  assert.equal(s.ctx.refusedTap({ isSleeping: true }, new ApiError(notSleeping, 409)), "ended");
  assert.equal(s.toasts.length, before, "\"ended meanwhile\" keeps its own message, shown later");
  // A code the app has no words for: the server's text, as before.
  const other = Object.assign(new ApiError("A different sleep is running now", 409), { code: "different_sleep_open" });
  assert.equal(s.ctx.refusedTap({ isSleeping: true }, other), "refused");
  assert.equal(s.lastToast(), "A different sleep is running now");
});

test("#253 WAKE UP after the other parent woke the baby, and the status reload fails: \"not asleep\" in the app's words", async () => {
  const s = await asleepOnMain();
  s.server.sleeps["baby-a"][0].end_at = iso(T0 - 6e4); // the other parent woke the baby
  s.faults.push({ match: "/sleep/status", kind: "network" }); // the reload after the refusal fails
  await s.app.onBigButton();
  await s.tick();
  const msgs = s.toasts.map((x) => x.msg);
  assert.ok(msgs.includes("main.tapNotAsleep"), `in the app's words: ${JSON.stringify(msgs)}`);
  assert.ok(!msgs.includes(vm.runInContext("NOT_SLEEPING", s.ctx)), "never the server's English");
});
