// The "since" line under Today's timer names the day when it isn't plainly recent (#222), run in
// node with the real functions from app.js and todaybars.js and the real English and Hebrew
// strings.
//
// The bug: a baby whose last wake-up was three days ago at 06:00 showed "since 06:00" under a
// 91-hour timer, which reads as this morning. Now the line is "since Monday 21/12/2026 06:00"
// (Yotam's form, 22 Dec 2026: the weekday written out, then day/month/year, then the time),
// Hebrew in the same order with the Hebrew weekday. The day is left out by the rule "Was this
// right?" already uses (#196, services/prompts.py `_earlier_day`): when the time is on today's
// date or in the current sleep day (07:00 cut, SLEEP_METRICS §1), on the baby's clock:
//   - 06:00 today, seen at 12:00: no day;
//   - 13:00 yesterday, seen at 02:00 tonight (the same sleep day): no day;
//   - 06:00 yesterday, seen at 08:00 today: the day;
//   - 06:00 three days ago: the day, in English and Hebrew;
//   - the baby's clock, not the phone's: the same two instants give a day for a baby in New
//     York and none for a baby in Jerusalem.
// The screen at 360 px: tests/e2e/test_today.py. Run by tests/test_status_since_js.py (skipped
// where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const { STATIC, EN, topLevel, helpers, sharedJs, withoutExports } = require("./helpers.cjs");

const HE = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "he.json"), "utf8"));
const BARS_JS = withoutExports(fs.readFileSync(path.join(STATIC, "todaybars.js"), "utf8"));
const JLM = "Asia/Jerusalem"; // UTC+2 in December
const NYC = "America/New_York"; // UTC-5 in December

/** app.js's sinceText for a baby in `babyTz`, the clock at `nowIso`, in language `lang`. */
function sinceTextAt(babyTz, nowIso, lang = "en") {
  const strings = lang === "he" ? HE : EN;
  const now = Date.parse(nowIso);
  class FakeDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(now); }
    static now() { return now; }
  }
  const ctx = {
    // i18n.js: t() fills {placeholders}; locale() is "he-IL" in Hebrew, the phone's own in English.
    t: (key, vars = {}) => strings[key].replace(/\{(\w+)\}/g, (_, k) => String(vars[k])),
    locale: () => (lang === "he" ? "he-IL" : "en-GB"),
    isolate: (s) => String(s), lang: () => lang,
    state: { baby: { id: "baby-a", timezone: babyTz } },
    Date: FakeDate, Intl, Math, Number, String, Map, JSON,
  };
  vm.createContext(ctx);
  vm.runInContext([sharedJs(), BARS_JS, helpers(), topLevel("sinceText"), "this.sinceText = sinceText;"].join("\n"), ctx);
  return ctx.sinceText;
}

test("06:00 today, seen at 12:00: only the time", () => {
  const since = sinceTextAt(JLM, "2026-12-24T10:00:00Z"); // 24 Dec, 12:00 in Jerusalem
  assert.equal(since("2026-12-24T04:00:00Z"), "since 06:00");
});

test("13:00 yesterday, seen at 02:00 tonight (the same sleep day): only the time", () => {
  const since = sinceTextAt(JLM, "2026-12-24T00:00:00Z"); // 24 Dec, 02:00
  assert.equal(since("2026-12-23T11:00:00Z"), "since 13:00"); // 23 Dec, 13:00
});

test("06:00 yesterday, seen at 08:00 today: the day comes first", () => {
  const since = sinceTextAt(JLM, "2026-12-24T06:00:00Z"); // 24 Dec, 08:00
  assert.equal(since("2026-12-23T04:00:00Z"), "since Wednesday 23/12/2026 06:00");
});

test("06:00 three days ago: the full day, in English and in Hebrew", () => {
  const now = "2026-12-24T10:00:00Z"; // Thursday 24 Dec, 12:00
  const woke = "2026-12-21T04:00:00Z"; // Monday 21 Dec, 06:00
  assert.equal(sinceTextAt(JLM, now)(woke), "since Monday 21/12/2026 06:00");
  assert.equal(sinceTextAt(JLM, now, "he")(woke), "מאז יום שני 21/12/2026 06:00");
});

test("the day is the baby's: a New York baby gets it, a Jerusalem baby doesn't", () => {
  // 23:00 on 15 Dec in New York is 06:00 on 16 Dec in Jerusalem; now is 08:00 on 16 Dec in New
  // York (the next sleep day there) and 15:00 the same day in Jerusalem.
  const woke = "2026-12-16T04:00:00Z", now = "2026-12-16T13:00:00Z";
  assert.equal(sinceTextAt(NYC, now)(woke), "since Tuesday 15/12/2026 23:00");
  assert.equal(sinceTextAt(JLM, now)(woke), "since 06:00");
});

test("the new string is in both languages, with both placeholders", () => {
  for (const strings of [EN, HE]) {
    assert.match(strings["main.sinceDay"], /\{day\}.*\{time\}/);
  }
  assert.equal(EN["main.sinceDay"], "since {day} {time}");
});
