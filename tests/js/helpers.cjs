// Small helpers shared by the node tests in tests/js (#129). They used to be copied into each
// test file; the copies were word for word the same, so they live here once.
//
// The node tests run the real functions from app.js in a sandbox. To do that they cut a piece
// of app.js's source text out by name:
//   - topLevel("name"): a top-level `function name` / `async function name`, from its first
//     line to the first `}` at the start of a line (app.js's layout: a top-level function ends
//     with a `}` in column 0);
//   - constLine("name"): a one-line top-level `const name = ...;`. The waits and limits that
//     moved to static/tuning.js (#152) are found there too, as `const name = ...;` (without
//     their `export`), so a sandbox gets the same line it got when they were in app.js;
//   - constDecl("name"): a top-level `const name = ...;` on one line, or an object literal
//     from `const name = {` to the `};` at the start of a line;
//   - helpers(): the whole "helpers" block of app.js (the formatters, escapeHtml, the
//     baby-clock picker conversions...), from its `// ---------------- helpers` heading to the
//     `// ---------------- sign-in session` heading, whatever the helpers in it are called;
//   - sharedJs(): the code of static/shared.js (the helpers app.js imports from it, #129) with
//     its `export` words taken out, so a sandbox can run it next to pieces of app.js.
//   - tuningJs(): the code of static/tuning.js (#152) without its `export` words, likewise.
// They fail the test with "<name> not found in app.js" when the piece is missing, so a renamed
// function shows up as a clear failure instead of a confusing error in the sandbox.
//
// For tests that check the English text on a fake page: EN (en.json), and t(key, vars) /
// tn(key, n, vars) as i18n.js does them ({placeholders}; tn picks "<key>.one" for 1).
//
// Use: const { topLevel, constLine, constDecl, helpers, sharedJs } = require("./helpers.cjs");
// Tested by tests/js/helpers.test.cjs.

"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");
const SHARED_JS = fs.readFileSync(path.join(STATIC, "shared.js"), "utf8");
const TUNING_JS = fs.readFileSync(path.join(STATIC, "tuning.js"), "utf8");
const EN = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "en.json"), "utf8"));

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
  /** A top-level `const name = ...;` (one line, or an object literal up to `};`). */
  function constDecl(name) {
    const m = new RegExp(`^const ${name} = (?:\\{[\\s\\S]*?^\\};|.*;)$`, "m").exec(source);
    assert.ok(m, `const ${name} not found in ${fileName}`);
    return m[0];
  }
  /** The "helpers" block: from its heading comment up to the sign-in session's heading. */
  function helpers() {
    const start = source.indexOf("// ---------------- helpers");
    const end = source.indexOf("// ---------------- sign-in session");
    assert.ok(start >= 0 && end > start, `helpers block not found in ${fileName}`);
    return source.slice(start, end);
  }
  return { topLevel, constLine, constDecl, helpers };
}

const app = sourceHelpers(APP_JS, "app.js");
const { topLevel, constDecl, helpers } = app;

/**
 * The code of a module (`source`) as a plain script: each top-level `export ` is taken out, so
 * `export function f` becomes `function f`. A sandbox runs pieces of app.js as a script, and
 * the pieces that call an imported helper need the helper's code there too.
 */
function withoutExports(source) {
  return source.replace(/^export /gm, "");
}
/** static/shared.js as a plain script (see withoutExports). */
const sharedJs = () => withoutExports(SHARED_JS);

/** static/tuning.js as a plain script (see withoutExports): the app's tunable values (#152). */
const tuningJs = () => withoutExports(TUNING_JS);
const tuning = sourceHelpers(tuningJs(), "tuning.js");

/** A one-line top-level `const name = ...;` from app.js, or else from tuning.js (#152), where
 *  app.js imports its waits and limits from. The failure message names app.js, as before. */
function constLine(name) {
  const inTuning = new RegExp(`^const ${name} = .*;$`, "m").test(tuningJs());
  return inTuning ? tuning.constLine(name) : app.constLine(name);
}

/** An English string with its {placeholders} filled in; a missing key comes back as the key. */
function t(key, vars = {}) {
  const s = EN[key] ?? key;
  return s.replace(/\{(\w+)\}/g, (_, k) => (k in vars ? String(vars[k]) : `{${k}}`));
}
/** Like t, but takes "<key>.one" when n is 1 and en.json has it, as i18n.js's tn does. */
function tn(key, n, vars = {}) { return t(n === 1 && `${key}.one` in EN ? `${key}.one` : key, vars); }

/** A fake element's classList: the toggle / contains the screens use (the Add sheet's amber
 *  question line, #236). Shared so every sandbox that opens a screen has the same one. */
function fakeClassList() {
  const names = new Set();
  return {
    toggle(name, on = !names.has(name)) { if (on) names.add(name); else names.delete(name); return on; },
    contains: (name) => names.has(name),
  };
}

module.exports = { STATIC, APP_JS, EN, sourceHelpers, topLevel, constLine, constDecl, helpers, withoutExports, sharedJs, tuningJs, t, tn, fakeClassList };
