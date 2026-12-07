// Plural forms of counted sentences (#99), run in node with the real i18n.js and locale files.
//
// The app shows counts with one decimal ("0.5 more wakings a night"). Hebrew, like English,
// uses the singular only for exactly 1: a fraction is plural, "0.5 יקיצות" (Yotam, 6 Dec).
// Intl.PluralRules follows CLDR, whose Hebrew rule files 0.1-0.9 under "one", so tn() used to
// pick "0.5 יקיצה". These tests load i18n.js as the browser does (fetch of /locales/<lang>.json,
// the language from localStorage) and check tn() for he and en at 0.5, 1, 1.5 and 2, plus a
// count that only rounds to 1 (0.96, shown as "1").
// Run by tests/test_plural_forms.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const I18N = pathToFileURL(path.join(STATIC, "i18n.js")).href;

/** A fresh copy of i18n.js with `lang` chosen, as after a tap on the language button. */
async function loadI18n(lang) {
  globalThis.localStorage = { getItem: () => lang, setItem() {} };
  globalThis.fetch = async (url) => {
    const file = path.join(STATIC, url.replace(/^\//, ""));
    return { ok: true, json: async () => JSON.parse(fs.readFileSync(file, "utf8")) };
  };
  // A query string makes node load a separate module instance per language.
  return import(`${I18N}?lang=${lang}`);
}

const UP = "week.night_wakings.up";
const DOWN = "week.night_wakings.down";

test("Hebrew: only exactly 1 is singular; 0.5 and 1.5 are plural", async () => {
  const { tn, lang } = await loadI18n("he");
  assert.equal(lang(), "he");
  assert.equal(tn(UP, 0.5, { size: "0.5" }), "0.5 יקיצות יותר בלילה");
  assert.equal(tn(UP, 1, { size: "1" }), "1 יקיצה יותר בלילה");
  assert.equal(tn(UP, 1.5, { size: "1.5" }), "1.5 יקיצות יותר בלילה");
  assert.equal(tn(UP, 2, { size: "2" }), "2 יקיצות יותר בלילה");
  assert.equal(tn(DOWN, 0.5, { size: "0.5" }), "0.5 יקיצות פחות בלילה");
  assert.equal(tn(DOWN, 1, { size: "1" }), "1 יקיצה פחות בלילה");
});

test("Hebrew: a count shown as 1 (0.96 rounds to 1) is singular, like the number on screen", async () => {
  const { tn } = await loadI18n("he");
  assert.equal(tn(UP, 0.96, { size: "1" }), "1 יקיצה יותר בלילה");
  assert.equal(tn(UP, 1.04, { size: "1" }), "1 יקיצה יותר בלילה");
  assert.equal(tn(UP, 0.94, { size: "0.9" }), "0.9 יקיצות יותר בלילה");
});

test("English is unchanged: singular only for 1", async () => {
  const { tn, lang } = await loadI18n("en");
  assert.equal(lang(), "en");
  assert.equal(tn(UP, 0.5, { size: "0.5" }), "0.5 more wakings a night");
  assert.equal(tn(UP, 1, { size: "1" }), "1 more waking a night");
  assert.equal(tn(UP, 1.5, { size: "1.5" }), "1.5 more wakings a night");
  assert.equal(tn(UP, 2, { size: "2" }), "2 more wakings a night");
  assert.equal(tn(DOWN, 1, { size: "1" }), "1 fewer waking a night");
});
