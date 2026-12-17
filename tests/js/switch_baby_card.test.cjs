// Switching baby on the main screen (#95, #96), run in node with a fake page and a fake server.
//
// The real functions from app.js (selectBaby, refreshStatus, showStatusFailed, renderStatus,
// onBigButton, renderDashboard, startRequest, loadOlder, and Today's bars: loadTodayBars,
// drawTodayBars with static/todaybars.js) run in a small sandbox. The fake server holds every
// request until the test answers it, so a test can make the new baby's status slow or failing
// and answer the previous baby's requests late. It checks:
//   - right after a switch, the last-night card (on Trends since #311), Today's bars and the
//     "…earlier" link are hidden and empty: the previous baby's numbers are never shown under
//     the new baby's name (#95); the card keeps its height until the new baby's card is drawn
//     (#108);
//   - a late answer for the previous baby never puts its card or its bars back;
//   - if the new baby's status fails, no bars are drawn (#311: offline or failing, they're
//     hidden), the big button offers "Try again" (not disabled on "Loading…"), a tap only
//     reloads the status (it never logs a sleep), and one automatic retry runs after 5 s
//     (#96 item 1);
//   - a failed refresh with a status already on screen keeps that status usable, also after a
//     press that failed on a network error; a press that ends after a switch never clears
//     the new baby's status; no automatic retry once the main screen is left;
//   - "Show older" waiting for a running reload never spins on a finished promise (#96 item 2).
// Run by tests/test_switch_baby_card.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");
// Today's bars (#311): the module's functions, without `export`, in the same sandbox.
const BARS_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "todaybars.js"), "utf8")
  .replace(/^export /gm, "");

/** Source of a top-level `function name` / `async function name` in app.js: from its first
 * line to the first `}` at the start of a line (app.js's layout, as in chat_request_id.test.cjs). */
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
  BARS_JS,
  // The unread-comments badge (#20) has its own test; here only whether a switch hides it.
  "function hideUnread() { state.unreadHidden = (state.unreadHidden || 0) + 1; }",
  "let logLoading = null;",
  constLine("latestRequest"),
  constLine("STATUS_RETRY_MS"),
  constLine("DASH_DAYS"),
  constLine("LOG_PAGE_DAYS"),
  constLine("daysBefore"),
  ...["startRequest", "selectBaby", "holdCardSpace", "releaseCardSpace", "refreshStatus", "hideEarlierLink", "stopStatusRetry", "showStatusFailed",
    "renderStatus", "stopTimer", "logStartOrStop", "toastLogged", "isMistap", "onBigButton", "saveTap", "sendTap",
    "tapThatLanded", "lastLook", "tapSaved", "noteTimeout", "tapPause", "postStartOrStop", "noAnswer", "cancelTap", "hideTapRetrying", "isTemporary", "renderDashboard", "drawBigLinks", "loadTodayBars", "drawTodayBars", "drawBarTrack", "yesterdayText", "loadOlder",
    "askOverdue", "answerOverdue", "refusedTap", "autoStoppedSleep", "fixAutoStop", "mayHaveLanded"].map(topLevel), // cancelTap also closes the #29 questions
  ...["TAP_RETRY_MS", "TAP_TIMEOUT_MS", "TAP_MAX_AGE_MS", "TAP_CHECK_WAIT_MS", "TAP_CHECK_TIMEOUT_MS", "TAP_RECHECK_MS", "FUTURE_REFUSALS", "ALREADY_SLEEPING", "WAKE_BEFORE_START", "when"].map(constLine),
  /^class ApiError [^]*?^\}/m.exec(APP_JS)[0],
  constLine("MISTAP_MINUTES"),
  "globalThis.app = { selectBaby, refreshStatus, onBigButton, renderDashboard, loadOlder,",
  "  setLogLoading: (p) => { logLoading = p; } };",
].join("\n");

/** A page element with just what these functions touch. */
function element(id) {
  const classes = new Set();
  return {
    id, hidden: false, disabled: false, textContent: "", innerHTML: "", attrs: {}, style: {},
    offsetHeight: 288, // the drawn card's height on a 360 px phone, in px (#108)
    classList: {
      add: (c) => classes.add(c), remove: (c) => classes.delete(c),
      toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)), contains: (c) => classes.has(c),
    },
    setAttribute(k, v) { this.attrs[k] = String(v); },
  };
}

const BABIES = [
  { id: "baby-a", name: "Synthetic A", has_access: true, timezone: "UTC" },
  { id: "baby-b", name: "Synthetic B", has_access: true, timezone: "UTC" },
];

/** The sandbox. Every api() call waits in `calls` until the test answers it. */
function sandbox() {
  const els = {};
  const $ = (id) => (els[id] ||= element(id));
  const calls = [];
  const toasts = [];
  const timers = [];
  const ctx = {
    $, t: (k) => k, toast: (m) => toasts.push(m),
    state: { me: { babies: BABIES }, baby: BABIES[0], status: null, timer: null, statusRetry: null, log: null },
    store: { set() {} },
    // The offline queue (#26) has its own tests (tap_queue / tap_time_retry): nothing waits here.
    withQueued: (s) => s, renderSyncStatus() {}, queuedTaps: () => [], keepTap: () => false,
    fillBabyList() {},
    isParent: () => true, // a parent's Today (#309)
    applyTheme() {}, // night mode: not part of these tests
    offerSleepTags() {}, // the where/how chips card (#21) has its own test (sleep_tags.test.cjs)
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    // The card's content is not under test here: it says whose numbers it holds. Like the
    // real one, it ends the hold on the card's space first (#108; pinned in the .py test).
    fillDashboard: (el, data) => { ctx.releaseCardSpace(el); el.hidden = false; el.innerHTML = `card of ${data.baby}`; },
    // Today's bars (#311) run for real here, on the baby's clock (UTC); their numbers have their
    // own tests (today_bars.test.cjs).
    tz: () => "UTC", tn: (k) => k,
    fmtTime: (iso) => iso, bigIcon: (name) => `icon:${name}`, fmtDur: (m) => `${m}m`,
    navigator: {},
    setTimeout: (fn, ms) => { const h = { fn, ms, cleared: false }; timers.push(h); return h; },
    clearTimeout: (h) => { if (h) h.cleared = true; },
    setInterval: () => 1, clearInterval: () => {},
    Date, Promise, Map, Error,
    api: (url, opts = {}) => new Promise((resolve, reject) => calls.push({ url, method: opts.method || "GET", resolve, reject })),
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  const tick = () => new Promise((r) => setImmediate(r));
  /** The oldest open request whose URL contains `part`, removed from the queue. */
  const take = (part) => {
    const i = calls.findIndex((c) => c.url.includes(part));
    assert.ok(i >= 0, `no open request for ${part}; open: ${calls.map((c) => c.url).join(", ")}`);
    return calls.splice(i, 1)[0];
  };
  /** Answer every open stats request (card + week) for the baby in its URL. */
  const answerStats = async () => {
    const stats = calls.filter((x) => x.url.includes("/stats"));
    for (const c of stats) calls.splice(calls.indexOf(c), 1);
    for (const c of stats) {
      const baby = c.url.split("/")[3];
      c.resolve(c.url.includes("compare") ? { week: null } : { baby });
    }
    await tick(); await tick();
  };
  /** Answer every open request of Today's bars (#311): the day's sleeps and the week's stats. */
  const answerBars = async () => {
    const open = calls.filter((x) => x.url.includes("/sleep?since=") || x.url.includes("/stats?days="));
    for (const c of open) calls.splice(calls.indexOf(c), 1);
    for (const c of open) c.resolve(c.url.includes("/sleep?") ? [] : { daily: [] });
    await tick(); await tick();
  };
  const liveTimers = () => timers.filter((h) => !h.cleared && !h.fired);
  const fire = async (h) => { h.fired = true; h.fn(); await tick(); };
  return { ctx, app: ctx.app, $, calls, toasts, take, tick, answerStats, answerBars, liveTimers, fire };
}

const awake = { is_sleeping: false, current: null, last_woke_at: "2026-12-06T10:30:00Z" };
const asleep = { is_sleeping: true, current: { start_at: "2026-12-06T19:30:00Z" }, last_woke_at: null };

/** Baby A on the main screen with its status and bars loaded, and its card drawn (as Trends
 *  does, #311). */
async function onBabyA() {
  const s = sandbox();
  const done = s.app.refreshStatus();
  s.take("baby-a/sleep/status").resolve(asleep);
  await done; await s.tick();
  await s.answerBars();
  assert.equal(barsShown(s), "baby-a");
  s.app.renderDashboard(s.$("dash-main"));
  await s.answerStats();
  assert.equal(s.$("dash-main").innerHTML, "card of baby-a");
  assert.equal(s.$("earlier-btn").textContent, "main.earlierWake");
  return s;
}

/** Switch to baby B the way the baby menu does (selectBaby, then the main screen's refresh). */
function switchToB(s) {
  s.app.selectBaby("baby-b");
  return s.app.refreshStatus();
}

const cardShown = (s) => {
  const card = s.$("dash-main");
  return card.hidden || card.classList.contains("pending") ? null : card.innerHTML;
};
/** Whose bars Today shows (the baby the last load was for), or null when they are hidden. */
const barsShown = (s) => (s.$("today-bars").hidden ? null : s.ctx.state.todayBars?.babyId ?? null);
const linkShown = (s) => (s.$("earlier-btn").classList.contains("pending") ? null : s.$("earlier-btn").textContent);

test("right after a switch, the previous baby's card and link are gone (#95)", async () => {
  const s = await onBabyA();
  switchToB(s);
  assert.equal(cardShown(s), null);
  assert.equal(s.$("dash-main").innerHTML, "");
  assert.equal(barsShown(s), null);
  assert.equal(linkShown(s), null);
  assert.equal(s.$("earlier-btn").textContent, "");
  assert.equal(s.$("big-btn").disabled, true);
  assert.equal(s.$("big-text").textContent, "common.loading");
});

test("the card keeps its height while baby B's loads, then takes its own (#108)", async () => {
  const s = await onBabyA();
  const done = switchToB(s);
  const card = s.$("dash-main");
  // Invisible and empty, but as tall as baby A's card was: the big button stays put.
  assert.equal(card.hidden, false);
  assert.ok(card.classList.contains("pending"));
  assert.equal(card.style.minHeight, "288px");
  assert.equal(card.innerHTML, "");
  s.take("baby-b/sleep/status").resolve(awake);
  await done; await s.tick();
  await s.answerBars();
  assert.equal(card.style.minHeight, "288px", "still held until baby B's card arrives");
  s.app.renderDashboard(card); // Trends opens (#311)
  await s.answerStats();
  assert.equal(cardShown(s), "card of baby-b");
  assert.equal(card.style.minHeight, "");
});

test("a failed card load ends the hold: the card is hidden, not an empty gap (#108)", async () => {
  const s = await onBabyA();
  const done = switchToB(s);
  s.take("baby-b/sleep/status").resolve(awake);
  await done; await s.tick();
  s.app.renderDashboard(s.$("dash-main")); // Trends opens (#311)
  for (const c of s.calls.splice(0)) c.reject(new Error("Server error"));
  await s.tick(); await s.tick();
  assert.equal(barsShown(s), null, "failed bars are hidden too");
  const card = s.$("dash-main");
  assert.equal(card.hidden, true);
  assert.equal(card.classList.contains("pending"), false);
  assert.equal(card.style.minHeight, "");
});

test("a card that was already hidden holds no space on a switch (#108)", async () => {
  const s = await onBabyA();
  s.$("dash-main").hidden = true; // baby A had no numbers
  switchToB(s);
  assert.equal(s.$("dash-main").hidden, true);
  assert.ok(!s.$("dash-main").style.minHeight, "no height held");
});

test("slow status: nothing of baby A while waiting, then baby B's own bars, link and card", async () => {
  const s = await onBabyA();
  // A card refresh (the minute timer) and a bars reload for baby A are still running when
  // the switch happens.
  s.app.renderDashboard(s.$("dash-main"));
  s.app.refreshStatus();
  s.take("baby-a/sleep/status").resolve(asleep);
  await s.tick(); await s.tick();
  const done = switchToB(s);
  // Baby A's late answers arrive first: they must not bring A's card or bars back.
  await s.answerStats();
  assert.equal(cardShown(s), null);
  assert.equal(barsShown(s), null);
  s.take("baby-b/sleep/status").resolve(awake);
  await done; await s.tick();
  assert.equal(linkShown(s), "main.earlierSleep");
  assert.equal(s.$("big-text").textContent, "main.sleep");
  await s.answerBars();
  assert.equal(barsShown(s), "baby-b");
  s.app.renderDashboard(s.$("dash-main")); // Trends opens (#311)
  await s.answerStats();
  assert.equal(cardShown(s), "card of baby-b");
});

test("failed status: no bars, and a 'Try again' button (#95, #96, #311)", async () => {
  const s = await onBabyA();
  const done = switchToB(s);
  s.take("baby-b/sleep/status").reject(new Error("Server error"));
  await done; await s.tick();
  assert.deepEqual(s.toasts, ["Server error"]);
  assert.equal(linkShown(s), null);
  assert.equal(s.$("big-btn").disabled, false);
  assert.equal(s.$("big-text").textContent, "main.retry");
  assert.equal(s.$("big-btn").attrs["aria-label"], "main.retryAria");
  assert.equal(s.$("status-label").textContent, "main.statusFailed");
  assert.equal(s.ctx.state.status, null);
  // Offline or failing: the bars are hidden, and not even asked for (#311); never baby A's.
  assert.equal(barsShown(s), null);
  assert.deepEqual(s.calls.map((c) => c.url), []);
});

test("a tap on 'Try again' only reloads the status: it never logs a sleep", async () => {
  const s = await onBabyA();
  const done = switchToB(s);
  s.take("baby-b/sleep/status").reject(new Error("Server error"));
  await done; await s.answerStats();
  const tap = s.app.onBigButton();
  assert.equal(s.$("big-btn").disabled, true);
  assert.equal(s.$("big-text").textContent, "common.loading");
  assert.ok(s.calls.every((c) => c.method === "GET"), "no POST while the status is unknown");
  s.take("baby-b/sleep/status").resolve(awake);
  await tap; await s.tick();
  assert.equal(s.$("big-btn").disabled, false);
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(linkShown(s), "main.earlierSleep");
  // The pending automatic retry was dropped: the status is here.
  assert.equal(s.liveTimers().length, 0);
});

test("one automatic retry 5 s after a failure, and only one", async () => {
  const s = await onBabyA();
  const done = switchToB(s);
  s.take("baby-b/sleep/status").reject(new Error("Server error"));
  await done; await s.answerStats();
  const [retry] = s.liveTimers();
  assert.ok(retry, "a retry is scheduled");
  assert.equal(retry.ms, 5000);
  await s.fire(retry);
  s.take("baby-b/sleep/status").reject(new Error("Still failing"));
  await s.tick(); await s.answerStats();
  assert.equal(s.$("big-text").textContent, "main.retry");
  assert.equal(s.liveTimers().length, 0, "no endless retries: the next one waits for a tap");
  // And when the automatic retry works, the button is back without a tap.
  const t = await onBabyA();
  const d2 = switchToB(t);
  t.take("baby-b/sleep/status").reject(new Error("Server error"));
  await d2; await t.answerStats();
  await t.fire(t.liveTimers()[0]);
  t.take("baby-b/sleep/status").resolve(asleep);
  await t.tick(); await t.tick();
  assert.equal(t.$("big-text").textContent, "main.wakeUp");
  assert.equal(linkShown(t), "main.earlierWake");
});

test("switching baby again cancels a retry scheduled for the previous one", async () => {
  const s = await onBabyA();
  const done = switchToB(s);
  s.take("baby-b/sleep/status").reject(new Error("Server error"));
  await done; await s.answerStats();
  assert.equal(s.liveTimers().length, 1);
  s.app.selectBaby("baby-a");
  assert.equal(s.liveTimers().length, 0);
});

test("a late failure for the previous baby changes nothing for the new one", async () => {
  const s = await onBabyA();
  const first = switchToB(s);
  s.app.selectBaby("baby-a");
  const second = s.app.refreshStatus();
  s.take("baby-b/sleep/status").reject(new Error("Server error"));
  await first; await s.tick();
  assert.deepEqual(s.toasts, []);
  assert.equal(s.$("big-text").textContent, "common.loading");
  s.take("baby-a/sleep/status").resolve(asleep);
  await second; await s.tick();
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  assert.equal(s.liveTimers().length, 0);
});

test("a failed refresh with a status on screen keeps it usable (coming back to the app)", async () => {
  const s = await onBabyA();
  const done = s.app.refreshStatus();
  s.take("baby-a/sleep/status").reject(new Error("Offline"));
  await done; await s.tick();
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  assert.equal(s.$("big-btn").disabled, false);
  assert.equal(linkShown(s), "main.earlierWake");
  assert.equal(cardShown(s), "card of baby-a");
  assert.equal(barsShown(s), null, "offline: the bars are hidden (#311), the button still works");
  assert.equal(s.liveTimers().length, 0);
});

test("a press the server refused leaves the button usable; a logged press then a failed reload offers 'Try again'", async () => {
  const s = await onBabyA();
  let press = s.app.onBigButton();
  s.take("/sleep/stop").reject(new Error("Overlaps another sleep"));
  await s.tick();
  s.take("baby-a/sleep/status").reject(new Error("Offline"));
  await press; await s.tick();
  assert.equal(s.$("big-btn").disabled, false);
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  press = s.app.onBigButton();
  s.take("/sleep/stop").resolve({});
  await s.tick();
  s.take("baby-a/sleep/status").reject(new Error("Offline"));
  await press; await s.tick();
  // The old status is out of date after a logged press: never show it as current.
  assert.equal(s.$("big-text").textContent, "main.retry");
  assert.equal(s.$("big-btn").disabled, false);
});

test("no automatic retry once the main screen is left before the failure arrives (review on #107)", async () => {
  const s = await onBabyA();
  const done = switchToB(s);
  // The parent taps Log while baby B's status is still loading.
  s.$("view-main").hidden = true;
  s.take("baby-b/sleep/status").reject(new Error("Server error"));
  await done; await s.answerStats();
  assert.equal(s.liveTimers().length, 0);
});

test("a press for baby A that ends after a switch leaves baby B's status alone (review on #107)", async () => {
  const s = await onBabyA();
  const press = s.app.onBigButton(); // baby A is asleep: a stop
  const stop = s.take("baby-a/sleep/stop");
  const switched = switchToB(s);
  s.take("baby-b/sleep/status").resolve(awake);
  await switched; await s.tick();
  assert.equal(s.ctx.state.status, awake);
  stop.resolve({});
  await press; await s.tick();
  assert.equal(s.ctx.state.status, awake, "baby B's status is not cleared by baby A's press");
  // The switch cancelled baby A's tap (#16): baby B's screen already loaded its own status,
  // so the press doesn't reload it again.
  assert.equal(s.calls.filter((c) => c.url.includes("/status")).length, 0);
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(s.$("big-btn").disabled, false);
});

test("a press failing on a network error keeps the old status usable (the server guards it with 409)", async () => {
  const s = await onBabyA();
  const press = s.app.onBigButton();
  s.take("baby-a/sleep/stop").reject(new TypeError("Failed to fetch"));
  await s.tick();
  s.take("baby-a/sleep/status").reject(new TypeError("Failed to fetch"));
  await press; await s.tick();
  assert.deepEqual(s.toasts, ["Failed to fetch", "Failed to fetch"]);
  assert.equal(s.ctx.state.status, asleep);
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  assert.equal(s.$("big-btn").disabled, false);
  assert.equal(s.liveTimers().length, 0);
});

test("Show older never spins on a finished load left in logLoading (#96 item 2)", async () => {
  const s = sandbox();
  s.ctx.state.log = { babyId: "baby-a", older: null, rows: [], since: "2026-11-01T00:00:00Z" };
  // A finished load that (by a future mistake) was never cleared. With the old
  // `while (logLoading)` loop this never returns (it starves the event loop, so the race
  // below can't fire either): the pytest wrapper's 60 s timeout then fails the test.
  s.app.setLogLoading(Promise.resolve());
  const result = await Promise.race([
    s.app.loadOlder().then(() => "returned"),
    new Promise((r) => setTimeout(() => r("stuck"), 1000)),
  ]);
  assert.equal(result, "returned");
});

test("a switch hides the previous baby's unread-comments badge (#20)", async () => {
  const s = await onBabyA();
  const before = s.ctx.state.unreadHidden || 0;
  switchToB(s);
  assert.equal(s.ctx.state.unreadHidden, before + 1);
});
