// The file name a download is saved under (#61), run in node with the real downloadName()
// from app.js.
//
// The server sends a name outside ASCII (a Hebrew baby name) in `filename*=UTF-8''…`
// (RFC 6266 / RFC 5987) next to an ASCII `filename="…"` fallback. The phone should save the
// file under the real name: `filename*` (decoded) first, then `filename`, then the fallback
// the caller passes when the header is missing or can't be read.
// Run by tests/test_download_name_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` in app.js: up to the first `}` at the start of a line. */
function topLevel(name) {
  const start = new RegExp(`^function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}

const sandbox = {};
vm.createContext(sandbox);
vm.runInContext(`${topLevel("downloadName")}; this.downloadName = downloadName;`, sandbox);
const { downloadName } = sandbox;

const HEBREW = "נועה-sleep-log-2026-12-06.xlsx";
const ENCODED = "%D7%A0%D7%95%D7%A2%D7%94-sleep-log-2026-12-06.xlsx";

test("filename* (decoded) wins over the ASCII filename", () => {
  const h = `attachment; filename="sleep-log-2026-12-06.xlsx"; filename*=UTF-8''${ENCODED}`;
  assert.equal(downloadName(h, "sleep-log.xlsx"), HEBREW);
});

test("filename* first in the header works too, and the charset is case-insensitive", () => {
  const h = `attachment; filename*=utf-8''${ENCODED}; filename="sleep-log-2026-12-06.xlsx"`;
  assert.equal(downloadName(h, "sleep-log.xlsx"), HEBREW);
});

test("emoji and other scripts decode", () => {
  const name = "Зоя-🌙-sleep-log-2026-12-06.csv";
  const h = `attachment; filename="sleep-log-2026-12-06.csv"; filename*=UTF-8''${encodeURIComponent(name)}`;
  assert.equal(downloadName(h, "sleep-log.csv"), name);
});

test("only filename: used as before", () => {
  assert.equal(downloadName('attachment; filename="Gili-sleep-log-2026-12-06.xlsx"', "x.xlsx"), "Gili-sleep-log-2026-12-06.xlsx");
});

test("a broken filename* falls back to filename", () => {
  const h = `attachment; filename="sleep-log-2026-12-06.xlsx"; filename*=UTF-8''%E0%A4%A`;
  assert.equal(downloadName(h, "sleep-log.xlsx"), "sleep-log-2026-12-06.xlsx");
});

test("no header, or nothing usable in it: the caller's fallback", () => {
  assert.equal(downloadName("", "sleep-log.xlsx"), "sleep-log.xlsx");
  assert.equal(downloadName(null, "sleep-log.csv"), "sleep-log.csv");
  assert.equal(downloadName("attachment", "sleep-log.csv"), "sleep-log.csv");
  assert.equal(downloadName("attachment; filename*=UTF-8''", "sleep-log.csv"), "sleep-log.csv");
});

test("a decoded name with a path in it never names a folder", () => {
  const h = `attachment; filename*=UTF-8''${encodeURIComponent("../../evil.xlsx")}`;
  assert.equal(downloadName(h, "sleep-log.xlsx").includes("/"), false);
});
