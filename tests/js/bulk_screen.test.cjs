// The "Add several sleeps" screen (#38), run in node with the real functions from app.js, a fake
// page and a fake server.
//
// It checks:
//   - each row's date and times are read on the baby's clock (fromBabyInput, #12), and a wake-up
//     earlier on the clock than the fell-asleep time is the next morning, also on the nights the
//     clocks change (Jerusalem: 27 Mar 2026 forward, 25 Oct 2026 back);
//   - blank rows are not sent, half-typed rows are marked before anything is sent;
//   - the server's per-row problems (422, nothing saved) land under the right row of the screen,
//     even with a blank row in between, and an overlap names the other row by its screen number;
//   - after a save each row shows "added" or "duplicate, skipped", with a summary;
//   - a row longer than 16 h is flagged before sending, and saved when Save all is tapped again;
//   - a second tap on Save all while saving sends nothing; the screen scrolls to the first
//     marked row; removing a row renumbers "Overlaps sleep n" on the others;
//   - the real apiFetch keeps a 422's per-row list on the error (e.detail), which the screen
//     reads;
//   - a batch of duplicates only says "Nothing new to add", never "Added 0 sleeps" (#164);
//   - the "Is this right?" footer is marked as a warning (amber), a real problem isn't (#164);
//   - a row refused as "wake-up before the start" because a typed time is in the spring-forward
//     gap says the time doesn't exist on the baby's clock instead (#164).
// Run by tests/test_bulk_screen.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");

/** Source of a top-level `function name` / `async function name` in app.js. */
function topLevel(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}
/** A top-level `const name = ...;` from app.js (one line, or an object literal up to `};`). */
function constDecl(name) {
  const m = new RegExp(`^const ${name} = (?:\\{[\\s\\S]*?^\\};|.*;)$`, "m").exec(APP_JS);
  assert.ok(m, `const ${name} not found in app.js`);
  return m[0];
}
/** The "helpers" block of app.js: formatters, escapeHtml, the baby-clock picker conversions. */
function helpers() {
  const start = APP_JS.indexOf("// ---------------- helpers");
  const end = APP_JS.indexOf("// ---------------- sign-in session");
  assert.ok(start >= 0 && end > start, "helpers block not found in app.js");
  return APP_JS.slice(start, end);
}

const CODE = [
  helpers(),
  "toast = () => {};",
  "let bulk = null;",
  'let bulkFrom = "main";',
  constDecl("BULK_MAX_ROWS"),
  constDecl("BULK_PROBLEM_KEYS"),
  constDecl("CLOSE_ICON"),
  ...["bulkEmptyRow", "bulkNextDate", "bulkRowIsBlank", "bulkRowTimes", "bulkRowValues", "bulkPayload", "bulkProblemText",
    "bulkProblemLines", "bulkTimesKey", "bulkFlagLongRows", "bulkScrollToFirstMarked",
    "noteBulkFrom", "openBulk", "closeBulk", "renderBulk", "bulkSummary", "onBulkInput", "onBulkAddRow", "onBulkRowsClick", "onSaveBulk"].map(topLevel),
  constDecl("BULK_LONG_MIN"),
  "globalThis.app = { bulkRowTimes, bulkPayload, bulkEmptyRow, bulkProblemLines, noteBulkFrom, openBulk, closeBulk, renderBulk, onSaveBulk, onBulkAddRow, onBulkInput, onBulkRowsClick, get bulk() { return bulk; } };",
].join("\n");

const NOW = Date.UTC(2026, 11, 7, 12, 0); // a fixed, synthetic moment

/** A fake element's classList: the toggle / contains a screen uses. */
function fakeClassList() {
  const names = new Set();
  return {
    toggle(name, on = !names.has(name)) { if (on) names.add(name); else names.delete(name); return on; },
    contains: (name) => names.has(name),
  };
}
/** A fake page. `answer(body)` plays the server: return a value, or throw like apiFetch. */
function sandbox({ timezone = "Asia/Jerusalem", answer = () => ({ added: 0, skipped: 0, rows: [] }) } = {}) {
  class FakeDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(NOW); }
    static now() { return NOW; }
  }
  const els = {};
  const $ = (id) => (els[id] ||= { id, hidden: false, disabled: false, textContent: "", innerHTML: "", lastElementChild: null,
    classList: fakeClassList() });
  const calls = [];
  const fmt = (k, v = {}) => (v.n !== undefined ? `${k}:${v.n}` : v.dur !== undefined ? `${k}:${v.dur}` : k);
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    $, t: fmt, tn: (k, n, v) => fmt(n === 1 ? `${k}.one` : k, v), lang: () => "en", locale: () => "en-GB",
    state: { baby: { id: "baby-a", name: "Mia", timezone } },
    VIEWS: ["main", "bulk"], window: { scrollTo() {} },
    TABS: {}, document: { body: { classList: { toggle() {} } } }, // no tab bar on these screens (#309)
    stopOfflineRetry() {}, stopLoadingNotice() {}, stopTimer() {}, stopStatusRetry() {}, cancelTap() {}, clearInterval() {},
    babyPath: (p) => `/api/babies/baby-a${p}`,
    openMain: () => calls.push({ opened: "main" }), openLog: (o) => calls.push({ opened: "log", keepRange: o?.keepRange }),
    api: async (url, opts = {}) => { calls.push({ url, method: opts.method, body: opts.body }); return answer(opts.body); },
    Date: FakeDate, Math, Number, Promise, Intl, Map, String, JSON, Array, Object,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { app: ctx.app, $, calls };
}
/** Fill the screen's rows: [date, fell asleep, woke up, note]. */
function fill(s, rows) {
  s.app.openBulk();
  s.app.bulk.rows = rows.map(([date, start, end, notes = ""]) => ({ ...s.app.bulkEmptyRow(date), start, end, notes }));
}
const iso = (ms) => new Date(ms).toISOString();
/** A value from the sandbox as plain data of this realm, so deepEqual compares contents. */
const plain = (x) => JSON.parse(JSON.stringify(x));

test("a night is read on the baby's clock and ends the next morning", () => {
  const s = sandbox();
  const { startMs, endMs } = s.app.bulkRowTimes({ date: "2026-12-01", start: "20:00", end: "06:30" });
  assert.equal(iso(startMs), "2026-12-01T18:00:00.000Z"); // Jerusalem winter: UTC+2
  assert.equal(iso(endMs), "2026-12-02T04:30:00.000Z");
});

test("a nap stays on its date; the same time twice stays on the same day", () => {
  const s = sandbox();
  let r = s.app.bulkRowTimes({ date: "2026-12-01", start: "13:00", end: "14:30" });
  assert.equal(r.endMs - r.startMs, 90 * 6e4);
  r = s.app.bulkRowTimes({ date: "2026-12-01", start: "13:00", end: "13:00" });
  assert.equal(r.endMs, r.startMs); // the server says "wake-up must be after the start"
});

test("the spring-forward night is 9 hours, the autumn one 11 (20:00 to 06:00)", () => {
  const s = sandbox();
  const spring = s.app.bulkRowTimes({ date: "2026-03-26", start: "20:00", end: "06:00" });
  assert.equal(iso(spring.startMs), "2026-03-26T18:00:00.000Z");
  assert.equal(iso(spring.endMs), "2026-03-27T03:00:00.000Z"); // 06:00 on the summer clock, UTC+3
  assert.equal((spring.endMs - spring.startMs) / 36e5, 9);
  const autumn = s.app.bulkRowTimes({ date: "2026-10-24", start: "20:00", end: "06:00" });
  assert.equal((autumn.endMs - autumn.startMs) / 36e5, 11);
});

test("the baby's zone counts, not the phone's", () => {
  const s = sandbox({ timezone: "America/New_York" });
  const { startMs } = s.app.bulkRowTimes({ date: "2026-12-01", start: "20:00", end: "06:00" });
  assert.equal(iso(startMs), "2026-12-02T01:00:00.000Z");
});

test("blank rows are skipped, half-typed ones are marked, notes are trimmed", () => {
  const s = sandbox();
  const rows = [
    { ...s.app.bulkEmptyRow("2026-12-01"), start: "20:00", end: "06:00", notes: "  grandma  " },
    s.app.bulkEmptyRow("2026-12-02"),
    { ...s.app.bulkEmptyRow("2026-12-02"), start: "13:00", end: "" },
    { ...s.app.bulkEmptyRow("2026-12-03"), start: "13:00", end: "14:00" },
  ];
  const { body, sent, local } = s.app.bulkPayload(rows);
  assert.deepEqual(plain(sent), [0, 3]);
  assert.equal(body.rows.length, 2);
  assert.equal(body.rows[0].notes, "grandma");
  assert.equal(body.rows[1].notes, null);
  assert.deepEqual(plain([...local.keys()]), [2]);
  assert.equal(local.get(2), "bulk.err.pickTimes");
});

test("a half-typed row is marked and nothing is sent", async () => {
  const s = sandbox();
  fill(s, [["2026-12-01", "20:00", "06:00"], ["2026-12-02", "13:00", ""]]);
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 0);
  assert.deepEqual(plain(s.app.bulkProblemLines(s.app.bulk.rows[1])), ["bulk.err.pickTimes"]);
  assert.equal(s.$("bulk-error").textContent, "bulk.err.fixRows");
});

test("nothing filled in: nothing sent, and the screen says so", async () => {
  const s = sandbox();
  s.app.openBulk();
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 0);
  assert.equal(s.$("bulk-error").textContent, "bulk.err.empty");
});

test("the server's problems land under the right rows, overlaps name the screen row", async () => {
  const detail = [
    { loc: ["body", "rows", 0, "start_at"], type: "overlaps_row", msg: "Overlaps row 2 of this batch", ctx: { other_row: 1 } },
    { loc: ["body", "rows", 1, "start_at"], type: "overlaps_row", msg: "Overlaps row 1 of this batch", ctx: { other_row: 0 } },
    { loc: ["body", "rows", 2, "end_at"], type: "end_in_future", msg: "Wake-up time cannot be in the future", ctx: null },
    { loc: ["body", "rows", 2, "notes"], type: "string_too_long", msg: "String should have at most 2000 characters" },
  ];
  const s = sandbox({ answer: () => { throw Object.assign(new Error("…"), { status: 422, detail }); } });
  // Screen rows 1 and 4 overlap; row 2 is blank, so it isn't sent: request rows 0, 1, 2 are
  // screen rows 0, 2, 3.
  fill(s, [
    ["2026-12-01", "20:00", "06:00"],
    ["2026-12-02", "", ""],
    ["2026-12-01", "23:00", "23:30"],
    ["2026-12-07", "13:00", "14:30"],
  ]);
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].url, "/api/babies/baby-a/sleep/bulk");
  assert.equal(s.calls[0].method, "POST");
  assert.equal(s.calls[0].body.rows.length, 3);
  const problems = plain(s.app.bulk.rows.map((r) => s.app.bulkProblemLines(r)));
  assert.deepEqual(problems, [
    ["bulk.err.overlapsRow:3"],
    [],
    ["bulk.err.overlapsRow:1"],
    ["bulk.err.endFuture", "String should have at most 2000 characters"],
  ]);
  assert.equal(s.$("bulk-error").textContent, "bulk.err.fixRows");
  assert.equal(s.app.bulk.result, null); // nothing saved: the rows stay editable
  assert.match(s.$("bulk-rows").innerHTML, /bulk-problem">bulk.err.overlapsRow:3</);
  assert.equal(s.$("bulk-save").hidden, false);
});

test("any other failure shows its message and keeps the rows", async () => {
  const s = sandbox({ answer: () => { throw Object.assign(new Error("Can't reach the server"), { status: 0 }); } });
  fill(s, [["2026-12-01", "20:00", "06:00"]]);
  await s.app.onSaveBulk();
  assert.equal(s.$("bulk-error").textContent, "Can't reach the server");
  assert.equal(s.app.bulk.rows.length, 1);
  assert.equal(s.app.bulk.result, null);
});

test("after saving, each row says added or duplicate, and blank rows are gone", async () => {
  const answer = { added: 1, skipped: 1, rows: [
    { index: 0, status: "duplicate", sleep_id: "s0" }, { index: 1, status: "added", sleep_id: "s1" }] };
  const s = sandbox({ answer: () => answer });
  fill(s, [["2026-12-01", "20:00", "06:00"], ["2026-12-02", "", ""], ["2026-12-02", "13:00", "14:00"]]);
  await s.app.onSaveBulk();
  assert.deepEqual(plain(s.app.bulk.rows.map((r) => r.status)), ["duplicate", "added"]);
  assert.equal(s.$("bulk-summary").textContent, "bulk.added.one:1 bulk.skipped.one:1");
  assert.equal(s.$("bulk-summary").hidden, false);
  assert.equal(s.$("bulk-save").hidden, true);
  assert.equal(s.$("bulk-done").hidden, false);
  const html = s.$("bulk-rows").innerHTML;
  assert.match(html, /bulk-status duplicate">bulk.status.duplicate</);
  assert.match(html, /<fieldset class="bulk-row" disabled>/);
  // Opening the screen again starts a fresh form.
  s.app.openBulk();
  assert.equal(s.app.bulk.result, null);
  assert.equal(s.app.bulk.rows.length, 1);
});

test("typed rows are kept when the parent steps away and comes back", () => {
  const s = sandbox();
  s.app.openBulk();
  s.app.onBulkInput({ target: { dataset: { i: "0", f: "start" }, value: "20:15" } });
  s.app.openBulk();
  assert.equal(s.app.bulk.rows[0].start, "20:15");
});

test("+ Add row copies the last date and stops at the limit", () => {
  const s = sandbox();
  s.app.openBulk();
  assert.equal(s.app.bulk.rows[0].date, "2026-12-07"); // today on the baby's clock
  s.app.bulk.rows[0].date = "2026-11-20";
  s.app.onBulkAddRow();
  assert.equal(s.app.bulk.rows[1].date, "2026-11-20");
  while (s.app.bulk.rows.length < 200) s.app.onBulkAddRow();
  assert.equal(s.$("bulk-add").disabled, true);
  s.app.onBulkAddRow();
  assert.equal(s.app.bulk.rows.length, 200);
});

test("text typed into a row can't break the page", () => {
  const s = sandbox();
  fill(s, [["2026-12-01", "20:00", "06:00", '"><img src=x onerror=alert(1)>']]);
  s.app.renderBulk();
  const html = s.$("bulk-rows").innerHTML;
  assert.ok(!html.includes("<img"), html);
  assert.match(html, /value="&quot;&gt;&lt;img src=x onerror=alert\(1\)&gt;"/);
});

test("removing a row renumbers the overlaps named on the other rows", async () => {
  const detail = [
    { loc: ["body", "rows", 0, "start_at"], type: "overlaps_row", msg: "", ctx: { other_row: 2 } },
    { loc: ["body", "rows", 2, "start_at"], type: "overlaps_row", msg: "", ctx: { other_row: 0 } },
    { loc: ["body", "rows", 1, "end_at"], type: "end_in_future", msg: "", ctx: null },
  ];
  const s = sandbox({ answer: () => { throw Object.assign(new Error("…"), { status: 422, detail }); } });
  fill(s, [["2026-12-01", "20:00", "06:00"], ["2026-12-07", "13:00", "14:30"], ["2026-12-01", "23:00", "23:30"]]);
  await s.app.onSaveBulk();
  assert.deepEqual(plain(s.app.bulkProblemLines(s.app.bulk.rows[0])), ["bulk.err.overlapsRow:3"]);
  // Remove the middle row: the third row is now sleep 2.
  s.app.onBulkRowsClick({ target: { closest: () => ({ dataset: { remove: "1" } }) } });
  assert.equal(s.app.bulk.rows.length, 2);
  assert.deepEqual(plain(s.app.bulk.rows.map((r) => s.app.bulkProblemLines(r))),
    [["bulk.err.overlapsRow:2"], ["bulk.err.overlapsRow:1"]]);
  assert.match(s.$("bulk-rows").innerHTML, /bulk.err.overlapsRow:2/);
  assert.doesNotMatch(s.$("bulk-rows").innerHTML, /bulk.err.overlapsRow:3/);
  // Remove one of the pair: the other one no longer overlaps anything on the screen.
  s.app.onBulkRowsClick({ target: { closest: () => ({ dataset: { remove: "1" } }) } });
  assert.deepEqual(plain(s.app.bulkProblemLines(s.app.bulk.rows[0])), []);
});

test("the screen scrolls to the first marked row", async () => {
  const detail = [{ loc: ["body", "rows", 1, "start_at"], type: "overlaps_existing", msg: "", ctx: null }];
  const s = sandbox({ answer: () => { throw Object.assign(new Error("…"), { status: 422, detail }); } });
  const scrolled = [];
  s.$("bulk-rows").querySelector = (sel) => ({ sel, scrollIntoView: (o) => scrolled.push([sel, o.block]) });
  fill(s, [["2026-12-01", "20:00", "06:00"], ["2026-12-02", "13:00", "14:00"]]);
  await s.app.onSaveBulk();
  assert.deepEqual(plain(scrolled), [[".has-problem, .has-warning", "center"]]);
});

test("a second tap on Save all while saving sends nothing", async () => {
  let finish;
  const s = sandbox({ answer: () => new Promise((resolve) => { finish = resolve; }) });
  fill(s, [["2026-12-01", "20:00", "06:00"]]);
  const first = s.app.onSaveBulk();
  assert.equal(s.$("bulk-save").disabled, true); // the button is off while the request runs
  await s.app.onSaveBulk(); // a double tap that got through anyway
  assert.equal(s.calls.length, 1);
  finish({ added: 1, skipped: 0, rows: [{ index: 0, status: "added", sleep_id: "s0" }] });
  await first;
  assert.equal(s.$("bulk-save").disabled, false);
  assert.equal(s.app.bulk.result.added, 1);
});

test("a sleep longer than 16 hours is flagged first, then saved when Save all is tapped again", async () => {
  const s = sandbox({ answer: (body) => ({ added: body.rows.length, skipped: 0,
    rows: body.rows.map((_, i) => ({ index: i, status: "added", sleep_id: `s${i}` })) }) });
  // 14:30 -> 14:15 was meant as 15:15: read as the next day, 23 h 45 min.
  fill(s, [["2026-12-01", "20:00", "06:00"], ["2026-12-02", "14:30", "14:15"]]);
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 0);
  assert.equal(s.app.bulk.rows[0].warning, null); // a 10 h night is fine
  assert.equal(s.app.bulk.rows[1].warning, "bulk.warn.long:dur.hm");
  assert.equal(s.$("bulk-error").textContent, "bulk.err.checkLong");
  // A question, not an error: the footer is amber like the row (#164).
  assert.equal(s.$("bulk-error").classList.contains("is-warning"), true);
  assert.match(s.$("bulk-rows").innerHTML, /bulk-warning">bulk.warn.long:dur.hm</);
  // Changing the times asks again if the row is still long.
  s.app.onBulkInput({ target: { dataset: { i: "1", f: "end" }, value: "14:00" } });
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 0);
  // Tapping Save all again without changing it: it is what the parent meant, so it is sent.
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].body.rows.length, 2);
  assert.equal(s.app.bulk.result.added, 2);
});

test("exactly 16 hours is not flagged", async () => {
  const s = sandbox();
  fill(s, [["2026-12-01", "14:00", "06:00"]]);
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 1);
});

// ---- the real apiFetch: a 422 keeps its per-row list (what onSaveBulk reads) ----
function apiSandbox(answer) {
  const code = [
    topLevel("apiFetch"),
    /^class ApiError[\s\S]*?^\}/m.exec(APP_JS)[0],
    "globalThis.run = { apiFetch, ApiError };",
  ].join("\n");
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    t: (k) => k, state: { sb: null },
    token: async () => "synthetic-token", beforeDeadline: (p) => p, noAnswer: () => new Error("no answer"),
    withTimeLimit: () => { throw new Error("not used"); }, refreshFailure: () => null,
    fetch: async () => answer, JSON, Array, Error, Promise,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  return ctx.run;
}
const response = (status, body) => ({ status, ok: status < 400, statusText: "Unprocessable", json: async () => body });

test("apiFetch: a 422 with a list keeps the list in e.detail and joins the messages", async () => {
  const detail = [
    { loc: ["body", "rows", 0, "start_at"], type: "overlaps_row", msg: "Overlaps row 2 of this batch", ctx: { other_row: 1 } },
    { loc: ["body", "rows", 1, "end_at"], type: "end_in_future", msg: "Wake-up time cannot be in the future", ctx: null },
  ];
  const { apiFetch } = apiSandbox(response(422, { detail }));
  const e = await apiFetch("/api/babies/b/sleep/bulk", { method: "POST", body: { rows: [] } }).then(() => null, (x) => x);
  assert.ok(e, "apiFetch should throw");
  assert.equal(e.status, 422);
  assert.deepEqual(plain(e.detail), detail);
  assert.equal(e.message, "Overlaps row 2 of this batch; Wake-up time cannot be in the future");
});

test("apiFetch: a time before 2000 is said once, in the app's own words (#156)", async () => {
  const msg = "a sleep time must be in the year 2000 or later";
  const detail = [
    { loc: ["body", "start_at"], type: "too_early", msg, ctx: { year: 2000 } },
    { loc: ["body", "end_at"], type: "too_early", msg, ctx: { year: 2000 } },
  ];
  const { apiFetch } = apiSandbox(response(422, { detail }));
  const e = await apiFetch("/api/babies/b/sleep", { method: "POST", body: {} }).then(() => null, (x) => x);
  assert.equal(e.message, "when.err.tooEarly"); // t() is the identity here: the locale key
});

test("bulkProblemLines: the same text twice on a row is shown once (#156)", () => {
  const s = sandbox();
  s.app.openBulk();
  const row = s.app.bulk.rows[0];
  row.problems = [{ text: "when.err.tooEarly" }, { text: "when.err.tooEarly" }, { text: "other" }];
  assert.deepEqual(plain(s.app.bulkProblemLines(row)), ["when.err.tooEarly", "other"]);
});

test("apiFetch: an error with a text detail has no e.detail", async () => {
  const { apiFetch } = apiSandbox(response(403, { detail: "Only parents can do this" }));
  const e = await apiFetch("/api/x", { method: "POST", body: {} }).then(() => null, (x) => x);
  assert.equal(e.status, 403);
  assert.equal(e.message, "Only parents can do this");
  assert.equal(e.detail, undefined);
});

test("Back and Cancel go to the screen that opened Add several (#314)", () => {
  // From Today (the add sheet's "Add several…"): back to Today.
  const s = sandbox();
  s.$("view-main").hidden = false; s.$("view-log").hidden = true;
  s.app.openBulk();
  s.app.closeBulk();
  assert.deepEqual(plain(s.calls.filter((c) => c.opened)), [{ opened: "main" }]);
  // From the log (#313's "more" menu): back to the log, on the week it showed.
  const l = sandbox();
  l.$("view-main").hidden = true; l.$("view-log").hidden = false;
  l.app.openBulk();
  // "Add more" after a save opens the screen again from itself: still back to the log.
  l.$("view-log").hidden = true; l.$("view-bulk").hidden = false;
  l.app.openBulk();
  l.app.closeBulk();
  assert.deepEqual(plain(l.calls.filter((c) => c.opened)), [{ opened: "log", keepRange: true }]);
});

test("the log's Upload, then Back from the preview: ✕ still goes to the log (#314 review)", () => {
  const s = sandbox();
  // Add several was last opened from Today...
  s.$("view-main").hidden = false; s.$("view-log").hidden = true;
  s.app.openBulk();
  // ...then the log's menu "Upload a file" picks a file while the log shows (onImportFile).
  s.$("view-bulk").hidden = true; s.$("view-log").hidden = false;
  s.app.noteBulkFrom();
  // The preview's Back opens Add several from the import screen.
  s.$("view-log").hidden = true; s.$("view-import").hidden = false;
  s.app.openBulk();
  s.app.closeBulk();
  assert.deepEqual(plain(s.calls.filter((c) => c.opened)).at(-1), { opened: "log", keepRange: true });
});

test("after a save, Cancel goes: only Add more and View log stay (#314 review)", async () => {
  const s = sandbox({ answer: () => ({ added: 1, skipped: 0, rows: [{ index: 0, status: "added" }] }) });
  fill(s, [["2026-12-01", "13:00", "14:00"]]);
  s.app.renderBulk();
  assert.equal(s.$("bulk-cancel").hidden, false);
  await s.app.onSaveBulk();
  assert.equal(s.$("bulk-cancel").hidden, true);
  assert.equal(s.$("bulk-more").hidden, false);
  assert.equal(s.$("bulk-done").hidden, false);
});

// ---- #164: the summary for duplicates only, the footer's colour, a time in the spring gap ----

/** Save `rows` against a server that answers `added` new and `skipped` duplicates. */
async function savedSummary(added, skipped) {
  const rows = [...Array(added).fill("added"), ...Array(skipped).fill("duplicate")]
    .map((status, index) => ({ index, status, sleep_id: `s${index}` }));
  const s = sandbox({ answer: () => ({ added, skipped, rows }) });
  fill(s, rows.map((_, i) => [`2026-12-0${i + 1}`, "13:00", "14:00"]));
  await s.app.onSaveBulk();
  return s.$("bulk-summary").textContent;
}

test("duplicates only: 'Nothing new to add', never 'Added 0 sleeps' (#164)", async () => {
  assert.equal(await savedSummary(0, 1), "bulk.nothingNew.one:1");
  assert.equal(await savedSummary(0, 3), "bulk.nothingNew:3");
});

test("with something added the summary is as before (#164)", async () => {
  assert.equal(await savedSummary(2, 1), "bulk.added:2 bulk.skipped.one:1");
  assert.equal(await savedSummary(2, 0), "bulk.added:2");
});

test("a real problem in the footer stays red, after a warning too (#164)", async () => {
  const s = sandbox({ answer: () => { throw Object.assign(new Error("Can't reach the server"), { status: 0 }); } });
  fill(s, [["2026-12-02", "14:30", "14:15"]]);
  await s.app.onSaveBulk(); // the long-sleep question: amber
  assert.equal(s.$("bulk-error").classList.contains("is-warning"), true);
  await s.app.onSaveBulk(); // confirmed and sent; the server can't be reached: red
  assert.equal(s.$("bulk-error").textContent, "Can't reach the server");
  assert.equal(s.$("bulk-error").classList.contains("is-warning"), false);
  s.app.bulk.rows[0].end = "";
  await s.app.onSaveBulk(); // a half-typed row: "Fix the marked rows", red
  assert.equal(s.$("bulk-error").textContent, "bulk.err.fixRows");
  assert.equal(s.$("bulk-error").classList.contains("is-warning"), false);
});

/** The server's answer to a row whose wake-up isn't after its start (request row `i`). */
const endBeforeStart = (i) => ({ loc: ["body", "rows", i, "end_at"], type: "end_before_start",
  msg: "Wake-up time must be after the sleep start", ctx: null });

test("a typed time in the spring gap: 'doesn't exist on the baby's clock', not 'after the start' (#164)", async () => {
  // Jerusalem, 27 Mar 2026: 02:00 -> 03:00. 02:30 moves forward to 03:30, after the 03:15 wake-up.
  const s = sandbox({ answer: () => { throw Object.assign(new Error("…"), { status: 422, detail: [endBeforeStart(1)] }); } });
  fill(s, [["2026-12-01", "13:00", "14:00"], ["2026-03-27", "02:30", "03:15"]]);
  await s.app.onSaveBulk();
  assert.deepEqual(plain(s.app.bulk.rows.map((r) => s.app.bulkProblemLines(r))), [[], ["import.err.clockGap"]]);
  assert.equal(s.$("bulk-error").textContent, "bulk.err.fixRows");
});

test("the same refusal with real times keeps 'The wake-up must be after the sleep started' (#164)", async () => {
  const s = sandbox({ answer: () => { throw Object.assign(new Error("…"), { status: 422, detail: [endBeforeStart(0)] }); } });
  fill(s, [["2026-12-01", "13:00", "13:00"]]);
  await s.app.onSaveBulk();
  assert.deepEqual(plain(s.app.bulkProblemLines(s.app.bulk.rows[0])), ["bulk.err.endBeforeStart"]);
});

test("a gap time that still gives a valid sleep moves forward and is sent (#164)", async () => {
  const s = sandbox({ answer: () => ({ added: 1, skipped: 0, rows: [{ index: 0, status: "added", sleep_id: "s0" }] }) });
  fill(s, [["2026-03-27", "02:30", "04:00"]]);
  await s.app.onSaveBulk();
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].body.rows[0].start_at, "2026-03-27T00:30:00.000Z"); // 03:30 summer time
  assert.equal(s.app.bulk.result.added, 1);
});
