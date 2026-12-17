// Upload a file of sleeps (#38, slice 2), run in node with the real functions from app.js, a fake
// page and a fake server.
//
// It checks:
//   - picking a file sends it as multipart (field "file") for a preview (dry_run=true), and the
//     import screen shows each line: its line number, status, the sleep on the baby's clock (or
//     the cells as written), problems with the file's column name, the long-sleep warning;
//   - an overlap names the other line by the file's own line number;
//   - "Import N sleeps" shows only when the preview has no problem and something to add; after
//     saving, the summary and "View log";
//   - a whole-file problem (too many rows, unreadable) is shown in the app's words;
//   - if the log changed between the preview and the save (422 with lines), the new preview is
//     shown with a message; a second tap while saving sends once; an answer for an older pick
//     is dropped;
//   - the real apiFetch sends a FormData body as it is, without a JSON Content-Type.
// Run by tests/test_import_screen.py (skipped where node is missing): node --test <this file>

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
/** The "helpers" block of app.js: formatters, escapeHtml, show(), busy(). */
function helpers() {
  const start = APP_JS.indexOf("// ---------------- helpers");
  const end = APP_JS.indexOf("// ---------------- sign-in session");
  assert.ok(start >= 0 && end > start, "helpers block not found in app.js");
  return APP_JS.slice(start, end);
}

const CODE = [
  helpers(),
  "toast = () => {};",
  "let upload = null;",
  'let bulkFrom = "main";', // where Add several's ✕ goes (#314); onImportFile notes it
  ...["BULK_PROBLEM_KEYS", "IMPORT_FILE_KEYS", "IMPORT_COLUMNS", "sleepTags"].map(constDecl),
  ...["noteBulkFrom", "uploadBody", "onImportFile", "previewUpload", "uploadErrorText", "uploadProblemText", "uploadRowHtml",
    "uploadSummary", "renderUpload", "renderUploadButtons", "onImportSave", "bulkSummary", "sleepTagsText"].map(topLevel),
  "globalThis.app = { onImportFile, previewUpload, onImportSave, uploadErrorText, get upload() { return upload; } };",
].join("\n");

const NOW = Date.UTC(2026, 11, 7, 12, 0); // a fixed, synthetic moment

/** A fake page. `answer(url, body)` plays the server: return a value, or throw like apiFetch. */
function sandbox({ answer } = {}) {
  class FakeDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(NOW); }
    static now() { return NOW; }
  }
  const els = {};
  const $ = (id) => (els[id] ||= { id, hidden: false, disabled: false, textContent: "", innerHTML: "", value: "x", click() { this.clicked = (this.clicked || 0) + 1; } });
  const calls = [];
  const fmt = (k, v = {}) => [k, ...Object.entries(v).map(([a, b]) => `${a}=${b}`)].join(":");
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    $, t: fmt, tn: (k, n, v) => fmt(n === 1 ? `${k}.one` : k, v), lang: () => "en", locale: () => "en-GB",
    fmtNum: (x) => x.toLocaleString("en-GB", { maximumFractionDigits: 1 }),
    state: { baby: { id: "baby-a", name: "Mia", timezone: "Asia/Jerusalem" } },
    VIEWS: ["bulk", "import"], window: { scrollTo() {} },
    TABS: {}, document: { body: { classList: { toggle() {} } } }, // no tab bar on these screens (#309)
    stopOfflineRetry() {}, stopLoadingNotice() {}, stopTimer() {}, stopStatusRetry() {}, cancelTap() {}, clearInterval() {},
    babyPath: (p) => `/api/babies/baby-a${p}`,
    api: async (url, opts = {}) => { calls.push({ url, method: opts.method, body: opts.body }); return answer(url, opts.body); },
    FormData, Blob, File, Date: FakeDate, Math, Number, Promise, Intl, Map, String, JSON, Array, Object,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { app: ctx.app, $, calls };
}

const file = (name = "sleeps.csv") => new File(["Fell asleep,Woke up\n"], name, { type: "text/csv" });
/** A line of the server's answer (SleepImportRow), with sensible defaults. */
function line(n, extra = {}) {
  return {
    line: n, start_at: "2026-12-01T18:00:00Z", end_at: "2026-12-02T04:30:00Z", start_text: "2026-12-01 20:00",
    end_text: "2026-12-02 06:30", notes: null, fell_asleep_where: null, fell_asleep_how: null,
    status: "new", problems: [], long: false, sleep_id: null, ...extra,
  };
}
const preview = (rows, extra = {}) => ({
  saved: false,
  added: rows.filter((r) => r.status === "new").length,
  skipped: rows.filter((r) => r.status === "duplicate").length,
  problems: rows.filter((r) => r.status === "problem").length,
  rows,
  ...extra,
});
const apiError = (status, detail) => Object.assign(new Error("server text"), { status, detail });

test("picking a file sends it as multipart for a preview, then shows each line", async () => {
  const rows = [
    line(2, { notes: "grandma's", fell_asleep_where: "crib" }),
    line(3, { status: "duplicate" }),
  ];
  const s = sandbox({ answer: () => preview(rows) });
  const input = { files: [file()], value: "C:\\fakepath\\sleeps.csv" };
  s.app.onImportFile({ target: input });
  await new Promise((r) => setImmediate(r));
  assert.equal(input.value, ""); // the same file can be picked again
  assert.equal(s.calls.length, 1);
  assert.equal(s.calls[0].url, "/api/babies/baby-a/sleep/import?dry_run=true");
  assert.equal(s.calls[0].method, "POST");
  assert.ok(s.calls[0].body instanceof FormData);
  assert.equal(s.calls[0].body.get("file").name, "sleeps.csv");

  assert.equal(s.$("view-import").hidden, false);
  assert.equal(s.$("view-bulk").hidden, true);
  const html = s.$("import-rows").innerHTML;
  assert.match(html, /import\.line:n=2/);
  assert.match(html, /import\.status\.new/);
  assert.match(html, /bulk\.status\.duplicate/);
  // On the baby's clock: 18:00 UTC is 20:00 in Jerusalem; 10h 30m asleep.
  assert.match(html, /20:00 – 06:30/);
  assert.match(html, /grandma&#39;s · tags\.where\.crib/);
  assert.equal(s.$("import-summary").textContent, "import.willAdd.one:n=1 · import.duplicates.one:n=1");
  assert.equal(s.$("import-error").textContent, "");
  assert.equal(s.$("import-save").hidden, false);
  assert.equal(s.$("import-save").textContent, "import.save.one:n=1");
  assert.equal(s.$("import-done").hidden, true);
});

test("problems name the file's column; an overlap names the other line; nothing can be imported", async () => {
  const rows = [
    line(2, { status: "problem", problems: [{ loc: ["file", "rows", 0, "start_at"], type: "overlaps_row", msg: "x", ctx: { other_row: 1 } }] }),
    line(5, { status: "problem", problems: [{ loc: ["file", "rows", 1, "start_at"], type: "overlaps_row", msg: "x", ctx: { other_row: 0 } }] }),
    line(6, { status: "problem", start_at: null, start_text: "06/12/2026 20:00",
      problems: [{ loc: ["file", "rows", 2, "start_at"], type: "bad_time", msg: "Not a date and time", ctx: null }] }),
    line(7, { status: "problem", problems: [{ loc: ["file", "rows", 3, "fell_asleep_how"], type: "bad_tag", msg: "x", ctx: null }] }),
  ];
  const s = sandbox({ answer: () => preview(rows) });
  await s.app.previewUpload(file());
  const html = s.$("import-rows").innerHTML;
  assert.match(html, /import\.err\.overlapsLine:n=5/);
  assert.match(html, /import\.err\.overlapsLine:n=2/);
  assert.match(html, /Fell asleep: import\.err\.badTime/);
  assert.match(html, /06\/12\/2026 20:00 – 2026-12-02 06:30/); // the cells as written
  assert.match(html, /Fell asleep how: import\.err\.badTag/);
  assert.equal((html.match(/has-problem/g) || []).length, 4);
  assert.equal(s.$("import-error").textContent, "import.err.fixFile");
  assert.equal(s.$("import-summary").textContent, "import.willAdd:n=0 · import.problemLines:n=4");
  assert.equal(s.$("import-save").hidden, true);
});

test("a very long sleep is a warning, and can still be imported", async () => {
  const s = sandbox({ answer: () => preview([line(2, { long: true, end_at: "2026-12-02T16:00:00Z" })]) });
  await s.app.previewUpload(file());
  const html = s.$("import-rows").innerHTML;
  assert.match(html, /has-warning/);
  assert.match(html, /bulk\.warn\.long:dur=dur\.hm:h=22:m=00/);
  assert.equal(s.$("import-save").hidden, false);
});

test("only duplicates: nothing new to add, no Import button", async () => {
  const s = sandbox({ answer: () => preview([line(2, { status: "duplicate" }), line(3, { status: "duplicate" })]) });
  await s.app.previewUpload(file());
  assert.equal(s.$("import-summary").textContent, "import.nothingNew:n=2");
  assert.equal(s.$("import-save").hidden, true);
});

test("Import saves the same file, then shows what was saved and View log", async () => {
  const saved = { saved: true, added: 1, skipped: 1, problems: 0, rows: [line(2, { status: "added" }), line(3, { status: "duplicate" })] };
  const s = sandbox({ answer: (url) => (url.includes("dry_run") ? preview([line(2), line(3, { status: "duplicate" })]) : saved) });
  const f = file();
  await s.app.previewUpload(f);
  await s.app.onImportSave();
  assert.equal(s.calls.length, 2);
  assert.equal(s.calls[1].url, "/api/babies/baby-a/sleep/import");
  assert.equal(s.calls[1].body.get("file").name, f.name);
  assert.match(s.$("import-rows").innerHTML, /bulk\.status\.added/);
  assert.equal(s.$("import-summary").textContent, "bulk.added.one:n=1 bulk.skipped.one:n=1");
  assert.equal(s.$("import-save").hidden, true);
  assert.equal(s.$("import-other").hidden, true);
  assert.equal(s.$("import-done").hidden, false);
  // Tapping again does nothing: it was saved.
  await s.app.onImportSave();
  assert.equal(s.calls.length, 2);
});

test("a second tap on Import while saving sends once", async () => {
  let release;
  const s = sandbox({ answer: (url) => (url.includes("dry_run") ? preview([line(2)])
    : new Promise((r) => { release = () => r({ saved: true, added: 1, skipped: 0, problems: 0, rows: [line(2, { status: "added" })] }); })) });
  await s.app.previewUpload(file());
  const first = s.app.onImportSave();
  await s.app.onImportSave();
  release();
  await first;
  assert.equal(s.calls.filter((c) => !c.url.includes("dry_run")).length, 1);
});

test("if the log changed since the preview, the new preview is shown with a message", async () => {
  let n = 0;
  const changed = [line(2, { status: "problem", problems: [{ loc: ["file", "rows", 0, "start_at"], type: "overlaps_existing", msg: "x", ctx: null }] })];
  const s = sandbox({ answer: (url) => {
    if (!url.includes("dry_run")) throw apiError(422, [{ loc: ["file", "rows", 0, "start_at"], type: "overlaps_existing", msg: "x" }]);
    return n++ === 0 ? preview([line(2)]) : preview(changed);
  } });
  await s.app.previewUpload(file());
  await s.app.onImportSave();
  assert.equal(s.calls.length, 3); // preview, save (refused), preview again
  assert.match(s.$("import-rows").innerHTML, /bulk\.err\.overlapsLog/);
  assert.equal(s.$("import-error").textContent, "import.err.changed");
  assert.equal(s.$("import-save").hidden, true);
});

test("a whole-file problem is shown in the app's words; other errors as they come", async () => {
  const tooMany = apiError(422, [{ loc: ["file"], type: "too_many_rows", msg: "x", ctx: { max: 200, rows: 250 } }]);
  let s = sandbox({ answer: () => { throw tooMany; } });
  await s.app.previewUpload(file());
  assert.equal(s.$("import-error").textContent, "import.err.tooManyRows:max=200:rows=250");
  // The thousands get the reader's separator.
  s = sandbox({ answer: () => { throw apiError(422, [{ loc: ["file"], type: "too_many_rows", msg: "x", ctx: { max: 2000, rows: 2001 } }]); } });
  await s.app.previewUpload(file());
  assert.equal(s.$("import-error").textContent, "import.err.tooManyRows:max=2,000:rows=2,001");
  assert.equal(s.$("import-summary").textContent, "");
  assert.equal(s.$("import-save").hidden, true);

  s = sandbox({ answer: () => { throw apiError(0, undefined); } });
  await s.app.previewUpload(file());
  assert.equal(s.$("import-error").textContent, "server text");
});

test("an answer for a file picked before is dropped", async () => {
  const pending = [];
  const s = sandbox({ answer: () => new Promise((r) => pending.push(r)) });
  const first = s.app.previewUpload(file("old.csv"));
  const second = s.app.previewUpload(file("new.csv"));
  pending[1](preview([line(9)]));
  await second;
  pending[0](preview([line(2), line(3)]));
  await first;
  assert.match(s.$("import-rows").innerHTML, /import\.line:n=9/);
  assert.doesNotMatch(s.$("import-rows").innerHTML, /import\.line:n=2/);
  assert.equal(s.app.upload.file.name, "new.csv");
});

// ---- the real apiFetch: a file goes as it is ----
test("apiFetch sends a FormData body as it is, with no JSON Content-Type", async () => {
  const code = [
    topLevel("apiFetch"),
    /^class ApiError[\s\S]*?^\}/m.exec(APP_JS)[0],
    "globalThis.run = { apiFetch };",
  ].join("\n");
  const sent = [];
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    t: (k) => k, state: { sb: null }, FormData,
    token: async () => "synthetic-token", beforeDeadline: (p) => p, noAnswer: () => new Error("no answer"),
    withTimeLimit: () => { throw new Error("not used"); }, refreshFailure: () => null,
    fetch: async (url, init) => { sent.push(init); return { status: 200, ok: true }; }, JSON, Array, Error, Promise,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(code, ctx);
  const form = new FormData();
  form.append("file", file());
  await ctx.run.apiFetch("/api/x", { method: "POST", body: form });
  assert.equal(sent[0].body, form);
  assert.equal(sent[0].headers["Content-Type"], undefined);
  assert.equal(sent[0].headers.Authorization, "Bearer synthetic-token");
  // JSON bodies are unchanged.
  await ctx.run.apiFetch("/api/x", { method: "POST", body: { a: 1 } });
  assert.equal(sent[1].body, '{"a":1}');
  assert.equal(sent[1].headers["Content-Type"], "application/json");
});
