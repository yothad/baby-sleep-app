// Undo on the toast after a big-button tap (#76, #18), run in node with a fake page and a
// fake server that keeps the baby's sleeps the way the real one does.
//
// The real functions from app.js (toast, logStartOrStop, undoKind, undoTap, onBigButton,
// refreshStatus, renderStatus, deleteWarning) run in a small sandbox. It checks:
//   - SLEEP then WAKE UP a second later, then Undo: the seconds-long sleep is removed in one
//     tap (POST /discard), no sleep is left and the button says SLEEP again (#76);
//   - Undo after SLEEP removes the sleep just started; Undo after WAKE UP of a real sleep
//     reopens it (POST /reopen) and the baby is asleep again;
//   - a sleep with a note gets no Undo after SLEEP; a short sleep with comments is reopened
//     after WAKE UP, never removed;
//   - the Undo toast stays 8 s (a plain one 3.2 s), a newer toast replaces it and its button,
//     and a double tap on Undo sends one request;
//   - the "Earlier…" sheet's start/stop has no Undo; an Undo after switching baby acts on the
//     baby it was for and leaves the new baby's screen alone;
//   - the delete confirmation's warning for a note and/or comments (#18).
// Run by tests/test_undo_toast_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` / `async function name` in app.js (as in
 * switch_baby_card.test.cjs): from its first line to the first `}` at the start of a line. */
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
  constLine("latestRequest"),
  constLine("STATUS_RETRY_MS"),
  constLine("UNDO_MS"),
  constLine("MISTAP_MINUTES"),
  ...["toast", "startRequest", "refreshStatus", "hideEarlierLink", "stopStatusRetry", "showStatusFailed",
    "renderStatus", "stopTimer", "logStartOrStop", "undoKind", "undoTap", "onBigButton", "deleteWarning"].map(topLevel),
  "globalThis.app = { toast, logStartOrStop, onBigButton, deleteWarning };",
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
      s.end_at = null;
      return Promise.resolve(out(s));
    }
    if (action === "discard") {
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

function sandbox() {
  const els = {};
  const $ = (id) => (els[id] ||= element("div", id));
  const clock = { now: Date.parse("2026-12-06T13:00:00Z") };
  const server = fakeServer(clock);
  const timers = [];
  const ctx = {
    $, t: (k) => k, tn: (k, count) => (count === 1 ? `${k}.one` : k),
    document: { createElement: (tag) => element(tag) },
    state: { me: { babies: BABIES }, baby: BABIES[0], status: null, timer: null, statusRetry: null, log: null },
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    renderDashboard: () => {}, openLog: async () => { ctx.logReloads = (ctx.logReloads || 0) + 1; },
    fmtTime: (iso) => iso, fmtClock: () => "0:00",
    navigator: {},
    setTimeout: (fn, ms) => { const h = { fn, ms, cleared: false }; timers.push(h); return h; },
    clearTimeout: (h) => { if (h) h.cleared = true; },
    setInterval: () => 1, clearInterval: () => {},
    Date, Promise, Map, Error, Boolean,
    api: server.api,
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
  assert.ok(s.undoButton(), "Undo after SLEEP");
  s.clock.now += 1500; // the second tap
  await s.press();
  assert.equal(s.toastText(), "main.wokeLogged");
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.$("big-text").textContent, "main.sleep");

  s.undoButton().click();
  await s.tick();
  assert.deepEqual(s.server.sleeps["baby-a"], [], "the seconds-long sleep is gone");
  assert.equal(s.server.requests.filter((r) => r.includes("/discard")).length, 1);
  assert.equal(s.server.requests.filter((r) => r.includes("/reopen")).length, 0);
  assert.equal(s.toastText(), "main.undoneStart");
  assert.equal(s.undoButton(), null, "the result toast has no Undo of its own");
  assert.equal(s.$("big-text").textContent, "main.sleep");
  assert.equal(s.ctx.state.status.is_sleeping, false);
});

test("Undo after SLEEP removes the sleep just started", async () => {
  const s = await awakeOnMain();
  await s.press();
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
  s.undoButton().click();
  await s.tick();
  assert.deepEqual(s.server.sleeps["baby-a"], []);
  assert.equal(s.toastText(), "main.undoneStart");
  assert.equal(s.$("big-text").textContent, "main.sleep");
});

test("Undo after WAKE UP of a real sleep reopens it: still asleep", async () => {
  const s = await awakeOnMain();
  await s.press();
  s.clock.now += 40 * 6e4;
  await s.press();
  assert.equal(s.$("big-text").textContent, "main.sleep");
  s.undoButton().click();
  await s.tick();
  assert.ok(s.server.requests.some((r) => r.endsWith("/reopen")));
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.server.sleeps["baby-a"][0].end_at, null);
  assert.equal(s.toastText(), "main.undoneStop");
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
});

test("a sleep with a note gets no Undo after SLEEP; a short sleep with comments is reopened, not removed", async () => {
  const s = await awakeOnMain();
  s.clock.startNote = "synthetic note";
  await s.press();
  assert.equal(s.toastText(), "main.sleepStarted");
  assert.equal(s.undoButton(), null);
  await s.press(); // stop it

  // undoKind decides from what the server answered for the stop.
  const kind = (sleep, stopped) => vm.runInContext(`undoKind(${JSON.stringify(sleep)}, ${stopped})`, s.ctx);
  assert.equal(kind({ notes: null, comment_count: 0, duration_minutes: null }, false), "discard");
  assert.equal(kind({ notes: "x", comment_count: 0, duration_minutes: null }, false), null);
  assert.equal(kind({ notes: null, comment_count: 2, duration_minutes: null }, false), null);
  assert.equal(kind({ notes: null, comment_count: 0, duration_minutes: 0.02 }, true), "discard");
  assert.equal(kind({ notes: null, comment_count: 1, duration_minutes: 0.02 }, true), "reopen");
  assert.equal(kind({ notes: "x", comment_count: 0, duration_minutes: 0.02 }, true), "reopen");
  assert.equal(kind({ notes: null, comment_count: 0, duration_minutes: 1 }, true), "reopen");
});

test("the Undo toast stays 8 s, a plain toast 3.2 s; a newer toast replaces the button", async () => {
  const s = await awakeOnMain();
  await s.press();
  assert.equal(s.toastTimer().ms, 8000);
  s.app.toast("plain");
  assert.equal(s.toastTimer().ms, 3200);
  assert.equal(s.undoButton(), null, "a newer toast takes the Undo away");
  // After 8 s the Undo toast hides itself.
  await s.press(); // stop: a new Undo toast
  const timer = s.toastTimer();
  assert.ok(s.undoButton());
  timer.fn();
  assert.equal(s.undoButton(), null);
  assert.equal(s.$("toast").hidden, true);
});

test("a double tap on Undo sends one request", async () => {
  const s = await awakeOnMain();
  await s.press();
  const btn = s.undoButton();
  btn.click(); btn.click();
  await s.tick();
  assert.equal(s.server.requests.filter((r) => r.includes("/discard")).length, 1);
});

test("the Earlier… sheet's start has no Undo", async () => {
  const s = await awakeOnMain();
  await s.app.logStartOrStop(false, "2026-12-06T12:40:00Z");
  assert.equal(s.toastText(), "main.sleepStarted");
  assert.equal(s.undoButton(), null);
});

test("an Undo after switching baby acts on the baby it was for, and leaves the new baby's screen", async () => {
  const s = await awakeOnMain();
  await s.press(); // baby A asleep
  const undo = s.undoButton();
  s.ctx.state.baby = BABIES[1];
  s.ctx.state.status = { is_sleeping: false, current: null, last_woke_at: null };
  const before = s.server.requests.length;
  undo.click();
  await s.tick();
  assert.deepEqual(s.server.sleeps["baby-a"], []);
  const after = s.server.requests.slice(before);
  assert.deepEqual(after, [`POST /api/babies/baby-a/sleep/s1/discard`], "no status reload for baby B");
});

test("a refused Undo shows the server's message and reloads the status", async () => {
  const s = await awakeOnMain();
  await s.press();
  // The consultant commented on it meanwhile: the server refuses to remove it.
  s.server.sleeps["baby-a"][0].comment_count = 1;
  s.undoButton().click();
  await s.tick();
  assert.equal(s.toastText(), "This sleep has a note or comments");
  assert.equal(s.server.sleeps["baby-a"].length, 1);
  assert.equal(s.$("big-text").textContent, "main.wakeUp");
});

test("the delete confirmation warns about the note and comments that go too (#18)", () => {
  const s = sandbox();
  assert.equal(s.app.deleteWarning(false, 0), null);
  assert.equal(s.app.deleteWarning(true, 0), "deleteSleep.note");
  assert.equal(s.app.deleteWarning(false, 1), "deleteSleep.comments.one");
  assert.equal(s.app.deleteWarning(false, 3), "deleteSleep.comments");
  assert.equal(s.app.deleteWarning(true, 1), "deleteSleep.noteAndComments.one");
  assert.equal(s.app.deleteWarning(true, 2), "deleteSleep.noteAndComments");
});
