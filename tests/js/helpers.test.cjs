// The shared node test helpers in tests/js/helpers.cjs (#129):
//   - topLevel cuts a whole top-level function (async too) up to its closing `}` in column 0,
//     leaving out what comes after it, and doesn't match a name that only starts the same way;
//   - constLine returns a one-line top-level const, and not an indented one;
//   - both fail with "<name> not found in <file>" when the piece is missing;
//   - the app.js versions read the real app.js.
// Run by tests/test_helpers.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");

const { APP_JS, sourceHelpers, topLevel, constLine } = require("./helpers.cjs");

const SOURCE = [
  "const LIMIT = 5;",
  "function addOne(x) {",
  "  if (x > LIMIT) {",
  "    return x;",
  "  }",
  "  return x + 1;",
  "}",
  "function addOneMore(x) {",
  "  return x + 2;",
  "}",
  "async function load() {",
  "  const inner = 1;",
  "  return inner;",
  "}",
  "",
].join("\n");
const fake = sourceHelpers(SOURCE, "fake.js");

test("topLevel returns the whole function, up to the `}` in column 0", () => {
  assert.equal(
    fake.topLevel("addOne"),
    "function addOne(x) {\n  if (x > LIMIT) {\n    return x;\n  }\n  return x + 1;\n}",
  );
});

test("topLevel finds an async function and doesn't confuse names with the same start", () => {
  assert.equal(fake.topLevel("load"), "async function load() {\n  const inner = 1;\n  return inner;\n}");
  assert.equal(fake.topLevel("addOneMore"), "function addOneMore(x) {\n  return x + 2;\n}");
});

test("constLine returns a top-level one-line const, not an indented one", () => {
  assert.equal(fake.constLine("LIMIT"), "const LIMIT = 5;");
  assert.throws(() => fake.constLine("inner"), /const inner not found in fake\.js/);
});

test("a missing piece fails with its name and the file", () => {
  assert.throws(() => fake.topLevel("nope"), /nope not found in fake\.js/);
  assert.throws(() => fake.constLine("NOPE"), /const NOPE not found in fake\.js/);
});

test("the app.js helpers read the real app.js", () => {
  assert.ok(APP_JS.includes("function escapeHtml"));
  assert.match(topLevel("escapeHtml"), /^function escapeHtml\(/);
  assert.match(constLine("MISTAP_MINUTES"), /^const MISTAP_MINUTES = \d+;$/);
  assert.throws(() => topLevel("noSuchFunctionInApp"), /noSuchFunctionInApp not found in app\.js/);
});
