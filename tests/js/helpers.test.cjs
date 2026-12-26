// The shared node test helpers in tests/js/helpers.cjs (#129):
//   - topLevel cuts a whole top-level function (async too) up to its closing `}` in column 0,
//     leaving out what comes after it, and doesn't match a name that only starts the same way;
//   - constLine returns a one-line top-level const, and not an indented one;
//   - constDecl returns a one-line const or a whole object literal up to its `};`;
//   - helpers returns the block between the "helpers" and "sign-in session" headings;
//   - both fail with "<name> not found in <file>" when the piece is missing;
//   - the app.js versions read the real app.js;
//   - withoutExports turns a module's top-level `export` lines into plain ones, and sharedJs
//     gives static/shared.js that way, so a sandbox can run it;
//   - t fills {placeholders} from en.json and tn picks "<key>.one" for 1.
// Run by tests/test_helpers.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");

const vm = require("node:vm");

const { APP_JS, EN, sourceHelpers, topLevel, constLine, constDecl, helpers, withoutExports, sharedJs, t, tn } = require("./helpers.cjs");

const SOURCE = [
  "// ---------------- helpers",
  "const LIMIT = 5;",
  "const NAMES = {",
  '  a: "one",',
  "};",
  "// ---------------- sign-in session",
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

test("constDecl returns a one-line const or a whole object literal", () => {
  assert.equal(fake.constDecl("LIMIT"), "const LIMIT = 5;");
  assert.equal(fake.constDecl("NAMES"), 'const NAMES = {\n  a: "one",\n};');
  assert.throws(() => fake.constDecl("inner"), /const inner not found in fake\.js/);
});

test("helpers returns the block from its heading up to the sign-in session heading", () => {
  assert.equal(
    fake.helpers(),
    '// ---------------- helpers\nconst LIMIT = 5;\nconst NAMES = {\n  a: "one",\n};\n',
  );
  const noBlock = sourceHelpers("const LIMIT = 5;\n", "bare.js");
  assert.throws(() => noBlock.helpers(), /helpers block not found in bare\.js/);
});

test("a missing piece fails with its name and the file", () => {
  assert.throws(() => fake.topLevel("nope"), /nope not found in fake\.js/);
  assert.throws(() => fake.constLine("NOPE"), /const NOPE not found in fake\.js/);
  assert.throws(() => fake.constDecl("NOPE"), /const NOPE not found in fake\.js/);
});

test("the app.js helpers read the real app.js", () => {
  assert.ok(APP_JS.includes("function escapeHtml"));
  assert.match(topLevel("escapeHtml"), /^function escapeHtml\(/);
  assert.match(constLine("MISTAP_MINUTES"), /^const MISTAP_MINUTES = \d+;$/);
  assert.match(constDecl("BULK_PROBLEM_KEYS"), /^const BULK_PROBLEM_KEYS = \{[\s\S]*\};$/);
  assert.ok(helpers().startsWith("// ---------------- helpers"));
  assert.match(helpers(), /^function escapeHtml\(/m);
  assert.throws(() => topLevel("noSuchFunctionInApp"), /noSuchFunctionInApp not found in app\.js/);
});

test("t fills placeholders from en.json, tn picks the singular for 1", () => {
  assert.equal(t("more.notesNew", { n: 3 }), EN["more.notesNew"].replace("{n}", "3"));
  assert.equal(t("more.notesNew"), EN["more.notesNew"]); // a missing value stays as {n}
  assert.equal(t("no.such.key"), "no.such.key");
  assert.equal(tn("more.notesNew", 2, { n: 2 }), EN["more.notesNew"].replace("{n}", "2"));
  // log.comments has a singular that differs from the plural with n = 1, so this can fail.
  assert.notEqual(EN["log.comments.one"], EN["log.comments"].replace("{n}", "1"));
  assert.equal(tn("log.comments", 1, { n: 1 }), EN["log.comments.one"]);
  assert.equal(tn("log.comments", 3, { n: 3 }), "3 comments");
});

test("withoutExports takes out only the top-level `export ` words", () => {
  const source = 'export const A = 1;\nexport function f() {\n  return "export ";\n}\n  export const indented = 2;\n';
  assert.equal(withoutExports(source), 'const A = 1;\nfunction f() {\n  return "export ";\n}\n  export const indented = 2;\n');
});

test("sharedJs runs in a sandbox and gives shared.js's helpers", () => {
  const ctx = {};
  vm.createContext(ctx);
  vm.runInContext(`${sharedJs()}\nglobalThis.out = { noonUtc, typicalLine };`, ctx);
  assert.equal(typeof ctx.out.noonUtc, "function");
  assert.equal(typeof ctx.out.typicalLine, "function");
  assert.doesNotMatch(sharedJs(), /^export /m);
});
