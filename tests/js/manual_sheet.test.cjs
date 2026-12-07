// The Add / Edit sleep sheet (#77), run in node with a fake page, a fake clock and a fake server.
//
// The bug: openManual() set the "Woke up" field's `max` to the minute the sheet was opened and
// never updated it, so the browser's own form check refused a valid recent wake-up time once the
// sheet had been open a minute (with an untranslated tooltip, and nothing sent).
//
// The fake form below behaves like a browser on submit: unless the form has `noValidate`, a
// required field that is empty or a datetime-local value later than its `max` blocks the submit
// (that's the browser's constraint check; datetime-local values compare correctly as strings).
// The real openManual() and onSaveManual() from app.js run in a sandbox. It checks:
//   - a wake-up one minute ago is saved (POST, or PATCH when editing) after the sheet has been
//     open for 2 minutes;
//   - a wake-up that really is in the future is refused before sending, with the translated
//     message, judged by the clock at the moment of saving;
//   - an empty time gets the translated "Pick a time." instead of the browser's tooltip, and so
//     does a 5-digit year such as "20260-12-07T02:22" (#113; it used to throw, nothing shown).
// Run by tests/test_manual_sheet.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` / `async function name` in app.js (as in the other node tests). */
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
  "let editing = null;",
  "let addingFor = null;",
  constLine("tz"),
  ...["zonedInput", "zoneOffsetMs", "fromBabyInput"].map(topLevel),
  constLine("toBabyInput"),
  ...["openManual", "onSaveManual"].map(topLevel),
  "globalThis.app = { openManual, onSaveManual };",
].join("\n");

const INDEX_HTML = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "index.html"), "utf8");
/** Whether the manual form in index.html carries `novalidate`, as the real page would load it. */
const MANUAL_FORM_NOVALIDATE = /<form id="manual-form"[^>]*\bnovalidate\b/.test(INDEX_HTML);

function input(name) {
  return { name, value: "", max: "", min: "", required: name !== "notes" };
}

/** A fake page; each test sets the fake clock with `now`. */
function sandbox(startMs) {
  let now = startMs;
  class FakeDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(now); }
    static now() { return now; }
  }
  const els = {};
  const form = {
    id: "manual-form", noValidate: MANUAL_FORM_NOVALIDATE,
    start_at: input("start_at"), end_at: input("end_at"), notes: input("notes"),
  };
  const $ = (id) => {
    if (id === "manual-form") return form;
    return (els[id] ||= { id, hidden: false, textContent: "", open: false,
      showModal() { this.open = true; }, close() { this.open = false; } });
  };
  const calls = [];
  const toasts = [];
  const ctx = {
    $, t: (k) => k, toast: (m) => toasts.push(m),
    state: { baby: { id: "baby-a" } },
    babyPath: (p) => `/api/babies/baby-a${p}`,
    refreshStatus() {}, openLog() {},
    // The where/how chips (#21) have their own test (sleep_tags.test.cjs).
    fillTagChips() {}, readTagChips: () => ({}), tagsBody: () => ({}), rememberSleepTags() {},
    Date: FakeDate, Math, Number, Promise,
    api: async (url, opts = {}) => { calls.push({ url, method: opts.method || "GET", body: opts.body }); return {}; },
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  // The view the "Add" button opens from: the main screen (log hidden).
  $("view-log").hidden = true;

  /** Tap "Save" like a browser: its own constraint check first, unless the form has novalidate. */
  async function save() {
    if (!form.noValidate) {
      for (const f of [form.start_at, form.end_at]) {
        if (f.required && !f.value) return "blocked by the browser";
        if (f.max && f.value > f.max) return "blocked by the browser";
      }
    }
    await ctx.app.onSaveManual({ preventDefault() {}, target: form });
    return "submitted";
  }
  return { ctx, app: ctx.app, $, form, calls, toasts, save, setNow: (ms) => { now = ms; }, local: (ms) => vm.runInContext(`toBabyInput(${ms})`, ctx) };
}

const OPENED = Date.UTC(2026, 11, 7, 12, 43, 20); // a fixed, synthetic moment
const MIN = 6e4;

test("a wake-up one minute ago is saved after the sheet was open 2 minutes (Add)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  s.setNow(OPENED + 2 * MIN);
  s.form.end_at.value = s.local(OPENED + MIN);
  assert.equal(await s.save(), "submitted");
  assert.equal(s.$("manual-error").textContent, "");
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].method, "POST");
  assert.equal(s.calls[0].url, "/api/babies/baby-a/sleep");
  assert.deepEqual(s.toasts, ["manual.added"]);
  assert.equal(s.$("manual-dialog").open, false);
});

test("the same after 2 minutes on Edit: the PATCH is sent", async () => {
  const s = sandbox(OPENED);
  s.app.openManual({ id: "s1", start_at: new Date(OPENED - 90 * MIN).toISOString(), end_at: new Date(OPENED - 30 * MIN).toISOString(), notes: null });
  s.setNow(OPENED + 2 * MIN);
  s.form.end_at.value = s.local(OPENED + MIN);
  assert.equal(await s.save(), "submitted");
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].method, "PATCH");
  assert.equal(s.calls[0].url, "/api/babies/baby-a/sleep/s1");
});

test("the current minute is still fine: its start is already past", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  s.setNow(OPENED + 5 * MIN);
  s.form.end_at.value = s.local(OPENED + 5 * MIN); // the minute, i.e. hh:mm:00 <= now
  assert.equal(await s.save(), "submitted");
  assert.equal(s.calls.length, 1);
});

test("a wake-up that really is in the future is refused before sending, translated", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  s.setNow(OPENED + 2 * MIN);
  s.form.end_at.value = s.local(OPENED + 4 * MIN); // two minutes after the save
  assert.equal(await s.save(), "submitted"); // our own check, not the browser's tooltip
  assert.equal(s.$("manual-error").textContent, "when.err.future");
  assert.equal(s.calls.length, 0);
  assert.equal(s.$("manual-dialog").open, true);
});

test("an empty time gets the translated 'Pick a time.'", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  s.form.end_at.value = "";
  assert.equal(await s.save(), "submitted");
  assert.equal(s.$("manual-error").textContent, "when.err.pickTime");
  assert.equal(s.calls.length, 0);
});

test("a server refusal is still shown as before", async () => {
  const s = sandbox(OPENED);
  s.ctx.api = async () => { throw new Error("That overlaps another sleep"); };
  s.app.openManual();
  s.form.end_at.value = s.local(OPENED - MIN);
  await s.save();
  assert.equal(s.$("manual-error").textContent, "That overlaps another sleep");
  assert.equal(s.$("manual-dialog").open, true);
});

test("a 5-digit year gets 'Pick a time.' instead of a silent RangeError (#113)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  s.form.start_at.value = "20260-12-07T02:22"; // Chromium's year segment takes up to 6 digits
  s.form.end_at.value = "2026-12-07T03:00";
  assert.equal(await s.save(), "submitted");
  assert.equal(s.$("manual-error").textContent, "when.err.pickTime");
  assert.equal(s.calls.length, 0);
  assert.equal(s.$("manual-dialog").open, true);
  s.form.start_at.value = "2026-12-07T02:22";
  s.form.end_at.value = "20270-01-01T10:00"; // the same in "Woke up" (no `max` since #109)
  await s.save();
  assert.equal(s.$("manual-error").textContent, "when.err.pickTime");
  assert.equal(s.calls.length, 0);
});
