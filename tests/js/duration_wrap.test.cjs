// A duration never breaks inside on screen (#78), run in node with the real fmtDur from app.js
// and the real English and Hebrew strings.
//
// The bug: fmtDur() built "3h 26m" (Hebrew "3 ש׳ 26 ד׳") with ordinary spaces, so a line
// could wrap inside it ("3h" over "26m" on the card's typical naps line, "12 ש׳" over "00 ד׳"
// on Trends' "Sleep per day" range line). Now every space in a duration is a no-break space:
//   - an hours-and-minutes duration and a minutes-only one have no ordinary space, in both
//     languages, and read the same as before once the no-break spaces are shown as spaces
//     (so Hebrew keeps its order: number, unit, number, unit);
//   - a line made of durations ("12h 00m-16h 00m") can still wrap between them.
// Text that leaves the app keeps ordinary spaces: see summary.test.cjs ("plain spaces").
// Run by tests/test_duration_wrap_js.py (skipped where node is missing).

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const { STATIC, EN, topLevel } = require("./helpers.cjs");

const HE = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "he.json"), "utf8"));
const NBSP = "\u00a0";

/** app.js's fmtDur with t() reading `strings` ({placeholders} as i18n.js fills them). */
function fmtDurIn(strings) {
  const t = (key, vars = {}) => strings[key].replace(/\{(\w+)\}/g, (_, k) => String(vars[k]));
  const ctx = vm.createContext({ t });
  vm.runInContext(`${topLevel("fmtDur")}\nthis.fmtDur = fmtDur;`, ctx);
  return ctx.fmtDur;
}

/** The locale's own text for a duration, with ordinary spaces (as before #78). */
function plain(strings, h, m) {
  return h
    ? strings["dur.hm"].replace("{h}", h).replace("{m}", String(m).padStart(2, "0"))
    : strings["dur.m"].replace("{m}", m);
}

for (const [lang, strings] of [["en", EN], ["he", HE]]) {
  const fmtDur = fmtDurIn(strings);

  test(`${lang}: hours and minutes stay together`, () => {
    const text = fmtDur(206); // 3h 26m
    assert.ok(!text.includes(" "), JSON.stringify(text));
    assert.ok(text.includes(NBSP), JSON.stringify(text));
    assert.equal(text.replaceAll(NBSP, " "), plain(strings, 3, 26));
  });

  test(`${lang}: a duration under an hour stays together too`, () => {
    const text = fmtDur(45);
    assert.ok(!text.includes(" "), JSON.stringify(text));
    assert.equal(text.replaceAll(NBSP, " "), plain(strings, 0, 45));
  });

  test(`${lang}: a range of two durations may still wrap between them`, () => {
    const band = strings["trends.band"];
    const line = band.replace("{from}", fmtDur(720)).replace("{to}", fmtDur(960));
    // Inside each duration: no ordinary space; around them the sentence keeps its own.
    for (const d of [fmtDur(720), fmtDur(960)]) assert.ok(line.includes(d) && !d.includes(" "));
    assert.ok(line.includes(" "), "the sentence around the durations wraps as before");
  });
}

test("he: the numbers and units keep their order (number, unit, number, unit)", () => {
  const parts = fmtDurIn(HE)(206).split(NBSP);
  assert.deepEqual(parts, ["3", "ש׳", "26", "ד׳"]);
});
