// Small helpers shared by the node tests in tests/js (#129). They used to be copied into each
// test file; the copies were word for word the same, so they live here once.
//
// The node tests run the real functions from app.js in a sandbox. To do that they cut a piece
// of app.js's source text out by name:
//   - topLevel("name"): a top-level `function name` / `async function name`, from its first
//     line to the first `}` at the start of a line (app.js's layout: a top-level function ends
//     with a `}` in column 0);
//   - constLine("name"): a one-line top-level `const name = ...;`.
// Both fail the test with "<name> not found in app.js" when the piece is missing, so a renamed
// function shows up as a clear failure instead of a confusing error in the sandbox.
//
// Use: const { topLevel, constLine } = require("./helpers.cjs");
// Tested by tests/js/helpers.test.cjs.

"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");

/**
 * Helpers that cut pieces out of `source` (the text of a script). `fileName` is only for the
 * failure message. Kept as a factory so helpers.test.cjs can check them on a small fixed text.
 */
function sourceHelpers(source, fileName) {
  /** Source of a top-level `function name` / `async function name`. */
  function topLevel(name) {
    const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(source);
    assert.ok(start, `${name} not found in ${fileName}`);
    const end = /^\}/m.exec(source.slice(start.index));
    return source.slice(start.index, start.index + end.index + 1);
  }
  /** A one-line top-level `const name = ...;`. */
  function constLine(name) {
    const m = new RegExp(`^const ${name} = .*;$`, "m").exec(source);
    assert.ok(m, `const ${name} not found in ${fileName}`);
    return m[0];
  }
  return { topLevel, constLine };
}

const { topLevel, constLine } = sourceHelpers(APP_JS, "app.js");

module.exports = { STATIC, APP_JS, sourceHelpers, topLevel, constLine };
