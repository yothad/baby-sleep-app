// isolate() in i18n.js (#44), run in node with the real i18n.js.
//
// Typed text (a baby's name, a note, an email) put into a translated sentence is wrapped in the
// Unicode marks FSI (U+2068) and PDI (U+2069). The browser then lays it out in its own direction,
// and its brackets, digits and full stops can't swap places with the sentence around it:
// "Noa (2nd)" in a Hebrew title showed as "(Noa (2nd". The marks are invisible.
// Run by tests/test_bidi_isolate_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const I18N = pathToFileURL(path.join(STATIC, "i18n.js")).href;

/** i18n.js with `lang` chosen, loading the locale files from disk as the browser would. */
async function loadI18n(lang) {
  globalThis.localStorage = { getItem: () => lang, setItem() {} };
  globalThis.fetch = async (url) => {
    const file = path.join(STATIC, url.replace(/^\//, ""));
    return { ok: true, json: async () => JSON.parse(fs.readFileSync(file, "utf8")) };
  };
  return import(`${I18N}?lang=${lang}`);
}

test("isolate() wraps text in FSI ... PDI", async () => {
  const { isolate } = await loadI18n("he");
  assert.equal(isolate("Noa (2nd)"), "⁨Noa (2nd)⁩");
  assert.equal(isolate("נועה"), "⁨נועה⁩");
});

test("isolate() turns a missing value into an empty string, never 'undefined'", async () => {
  const { isolate } = await loadI18n("en");
  assert.equal(isolate(undefined), "");
  assert.equal(isolate(null), "");
  assert.equal(isolate(""), "");
});

test("isolate() keeps a name whole inside a Hebrew title", async () => {
  const { t, isolate } = await loadI18n("he");
  assert.equal(t("family.titleOf", { baby: isolate("Noa (2nd)") }), "המשפחה של ⁨Noa (2nd)⁩");
});
