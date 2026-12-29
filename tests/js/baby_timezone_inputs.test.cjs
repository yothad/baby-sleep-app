// The sleep pickers use the baby's timezone, like the log (#12), run in node with the real
// functions from app.js, a fake page, a fake clock and a fake server.
//
// The bug: the `datetime-local` pickers (Add/Edit, "Earlier…", Edit start time) were read and
// written in the phone's timezone, while the log, the status line ("Awake since 16:57") and the
// error messages show the baby's timezone. A parent in London typing 10:00 for a baby in
// Jerusalem saved a sleep the log showed at 12:00; the "Earlier…" picker opened at a time that
// didn't match "Awake since", and its max/min and the Save-time future check (#109) compared the
// wrong instants.
//
// The phone's timezone is the process's TZ: tests/test_baby_timezone_inputs.py runs this file
// under TZ=Europe/London and TZ=America/New_York (`TZ=Europe/London node --test <this file>`);
// without TZ every case is skipped.
// The babies are in Asia/Jerusalem and America/New_York, so one case has the baby in the
// phone's zone. DST edge dates: Jerusalem's spring gap (27 Mar 2026, 02:00 -> 03:00) and autumn
// overlap (25 Oct 2026, 02:00 -> 01:00, the same night London's clocks go back), and New York's
// (8 Mar 2026 gap, 1 Nov 2026 overlap).

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");

const PHONE_TZ = Intl.DateTimeFormat().resolvedOptions().timeZone;

const { topLevel, constLine, helpers, fakeClassList, sharedJs } = require("./helpers.cjs");

const CODE = [
  sharedJs(), // fmtTime uses clockText
  helpers(),
  // The helpers block holds the real toast(), which builds DOM nodes (Undo button, #76); it
  // isn't under test here (see undo_toast.test.cjs), so a no-op stands in for it.
  "toast = () => {};",
  "let editing = null;",
  constLine("EARLIER_MINUTES"),
  constLine("when"),
  constLine("ALREADY_ANSWERED"),
  ...["openManual", "onSaveManual", "logChanged", "openWhen", "whenProblem", "onWhenQuick", "onWhenSubmit", "saveWhen",
    "openReview", "answerReview", "longSleepQuestion"].map(topLevel),
  // The sheet's over-16 h question (#236): onSaveManual asks it before saving.
  "let manualLongOk = null;",
  constLine("BULK_LONG_MIN"),
].join("\n");

function input(name) {
  return { name, value: "", max: "", min: "" };
}

/** A fake page for a baby in `babyTz`, with the clock at `nowMs`. */
function sandbox(babyTz, nowMs) {
  let now = nowMs;
  class FakeDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(now); }
    static now() { return now; }
  }
  const els = {};
  const forms = {
    "manual-form": { start_at: input("start_at"), end_at: input("end_at"), notes: input("notes") },
    "when-form": { at: input("at") },
  };
  const $ = (id) => forms[id] || (els[id] ||= { id, hidden: false, textContent: "", innerHTML: "", open: false, classList: fakeClassList(),
    showModal() { this.open = true; }, close() { this.open = false; },
    querySelectorAll() { return []; } });
  const calls = [];
  const status = { is_sleeping: false, current: null, last_woke_at: null };
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    $, t: (k, p) => (p ? `${k} ${JSON.stringify(p)}` : k), locale: () => "en-GB",
    toast() {}, refreshStatus() {}, openLog() {}, renderStatus() {},
    // The where/how chips (#21) have their own test (sleep_tags.test.cjs).
    fillTagChips() {}, readTagChips: () => ({}), tagsBody: () => ({}), rememberSleepTags() {},
    state: { baby: { id: "baby-a", name: "Test Baby", timezone: babyTz } },
    babyPath: (p = "") => `/api/babies/baby-a${p}`,
    Date: FakeDate, Math, Number, Promise, Intl, JSON, String, Map, setTimeout: () => 0, clearTimeout() {},
    api: async (url, opts = {}) => {
      if (url.endsWith("/sleep/status")) return status;
      calls.push({ url, method: opts.method || "GET", body: opts.body }); return {};
    },
    logStartOrStop: async (isSleeping, at) => { calls.push({ url: "logStartOrStop", method: "POST", body: { at } }); },
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  $("view-log").hidden = true;
  $("view-main").hidden = true;
  const run = (src) => vm.runInContext(src, ctx);
  return {
    ctx, $, calls, status, run,
    manual: forms["manual-form"], whenForm: forms["when-form"],
    setNow: (ms) => { now = ms; },
    /** What the log shows for an instant: the real fmtTime (baby's timezone). */
    shown: (iso) => run(`fmtTime(${JSON.stringify(iso)})`),
    async saveManual() { await run("onSaveManual")({ preventDefault() {}, target: forms["manual-form"] }); },
    async submitWhen() { run("onWhenSubmit")({ preventDefault() {} }); await new Promise((r) => setImmediate(r)); },
  };
}

const MIN = 6e4;
const iso = (ms) => new Date(ms).toISOString();
const JLM = "Asia/Jerusalem";
const NYC = "America/New_York";

// Without TZ the phone's zone is whatever the machine has (it could even be the baby's, and
// then the bug can't show), so the whole file is skipped rather than half-meaningful.
const NO_TZ = !process.env.TZ && "run with TZ=Europe/London or TZ=America/New_York (see the .py wrapper)";
const tzTest = (name, fn) => test(name, { skip: NO_TZ }, fn);

// ---------- Add / Edit sheet ----------

for (const [babyTz, nowIso, wantStartUtc] of [
  [JLM, "2026-12-03T12:00:00Z", "2026-12-03T08:00:00.000Z"], // Jerusalem is UTC+2 in December
  [NYC, "2026-12-03T20:00:00Z", "2026-12-03T15:00:00.000Z"], // New York is UTC-5
]) {
  tzTest(`Add 10:00-10:30 for a baby in ${babyTz}: saved at 10:00 baby time, the log shows 10:00`, async () => {
    const s = sandbox(babyTz, Date.parse(nowIso));
    s.run("openManual")();
    s.manual.start_at.value = "2026-12-03T10:00";
    s.manual.end_at.value = "2026-12-03T10:30";
    await s.saveManual();
    assert.equal(s.$("manual-error").textContent, "");
    assert.equal(s.calls.length, 1);
    assert.equal(s.calls[0].body.start_at, wantStartUtc);
    assert.equal(Date.parse(s.calls[0].body.end_at) - Date.parse(s.calls[0].body.start_at), 30 * MIN);
    assert.equal(s.shown(s.calls[0].body.start_at), "10:00");
    assert.equal(s.shown(s.calls[0].body.end_at), "10:30");
  });

  tzTest(`Edit round-trips for a baby in ${babyTz}: the fields show the log's times, Save keeps them`, async () => {
    const s = sandbox(babyTz, Date.parse(nowIso));
    const entry = { id: "s1", start_at: wantStartUtc, end_at: iso(Date.parse(wantStartUtc) + 30 * MIN), notes: null };
    s.run("openManual")(entry);
    assert.equal(s.manual.start_at.value, "2026-12-03T10:00");
    assert.equal(s.manual.end_at.value, "2026-12-03T10:30");
    await s.saveManual();
    assert.equal(s.calls[0].method, "PATCH");
    assert.equal(s.calls[0].body.start_at, entry.start_at);
    assert.equal(s.calls[0].body.end_at, entry.end_at);
  });

  tzTest(`Add opens at "now" on the baby's clock (${babyTz})`, () => {
    const s = sandbox(babyTz, Date.parse(nowIso) + 25 * 1000);
    s.run("openManual")();
    const nowShown = s.shown(nowIso);
    assert.equal(s.manual.end_at.value.slice(11), nowShown);
  });
}

tzTest("the Save-time future check (#109) compares real instants, not wall clocks", async () => {
  // 12:00 UTC = 14:00 in Jerusalem, 12:00 in London, 07:00 in New York.
  const now = Date.parse("2026-12-03T12:00:00Z");
  const s = sandbox(JLM, now);
  s.run("openManual")();
  s.manual.start_at.value = "2026-12-03T13:00";
  s.manual.end_at.value = "2026-12-03T13:30"; // 11:30 UTC: past, though later than the phone's clock
  await s.saveManual();
  assert.equal(s.$("manual-error").textContent, "");
  assert.equal(s.calls.length, 1);

  s.manual.end_at.value = "2026-12-03T14:05"; // 12:05 UTC: really in the future
  await s.saveManual();
  assert.equal(s.$("manual-error").textContent, "bulk.err.endFuture");
  assert.equal(s.calls.length, 1);

  const ny = sandbox(NYC, now);
  ny.run("openManual")();
  ny.manual.start_at.value = "2026-12-03T06:00";
  ny.manual.end_at.value = "2026-12-03T07:05"; // 12:05 UTC: future, though the London clock is past it
  await ny.saveManual();
  assert.equal(ny.$("manual-error").textContent, "bulk.err.endFuture");
  assert.equal(ny.calls.length, 0);
  ny.manual.end_at.value = "2026-12-03T07:00"; // the current minute is fine
  await ny.saveManual();
  assert.equal(ny.$("manual-error").textContent, "");
  assert.equal(ny.calls.length, 1);
});

// ---------- DST edges ----------

tzTest("Jerusalem's spring gap: 02:30 on 27 Mar 2026 doesn't exist; it moves forward to 03:30", async () => {
  const s = sandbox(JLM, Date.parse("2026-03-27T12:00:00Z"));
  s.run("openManual")();
  s.manual.start_at.value = "2026-03-27T01:30"; // +02:00
  s.manual.end_at.value = "2026-03-27T02:30"; // in the gap
  await s.saveManual();
  const { start_at, end_at } = s.calls[0].body;
  assert.equal(start_at, "2026-03-26T23:30:00.000Z");
  assert.equal(end_at, "2026-03-27T00:30:00.000Z"); // 02:30 read on the winter clock
  assert.equal(s.shown(end_at), "03:30"); // what the clock on the wall said at that instant
});

tzTest("Jerusalem's autumn overlap: 01:30 on 25 Oct 2026 happens twice; the first one is used", async () => {
  const s = sandbox(JLM, Date.parse("2026-10-25T12:00:00Z"));
  s.run("openManual")();
  s.manual.start_at.value = "2026-10-24T23:00"; // +03:00
  s.manual.end_at.value = "2026-10-25T06:00"; // +02:00 after the change
  await s.saveManual();
  assert.equal(s.calls[0].body.start_at, "2026-10-24T20:00:00.000Z");
  assert.equal(s.calls[0].body.end_at, "2026-10-25T04:00:00.000Z"); // 8 h of sleep, not 7 or 9

  s.manual.start_at.value = "2026-10-25T01:30";
  s.manual.end_at.value = "2026-10-25T05:00";
  await s.saveManual();
  assert.equal(s.calls[1].body.start_at, "2026-10-24T22:30:00.000Z"); // the first 01:30 (+03:00)
});

tzTest("New York's gap (8 Mar 2026) and overlap (1 Nov 2026)", async () => {
  const s = sandbox(NYC, Date.parse("2026-11-02T12:00:00Z"));
  s.run("openManual")();
  s.manual.start_at.value = "2026-03-08T01:30"; // -05:00
  s.manual.end_at.value = "2026-03-08T02:15"; // gap: read as -05:00, shown 03:15
  await s.saveManual();
  assert.equal(s.calls[0].body.start_at, "2026-03-08T06:30:00.000Z");
  assert.equal(s.calls[0].body.end_at, "2026-03-08T07:15:00.000Z");
  assert.equal(s.shown(s.calls[0].body.end_at), "03:15");

  s.manual.start_at.value = "2026-11-01T01:30"; // twice: the first is -04:00
  s.manual.end_at.value = "2026-11-01T03:00"; // -05:00
  await s.saveManual();
  assert.equal(s.calls[1].body.start_at, "2026-11-01T05:30:00.000Z");
  assert.equal(s.calls[1].body.end_at, "2026-11-01T08:00:00.000Z");
});

tzTest("every sleep across the DST nights opens in Edit with the times the log shows", () => {
  let seenRepeated = 0;
  for (const [babyTz, fromIso] of [[JLM, "2026-03-26T18:00:00Z"], [JLM, "2026-10-24T18:00:00Z"],
    [NYC, "2026-03-08T02:00:00Z"], [NYC, "2026-11-01T02:00:00Z"], [JLM, "2026-03-28T22:00:00Z"]]) { // the last: London's change
    const s = sandbox(babyTz, Date.parse("2027-01-01T00:00:00Z"));
    for (let ms = Date.parse(fromIso); ms < Date.parse(fromIso) + 12 * 36e5; ms += 15 * MIN) {
      s.run("openManual")({ id: "s", start_at: iso(ms), end_at: iso(ms + 15 * MIN), notes: null });
      assert.equal(s.manual.start_at.value.slice(11), s.shown(iso(ms)), `${babyTz} ${iso(ms)}`);
      const back = s.run("fromBabyInput")(s.manual.start_at.value);
      // Saved unchanged, the same instant, except in the second pass of a repeated hour,
      // which the picker can't tell from the first: it becomes the first (documented choice).
      const repeated = back === ms - 36e5 && s.shown(iso(back)) === s.shown(iso(ms));
      assert.ok(back === ms || repeated, `${babyTz} ${iso(ms)} round trip gave ${iso(back)}`);
      if (repeated) seenRepeated += 1;
    }
  }
  assert.equal(seenRepeated, 8); // 4 quarter-hours in each of the two repeated hours
});

// ---------- "Earlier…" sheet and Edit start time ----------

tzTest('"Earlier…" opens at one minute ago on the baby\'s clock; max/min match "Awake since"', async () => {
  const now = Date.parse("2026-12-05T23:51:20Z"); // 01:51 in Jerusalem on the 6th, 18:51 in New York
  const lastWoke = "2026-12-05T23:35:42Z"; // "Awake since 01:35"
  const s = sandbox(JLM, now);
  s.status.last_woke_at = lastWoke;
  await s.run("openWhen")();
  assert.equal(s.whenForm.at.value, "2026-12-06T01:50");
  assert.equal(s.whenForm.at.max, "2026-12-06T01:50");
  assert.equal(s.whenForm.at.min, "2026-12-06T01:35");
  assert.equal(s.whenForm.at.min.slice(11), s.shown(lastWoke)); // the "Awake since" time

  // Typing the time the error message names (the last wake-up) is accepted: the exact wake-up.
  s.whenForm.at.value = "2026-12-06T01:34";
  await s.submitWhen();
  assert.match(s.$("when-error").textContent, /when\.err\.beforeLastWake .*01:35/);
  s.whenForm.at.value = "2026-12-06T01:35";
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "");
  assert.deepEqual(s.calls.at(-1).body, { at: new Date(lastWoke).toISOString() });

  // The current minute on the baby's clock is "now", not a pickable time.
  s.whenForm.at.value = "2026-12-06T01:51";
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "when.err.pickPast");
  s.whenForm.at.value = "2026-12-06T01:45";
  await s.submitWhen();
  assert.equal(s.calls.at(-1).body.at, "2026-12-05T23:45:00.000Z");
});

tzTest('"Earlier…": a 5-digit year gets "Pick a time." instead of a silent RangeError (#113)', async () => {
  const s = sandbox(JLM, Date.parse("2026-12-05T23:51:20Z"));
  await s.run("openWhen")();
  s.whenForm.at.value = "20270-01-01T10:00";
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "when.err.pickTime");
  assert.equal(s.calls.length, 0);
  s.whenForm.at.value = "";
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "when.err.pickTime");
});

tzTest("Edit start time opens at the sleep's start as the log shows it, and saves the same instant", async () => {
  const now = Date.parse("2026-12-03T20:00:00Z");
  const s = sandbox(NYC, now);
  const sleep = { id: "s9", start_at: "2026-12-03T19:12:00Z", end_at: null }; // 14:12 in New York
  s.status.is_sleeping = true; s.status.current = sleep;
  await s.run("openWhen")(sleep);
  assert.equal(s.whenForm.at.value, "2026-12-03T14:12");
  assert.equal(s.whenForm.at.max, "2026-12-03T14:59");
  s.whenForm.at.value = "2026-12-03T14:00";
  await s.submitWhen();
  assert.equal(s.calls.at(-1).method, "PATCH");
  assert.equal(s.calls.at(-1).body.start_at, "2026-12-03T19:00:00.000Z");
});

// ---------- Edit keeps an untouched time exactly (review of #116) ----------

tzTest("a note-only Edit sends the stored times unchanged, seconds included", async () => {
  const s = sandbox(JLM, Date.parse("2026-12-03T12:00:00Z"));
  // A big-button sleep: real seconds. The sleep before it ended at 10:00:20 local time, so
  // re-reading "10:00" as 10:00:00 would overlap it and the server would refuse the edit.
  const entry = { id: "s2", start_at: "2026-12-03T08:00:42Z", end_at: "2026-12-03T09:12:07Z", notes: null };
  s.run("openManual")(entry);
  s.manual.notes.value = "teething";
  await s.saveManual();
  assert.equal(s.calls[0].method, "PATCH");
  assert.equal(s.calls[0].body.start_at, entry.start_at);
  assert.equal(s.calls[0].body.end_at, entry.end_at);
  assert.equal(s.calls[0].body.notes, "teething");
});

tzTest("Edit: only the field that was changed is re-read from the picker", async () => {
  const s = sandbox(JLM, Date.parse("2026-12-03T12:00:00Z"));
  const entry = { id: "s3", start_at: "2026-12-03T08:00:42Z", end_at: "2026-12-03T09:12:07Z", notes: null };
  s.run("openManual")(entry);
  s.manual.end_at.value = "2026-12-03T11:30"; // 09:30 UTC
  await s.saveManual();
  assert.equal(s.calls[0].body.start_at, entry.start_at);
  assert.equal(s.calls[0].body.end_at, "2026-12-03T09:30:00.000Z");
});

tzTest("Edit of a sleep in the second pass of a repeated hour, saved unchanged, stays put", async () => {
  // 01:30 on 25 Oct 2026 in Jerusalem happens at 22:30 UTC (+03:00) and again at 23:30 UTC
  // (+02:00). Re-reading the picker would pick the first; the stored times are kept instead.
  const s = sandbox(JLM, Date.parse("2026-10-26T12:00:00Z"));
  const entry = { id: "s4", start_at: "2026-10-24T23:30:00Z", end_at: "2026-10-24T23:50:00Z", notes: null };
  s.run("openManual")(entry);
  assert.equal(s.manual.start_at.value, "2026-10-25T01:30");
  assert.equal(s.manual.end_at.value, "2026-10-25T01:50");
  await s.saveManual();
  assert.equal(s.calls[0].body.start_at, entry.start_at);
  assert.equal(s.calls[0].body.end_at, entry.end_at);
});

tzTest('an engine that prints midnight as "24" still fills the picker with 00:xx', () => {
  const s = sandbox(JLM, Date.parse("2026-12-03T12:00:00Z"));
  // Wrap Intl.DateTimeFormat so hour "00" comes out as "24", like the old hour12:false bug.
  s.run(`Intl = Object.assign(Object.create(Intl), { DateTimeFormat: class extends Intl.DateTimeFormat {
    formatToParts(d) { return super.formatToParts(d).map((p) => (p.type === "hour" && p.value === "00" ? { ...p, value: "24" } : p)); }
  } }); zonedInput.formats = new Map();`);
  assert.equal(s.run("toBabyInput")("2026-12-02T22:15:00Z"), "2026-12-03T00:15"); // 00:15 in Jerusalem
  assert.equal(s.run("fromBabyInput")("2026-12-03T00:15"), Date.parse("2026-12-02T22:15:00Z"));
});

// ---------- the "when" sheet saved untouched keeps its prefill's real instant (#120) ----------
// The night the clocks go back, 01:00-01:59 happens twice. Re-reading an untouched picker
// gives the first pass, so in the second pass Save moved an untouched start an hour back, and
// "Earlier…" refused its own prefill as "before the last wake-up". An untouched picker now
// means the instant it was filled with; a time typed by hand is still read as the first pass.
// Jerusalem, 25 Oct 2026: 01:xx is 22:xxZ (first pass, +03:00) and again 23:xxZ (+02:00).
// New York, 1 Nov 2026: 01:xx is 05:xxZ (first pass, -04:00) and again 06:xxZ (-05:00).

for (const [babyTz, startIso, nowIso, shown] of [
  [JLM, "2026-10-24T23:30:00Z", "2026-10-24T23:50:00Z", "2026-10-25T01:30"],
  [NYC, "2026-11-01T06:30:00Z", "2026-11-01T06:50:00Z", "2026-11-01T01:30"],
]) {
  tzTest(`Edit start time saved untouched in the second pass keeps the start (${babyTz}, #120)`, async () => {
    const s = sandbox(babyTz, Date.parse(nowIso));
    const sleep = { id: "s1", start_at: startIso, end_at: null };
    s.status.is_sleeping = true; s.status.current = sleep;
    await s.run("openWhen")(sleep);
    assert.equal(s.whenForm.at.value, shown);
    await s.submitWhen();
    assert.equal(s.$("when-error").textContent, "");
    assert.equal(s.calls.at(-1).method, "PATCH");
    assert.equal(s.calls.at(-1).body.start_at, startIso); // the stored text, never an hour earlier
  });
}

tzTest("Edit start time typed by hand in the repeated hour is still read as the first pass (#120)", async () => {
  const s = sandbox(JLM, Date.parse("2026-10-24T23:50:00Z"));
  const sleep = { id: "s1", start_at: "2026-10-24T23:30:00Z", end_at: null };
  s.status.is_sleeping = true; s.status.current = sleep;
  await s.run("openWhen")(sleep);
  s.whenForm.at.value = "2026-10-25T01:20";
  await s.submitWhen();
  assert.equal(s.calls.at(-1).body.start_at, "2026-10-24T22:20:00.000Z"); // documented choice
});

tzTest("Edit start time saved untouched on an ordinary night keeps the stored seconds (#120)", async () => {
  const s = sandbox(NYC, Date.parse("2026-12-03T20:00:00Z"));
  const sleep = { id: "s9", start_at: "2026-12-03T19:12:42Z", end_at: null };
  s.status.is_sleeping = true; s.status.current = sleep;
  await s.run("openWhen")(sleep);
  await s.submitWhen();
  assert.equal(s.calls.at(-1).body.start_at, sleep.start_at);
});

tzTest('"Fell asleep earlier…" saved untouched in the second pass sends one minute before it opened (#120)', async () => {
  const s = sandbox(JLM, Date.parse("2026-10-24T23:40:30Z")); // 01:40, second pass
  s.status.last_woke_at = "2026-10-24T23:20:00Z"; // "Awake since 01:20", second pass
  await s.run("openWhen")();
  assert.equal(s.whenForm.at.value, "2026-10-25T01:39");
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "");
  assert.deepEqual(s.calls.at(-1), { url: "logStartOrStop", method: "POST", body: { at: "2026-10-24T23:39:30.000Z" } });
});

tzTest('"Fell asleep earlier…" untouched, last wake-up in the first pass, now in the second (#120)', async () => {
  const s = sandbox(JLM, Date.parse("2026-10-24T23:10:00Z")); // 01:10, second pass
  s.status.last_woke_at = "2026-10-24T22:50:00Z"; // 01:50, first pass
  await s.run("openWhen")();
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "");
  assert.equal(s.calls.at(-1).body.at, "2026-10-24T23:09:00.000Z");
});

tzTest('"Woke up earlier…" saved untouched in the second pass is accepted (#120)', async () => {
  const s = sandbox(JLM, Date.parse("2026-10-24T23:40:00Z")); // 01:40, second pass
  s.status.is_sleeping = true; s.status.current = { id: "s1", start_at: "2026-10-24T23:20:00Z", end_at: null };
  await s.run("openWhen")();
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "");
  assert.equal(s.calls.at(-1).body.at, "2026-10-24T23:39:00.000Z");
});

tzTest('"Was this right?" saved untouched in the second pass answers "right" (#120)', async () => {
  const s = sandbox(JLM, Date.parse("2026-10-24T23:50:00Z"));
  const sleep = { id: "s1", baby_id: "baby-a", start_at: "2026-10-24T20:00:00Z", end_at: "2026-10-24T23:30:00Z", duration_minutes: 210 };
  s.run("openReview")({ kind: "review_auto_stop", gap_key: "s1", night: true, can_still_asleep: false, sleep });
  assert.equal(s.whenForm.at.value, "2026-10-25T01:30");
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "");
  assert.deepEqual(JSON.parse(JSON.stringify(s.calls.at(-1).body)), { sleep_id: "s1", answer: "right" });
});

tzTest('"Fell asleep earlier…" untouched, woken up within the prefill\'s minute: the exact wake-up (#120)', async () => {
  // Opened at 12:00:30 the prefill is 11:59:30, before a wake-up at 11:59:50 in the same
  // minute: as for a picked 11:59, that minute means "right when the baby woke".
  const s = sandbox(JLM, Date.parse("2026-12-03T12:00:30Z"));
  s.status.last_woke_at = "2026-12-03T11:59:50Z";
  await s.run("openWhen")();
  await s.submitWhen();
  assert.equal(s.$("when-error").textContent, "");
  assert.equal(s.calls.at(-1).body.at, "2026-12-03T11:59:50.000Z");
});

tzTest('"Fell asleep earlier…" untouched, prefill after a wake-up in its own minute: the exact wake-up', async () => {
  // Like picking the wake-up's minute (e2e check 23): no gap of a few seconds after it.
  const s = sandbox(JLM, Date.parse("2026-12-03T12:01:17.300Z")); // prefill 12:00:17.300
  s.status.last_woke_at = "2026-12-03T12:00:17.200Z";
  await s.run("openWhen")();
  await s.submitWhen();
  assert.equal(s.calls.at(-1).body.at, "2026-12-03T12:00:17.200Z");
});

tzTest("Edit start time untouched, start in the last wake-up's minute: the start isn't moved", async () => {
  const s = sandbox(JLM, Date.parse("2026-12-03T12:30:00Z"));
  const sleep = { id: "s5", start_at: "2026-12-03T12:00:40Z", end_at: null };
  s.status.is_sleeping = true; s.status.current = sleep; s.status.last_woke_at = "2026-12-03T12:00:10Z";
  await s.run("openWhen")(sleep);
  await s.submitWhen();
  assert.equal(s.calls.at(-1).body.start_at, sleep.start_at);
});
