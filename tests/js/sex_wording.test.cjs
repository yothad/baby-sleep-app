// Hebrew texts about the baby take the baby's sex (#549), run in node with the real i18n.js
// and locale files. "התעורר/ה" broke after the slash with large text (#549); Yotam asked for
// "התעוררה" or "התעורר" by the baby's sex, and the slash form only while it isn't answered.
// Run by tests/test_sex_wording.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const I18N = pathToFileURL(path.join(STATIC, "i18n.js")).href;
let copy = 0;

/** A fresh copy of i18n.js with `lang` chosen, as after a tap on the language button. */
async function loadI18n(lang) {
  globalThis.localStorage = { getItem: () => lang, setItem() {} };
  globalThis.fetch = async (url) => {
    const file = path.join(STATIC, url.replace(/^\//, ""));
    return { ok: true, json: async () => JSON.parse(fs.readFileSync(file, "utf8")) };
  };
  copy += 1; // a query string makes node load a separate module instance each time
  return import(`${I18N}?lang=${lang}&copy=${copy}`);
}

/** A stand-in page with marked elements: `texts` maps an element's data-i18n key to its text. */
function page(texts) {
  const els = Object.entries(texts).map(([key, text]) => ({ dataset: { i18n: key }, textContent: text }));
  return { els, querySelectorAll: (sel) => (sel === "[data-i18n]" ? els : []) };
}

test("Hebrew: a girl, a boy, and the slash form while the sex isn't answered", async () => {
  const { t, setBabySex } = await loadI18n("he");
  assert.equal(t("main.wakeUp"), "התעורר/ה");
  assert.equal(setBabySex("girl", null), true);
  assert.equal(t("main.wakeUp"), "התעוררה");
  assert.equal(t("main.asleep"), "ישנה");
  assert.equal(t("when.stopTitle", { baby: "נועה" }), "מתי נועה התעוררה?");
  assert.equal(t("main.ariaStop"), "סיום שינה: התינוקת התעוררה");
  assert.equal(t("chat.empty").includes("של התינוקת,"), true);
  setBabySex("boy", null);
  assert.equal(t("main.wakeUp"), "התעורר");
  assert.equal(t("prompt.forgot.no", { baby: "יואב" }), "לא, יואב ער");
  assert.equal(t("chat.empty").includes("של התינוק,"), true); // the key's own wording
  setBabySex(null, null);
  assert.equal(t("main.wakeUp"), "התעורר/ה");
  setBabySex("something else", null);
  assert.equal(t("main.wakeUp"), "התעורר/ה");
});

test("Texts not about this baby keep the slash form", async () => {
  const { t, setBabySex } = await loadI18n("he");
  setBabySex("girl", null);
  // A partner or a consultant: their sex isn't known. Another baby: the consultant's list.
  assert.equal(t("role.partner"), "בן/בת זוג");
  assert.equal(t("clients.yourBaby"), "התינוק/ת שלך");
  assert.equal(t("more.switchBaby"), "החלפת תינוק/ת");
});

test("English is the same for a girl and a boy", async () => {
  const { t, setBabySex } = await loadI18n("en");
  setBabySex("girl", null);
  assert.equal(t("main.wakeUp"), "Wake up");
  setBabySex("boy", null);
  assert.equal(t("field.fellAsleep"), "Fell asleep");
});

test("Static texts that still show the old wording switch; one the app changed is left alone", async () => {
  const { t, setBabySex } = await loadI18n("he");
  const root = page({ "field.wokeUp": "התעורר/ה", "main.earlierSleep": "התעורר/ה קודם", "more.details": "פרטי התינוק/ת" });
  assert.equal(setBabySex("girl", root), true);
  assert.deepEqual(root.els.map((e) => e.textContent), ["התעוררה", "התעורר/ה קודם", "פרטי התינוקת"]);
  assert.equal(setBabySex("girl", root), false); // no change, nothing to redo
  setBabySex("boy", root);
  assert.deepEqual(root.els.map((e) => e.textContent), ["התעורר", "התעורר/ה קודם", "פרטי התינוק"]);
  setBabySex(null, root);
  assert.equal(root.els[0].textContent, "התעורר/ה");
  assert.equal(t("field.wokeUp"), "התעורר/ה");
});
