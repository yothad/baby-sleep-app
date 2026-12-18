// "Days left" on a consultant's family row (#318), run in node with the real functions from
// app.js and the real locale files.
//
// It checks: the count is the end date's calendar day minus today's, on the phone's own
// calendar (not 24-hour blocks: a date ending at 23:59 tomorrow is 1 day, not 2); 1 is
// "1 day left", 0 is "last day today"; Hebrew has its singular and plural forms. Whether
// access has ended is never worked out here: that is the server's has_access.
// Run by tests/test_people_sheets.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");
const LOCALES = {
  en: JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "en.json"), "utf8")),
  he: JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "he.json"), "utf8")),
};

/** Source of a top-level `function name` in app.js (to the first `}` at a line's start). */
function topLevel(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}

/** daysLeft and daysLeftText, with t() / tn() as i18n.js has them for `lang`. */
function load(lang) {
  const strings = LOCALES[lang];
  const fill = (s, vars) => s.replace(/\{(\w+)\}/g, (_, k) => String(vars[k]));
  const ctx = {
    t: (k, vars = {}) => fill(strings[k] ?? k, vars),
    tn: (k, n, vars = {}) => {
      const form = `${k}.${new Intl.PluralRules(lang).select(n)}`; // as tn() in i18n.js
      return fill(strings[form] ?? strings[k], vars);
    },
    Date, Math,
  };
  vm.createContext(ctx);
  vm.runInContext(`${topLevel("daysLeft")}\n${topLevel("daysLeftText")}\nglobalThis.out = { daysLeft, daysLeftText };`, ctx);
  return ctx.out;
}

// Times on the phone's own clock (node's TZ), as the app's date fields give them.
const NOW = new Date(2026, 11, 17, 9, 30);
const endOf = (y, m, d) => new Date(y, m, d, 23, 59, 59).toISOString();

test("whole calendar days from today to the end date", () => {
  const { daysLeft } = load("en");
  assert.equal(daysLeft(endOf(2026, 11, 17), NOW), 0);
  assert.equal(daysLeft(endOf(2026, 11, 18), NOW), 1);
  assert.equal(daysLeft(new Date(2026, 11, 18, 0, 5).toISOString(), NOW), 1);
  assert.equal(daysLeft(endOf(2027, 0, 16), NOW), 30);
  assert.equal(daysLeft(endOf(2027, 11, 17), NOW), 365);
  // Late at night the count is still by the calendar.
  assert.equal(daysLeft(endOf(2026, 11, 18), new Date(2026, 11, 17, 23, 58)), 1);
});

test("English: last day today, 1 day left, n days left", () => {
  const { daysLeftText } = load("en");
  assert.equal(daysLeftText(endOf(2026, 11, 17), NOW), "last day today");
  assert.equal(daysLeftText(endOf(2026, 11, 18), NOW), "1 day left");
  assert.equal(daysLeftText(endOf(2026, 11, 19), NOW), "2 days left");
  assert.equal(daysLeftText(endOf(2027, 0, 16), NOW), "30 days left");
});

test("Hebrew: its own singular and plural forms", () => {
  const { daysLeftText } = load("he");
  const he = LOCALES.he;
  assert.equal(daysLeftText(endOf(2026, 11, 17), NOW), he["family.lastDay"]);
  assert.equal(daysLeftText(endOf(2026, 11, 18), NOW), he["family.daysLeft.one"]);
  assert.equal(daysLeftText(endOf(2026, 11, 19), NOW), "נשארו 2 ימים");
  assert.equal(daysLeftText(endOf(2027, 0, 16), NOW), "נשארו 30 ימים");
  for (const key of ["family.lastDay", "family.daysLeft", "family.daysLeft.one"]) {
    assert.match(he[key], /[א-ת]{2}/, key);
  }
});
