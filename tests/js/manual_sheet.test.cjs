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
//     does a 5-digit year such as "20260-12-07T02:22" (#113; it used to throw, nothing shown);
//   - a wake-up before the start is refused before sending, translated (#112), but an untouched
//     sleep shorter than a minute can still be edited;
//   - a server refusal with a code (a 409's `code`, a 422 problem's `type`) shows the app's own
//     translated words, never the server's English (#112); one without a code shows as before;
//   - a wake-up "before the start" only because a typed time is in the spring-forward gap says
//     the time doesn't exist on the baby's clock (#164);
//   - a sleep longer than 16 h (BULK_LONG_MIN, as Add several) isn't sent at once: the sheet asks
//     "Is this right?" and the second Save with the same times sends it; other times ask again;
//     exactly 16 h is sent at once; an edit that keeps the times (a note) doesn't ask, one that
//     changes them does; "Add it" from a question asks too (#236);
//   - every refusal (the sheet's own checks, the server's, the question) scrolls the sheet to
//     the message, so it isn't left behind the sticky Save row (#411).
// Run by tests/test_manual_sheet.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

const { topLevel, constLine, fakeClassList } = require("./helpers.cjs");

/** A multi-line top-level `const name = { ... };` from app.js. */
function constBlock(name) {
  const start = new RegExp(`^const ${name} = \\{$`, "m").exec(APP_JS);
  assert.ok(start, `const ${name} not found in app.js`);
  const end = /^\};$/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 2);
}

const CODE = [
  "let editing = null;",
  "let manualLongOk = null;",
  constLine("tz"),
  constLine("BULK_LONG_MIN"),
  ...["zonedInput", "zoneOffsetMs", "fromBabyInput"].map(topLevel),
  constLine("toBabyInput"),
  constBlock("BULK_PROBLEM_KEYS"),
  ...["fmtDur", "longSleepQuestion", "isClockGap", "wakeBeforeStartKey", "sleepRefusalText", "showManualError", "openManual", "onSaveManual", "logChanged", "isSleepGone", "closeGoneSleep"].map(topLevel),
  /^class ApiError [^]*?^\}/m.exec(APP_JS)[0], // isSleepGone tells a 404 by it (#412)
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
    return (els[id] ||= { id, hidden: false, textContent: "", open: false, classList: fakeClassList(),
      showModal() { this.open = true; }, close() { this.open = false; },
      // How often the sheet was scrolled to this element (#411).
      scrolled: 0, scrollIntoView() { this.scrolled += 1; } });
  };
  const calls = [];
  const toasts = [];
  const ctx = {
    $, t: (k, v) => (v?.dur !== undefined ? `${k}:${v.dur}` : k), toast: (m) => toasts.push(m),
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
  assert.equal(s.$("manual-error").textContent, "bulk.err.endFuture");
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

/** An API refusal as apiFetch() throws it: the server's English text, the status, and the
 *  code (a 409's `code`) or the 422 problems (`detail`). */
function refusal(message, status, extra) {
  return Object.assign(new Error(message), { status }, extra);
}

test("a wake-up before the start is refused before sending, translated (Add, #112)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  s.form.start_at.value = s.local(OPENED - 10 * MIN);
  s.form.end_at.value = s.local(OPENED - 30 * MIN);
  await s.save();
  assert.equal(s.$("manual-error").textContent, "bulk.err.endBeforeStart");
  assert.equal(s.calls.length, 0);
  assert.equal(s.$("manual-dialog").open, true);
  s.form.end_at.value = s.form.start_at.value; // the same minute: not after the start either
  await s.save();
  assert.equal(s.$("manual-error").textContent, "bulk.err.endBeforeStart");
  assert.equal(s.calls.length, 0);
});

test("the same on Edit: a start moved after the wake-up is refused before the PATCH", async () => {
  const s = sandbox(OPENED);
  s.app.openManual({ id: "s1", start_at: new Date(OPENED - 90 * MIN).toISOString(), end_at: new Date(OPENED - 30 * MIN).toISOString(), notes: null });
  s.form.start_at.value = s.local(OPENED - 20 * MIN);
  await s.save();
  assert.equal(s.$("manual-error").textContent, "bulk.err.endBeforeStart");
  assert.equal(s.calls.length, 0);
});

test("an untouched sleep shorter than a minute can still be edited (its exact times are sent)", async () => {
  const s = sandbox(OPENED);
  // 12:00:05 - 12:00:50: both fields show 12:00, but the times sent are the stored ones.
  const start = new Date(Date.UTC(2026, 11, 7, 10, 0, 5)).toISOString();
  const end = new Date(Date.UTC(2026, 11, 7, 10, 0, 50)).toISOString();
  s.app.openManual({ id: "s1", start_at: start, end_at: end, notes: null });
  s.form.notes.value = "a short one";
  await s.save();
  assert.equal(s.$("manual-error").textContent, "");
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].method, "PATCH");
  assert.equal(s.calls[0].body.start_at, start);
  assert.equal(s.calls[0].body.end_at, end);
});

test("a server refusal with a code shows the app's own words, not the server's English (#112)", async () => {
  const cases = [
    // A phone clock that runs fast: the server's clock says the wake-up is still to come.
    [refusal("Wake-up time cannot be in the future", 409, { code: "end_in_future" }), "bulk.err.endFuture"],
    [refusal("Start time cannot be in the future", 409, { code: "start_in_future" }), "bulk.err.startFuture"],
    [refusal("Wake-up time must be after the sleep start", 409, { code: "end_before_start" }), "bulk.err.endBeforeStart"],
    [refusal("Overlaps an existing sleep entry", 409, { code: "overlaps_existing" }), "bulk.err.overlapsLog"],
    // Add's own check of the request (422): the code is the problem's type.
    [refusal("Wake-up time cannot be in the future", 422, { detail: [{ type: "end_in_future", loc: ["body"], msg: "Wake-up time cannot be in the future" }] }), "bulk.err.endFuture"],
    [refusal("A sleep time must be in the year 2000 or later.", 422, { detail: [
      { type: "too_early", loc: ["body", "start_at"], msg: "x" }, { type: "too_early", loc: ["body", "end_at"], msg: "x" },
    ] }), "when.err.tooEarly"],
  ];
  for (const [error, key] of cases) {
    for (const entry of [null, { id: "s1", start_at: new Date(OPENED - 90 * MIN).toISOString(), end_at: new Date(OPENED - 30 * MIN).toISOString(), notes: null }]) {
      const s = sandbox(OPENED);
      s.ctx.api = async () => { throw error; };
      s.app.openManual(entry);
      s.form.end_at.value = s.local(OPENED - MIN);
      await s.save();
      assert.equal(s.$("manual-error").textContent, key, `${error.message} (${entry ? "Edit" : "Add"})`);
      assert.equal(s.$("manual-dialog").open, true);
    }
  }
});

test("a refusal with a code the app doesn't know, or none, shows its own message", async () => {
  for (const error of [
    refusal("Something new", 409, { code: "not_a_known_code" }),
    refusal("Two problems", 422, { detail: [{ type: "end_in_future", msg: "a" }, { type: "missing", msg: "b" }] }),
    refusal("Couldn't reach the server", 0, {}),
  ]) {
    const s = sandbox(OPENED);
    s.ctx.api = async () => { throw error; };
    s.app.openManual();
    s.form.end_at.value = s.local(OPENED - MIN);
    await s.save();
    assert.equal(s.$("manual-error").textContent, error.message);
  }
});

test("a typed time in the spring gap: 'doesn't exist on the baby's clock', not 'after the start' (#164)", async () => {
  const s = sandbox(OPENED);
  s.ctx.state.baby.timezone = "Asia/Jerusalem"; // 27 Mar 2026: 02:00 -> 03:00
  s.app.openManual();
  s.form.start_at.value = "2026-03-27T02:30"; // doesn't exist: moves forward to 03:30
  s.form.end_at.value = "2026-03-27T03:15";
  await s.save();
  assert.equal(s.$("manual-error").textContent, "import.err.clockGap");
  assert.equal(s.calls.length, 0);
  // The wake-up in the gap, before a real start: the same words.
  s.form.start_at.value = "2026-03-27T03:45";
  s.form.end_at.value = "2026-03-27T02:30";
  await s.save();
  assert.equal(s.$("manual-error").textContent, "import.err.clockGap");
  // Real times the wrong way round keep the usual words.
  s.form.start_at.value = "2026-03-27T04:00";
  s.form.end_at.value = "2026-03-27T03:15";
  await s.save();
  assert.equal(s.$("manual-error").textContent, "bulk.err.endBeforeStart");
  assert.equal(s.calls.length, 0);
});

// ---- "Is this right?" before a very long sleep (#236) ----
const HOUR = 60 * MIN;
const NBSP = "\u00a0";
/** What the sheet shows for a long sleep of `dur` (fmtDur's text, with t() above). */
const LONG_QUESTION = (dur) => `bulk.warn.long:${dur.replaceAll(" ", NBSP)} manual.err.checkLong`;

/** Open Add and type a sleep from `start` to `end` (ms). */
function typeSleep(s, start, end) {
  s.form.start_at.value = s.local(start);
  s.form.end_at.value = s.local(end);
}

test("a 34 h sleep (a wrong day picked) asks first; the second Save sends it (#236)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  const end = OPENED - 30 * HOUR;
  typeSleep(s, end - 34 * HOUR, end);
  await s.save();
  assert.equal(s.calls.length, 0, "nothing sent on the first Save");
  assert.equal(s.$("manual-error").textContent, LONG_QUESTION("dur.hm"));
  assert.equal(s.$("manual-error").classList.contains("is-warning"), true, "a question, amber, not red");
  assert.equal(s.$("manual-dialog").open, true);
  await s.save();
  assert.equal(s.calls.length, 1, "the second Save with the same times sends it");
  assert.equal(s.calls[0].method, "POST");
  assert.equal(Date.parse(s.calls[0].body.end_at) - Date.parse(s.calls[0].body.start_at), 34 * HOUR);
  assert.equal(s.$("manual-dialog").open, false);
  assert.deepEqual(s.toasts, ["manual.added"]);
});

test("exactly 16 h is sent at once; 16 h 01 m asks (#236)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  const end = OPENED - 2 * HOUR;
  typeSleep(s, end - 16 * HOUR, end);
  await s.save();
  assert.equal(s.calls.length, 1);
  assert.equal(s.$("manual-error").textContent, "");

  const t = sandbox(OPENED);
  t.app.openManual();
  typeSleep(t, end - 16 * HOUR - MIN, end);
  await t.save();
  assert.equal(t.calls.length, 0);
  assert.match(t.$("manual-error").textContent, /^bulk\.warn\.long:/);
});

test("times changed after the question, still over 16 h: it asks again (#236)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  const end = OPENED - 2 * HOUR;
  typeSleep(s, end - 20 * HOUR, end);
  await s.save();
  assert.equal(s.calls.length, 0);
  typeSleep(s, end - 18 * HOUR, end); // another wrong guess
  await s.save();
  assert.equal(s.calls.length, 0, "new times: asked again");
  await s.save();
  assert.equal(s.calls.length, 1, "the same times again: sent");
});

test("times fixed after the question: saved at once, and the message goes (#236)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  const end = OPENED - 2 * HOUR;
  typeSleep(s, end - 34 * HOUR, end);
  await s.save();
  assert.equal(s.calls.length, 0);
  typeSleep(s, end - 10 * HOUR, end);
  await s.save();
  assert.equal(s.calls.length, 1);
  assert.equal(s.$("manual-error").classList.contains("is-warning"), false);
});

test("a red refusal after the question is red again, not amber (#236)", async () => {
  const s = sandbox(OPENED);
  s.ctx.api = async () => { throw refusal("Overlaps an existing sleep entry", 409, { code: "overlaps_existing" }); };
  s.app.openManual();
  const end = OPENED - 2 * HOUR;
  typeSleep(s, end - 20 * HOUR, end);
  await s.save(); // the question
  await s.save(); // confirmed: sent, refused
  assert.equal(s.$("manual-error").textContent, "bulk.err.overlapsLog");
  assert.equal(s.$("manual-error").classList.contains("is-warning"), false);
});

test("reopening the sheet forgets an earlier 'yes' (#236)", async () => {
  const s = sandbox(OPENED);
  const end = OPENED - 2 * HOUR;
  s.app.openManual();
  typeSleep(s, end - 20 * HOUR, end);
  await s.save();
  s.$("manual-dialog").close();
  s.app.openManual();
  assert.equal(s.$("manual-error").classList.contains("is-warning"), false);
  typeSleep(s, end - 20 * HOUR, end);
  await s.save();
  assert.equal(s.calls.length, 0, "a fresh sheet asks again");
});

/** A stored sleep from `start` to `end` (ms), as the log hands it to the sheet. */
function stored(start, end) {
  return { id: "s1", start_at: new Date(start).toISOString(), end_at: new Date(end).toISOString(), notes: null };
}

test("Edit: a 2 h sleep's times changed to 20 h asks first (#236)", async () => {
  const s = sandbox(OPENED);
  const end = OPENED - 2 * HOUR;
  s.app.openManual(stored(end - 2 * HOUR, end));
  s.form.start_at.value = s.local(end - 20 * HOUR);
  await s.save();
  assert.equal(s.calls.length, 0);
  assert.match(s.$("manual-error").textContent, /^bulk\.warn\.long:/);
  await s.save();
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].method, "PATCH");
});

test("Edit: only the note of a 17 h sleep changed: saved at once, no question (#236)", async () => {
  const s = sandbox(OPENED);
  const end = OPENED - 2 * HOUR;
  s.app.openManual(stored(end - 17 * HOUR, end));
  s.form.notes.value = "a long one, really";
  await s.save();
  assert.equal(s.$("manual-error").textContent, "");
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].method, "PATCH");
});

test("'Add it' from a question asks too, and sends through the question (#236)", async () => {
  const s = sandbox(OPENED);
  s.ctx.promptPath = (p) => `/api/babies/baby-a/prompts/${p.kind}`;
  const end = OPENED - 2 * HOUR;
  s.app.openManual(null, { kind: "missing_night", gap_key: "g1",
    suggested_start: new Date(end - 30 * HOUR).toISOString(), suggested_end: new Date(end).toISOString() });
  await s.save();
  assert.equal(s.calls.length, 0);
  await s.save();
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].url, "/api/babies/baby-a/prompts/missing_night");
  assert.equal(s.calls[0].body.answer, "add");
});

test("every refusal scrolls the sheet to its message, not just the question (#411)", async () => {
  const end = OPENED - 2 * HOUR;
  const cases = {
    "pick a time": (s) => { s.form.start_at.value = ""; s.form.end_at.value = s.local(end); },
    "in the future": (s) => typeSleep(s, OPENED - HOUR, OPENED + 10 * MIN),
    "wake-up before the start": (s) => typeSleep(s, end, end - HOUR),
    "over 16 h (the question)": (s) => typeSleep(s, end - 20 * HOUR, end),
    "refused by the server": (s) => {
      s.ctx.api = async () => { throw refusal("Overlaps an existing sleep entry", 409, { code: "overlaps_existing" }); };
      typeSleep(s, end - HOUR, end);
    },
  };
  for (const [name, setUp] of Object.entries(cases)) {
    const s = sandbox(OPENED);
    s.app.openManual();
    setUp(s);
    await s.save();
    assert.notEqual(s.$("manual-error").textContent, "", name);
    assert.equal(s.$("manual-error").scrolled, 1, `${name}: brought into view`);
  }
});

test("a sleep that saves doesn't scroll to the (empty) message (#411)", async () => {
  const s = sandbox(OPENED);
  s.app.openManual();
  typeSleep(s, OPENED - 2 * HOUR, OPENED - HOUR);
  await s.save();
  assert.equal(s.calls.length, 1);
  assert.equal(s.$("manual-error").scrolled, 0);
});
