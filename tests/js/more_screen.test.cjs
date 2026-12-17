// The More screen's baby list (#310), run in node with the real functions from app.js and a
// fake page. It checks:
//   - babyAge(): whole calendar months since the birth date ("7 months", "1 month"), and
//     weeks under a month, at least "1 week";
//   - fillBabyList(): the baby's name on the top lines and above More's rows; one button per
//     baby with access (not an ended consultant's), the current one with aria-current and a
//     tick, the name escaped and with dir="auto", the age only when the birth date is known;
//   - onBabyListClick(): another baby is selected (the Undo toast goes first, Today is shown
//     before the switch so the card's height can be measured, #108) and its Today opens; the
//     current one just opens Today.
// The browser flow (two babies, 320 and 360 px, EN + HE) is tests/e2e/test_more.py.
// Run by tests/test_more_screen.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");
const EN = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "en.json"), "utf8"));

/** Source of a top-level `function name` in app.js (as in the other node tests). */
function topLevel(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}

const CODE = [
  ...["escapeHtml", "fillBabyList", "babyAge", "onBabyListClick"].map(topLevel),
  "globalThis.app = { fillBabyList, babyAge, onBabyListClick };",
].join("\n");

/** English strings with {placeholders}, and tn() picking "<key>.one" for 1, as i18n.js does. */
function t(key, vars = {}) {
  const s = EN[key] ?? key;
  return s.replace(/\{(\w+)\}/g, (_, k) => (k in vars ? String(vars[k]) : `{${k}}`));
}
function tn(key, n, vars = {}) { return t(n === 1 && `${key}.one` in EN ? `${key}.one` : key, vars); }

const BABIES = [
  { id: "baby-a", name: "Synthetic <A>", has_access: true, birth_date: null },
  { id: "baby-b", name: "Synthetic B", has_access: true, birth_date: "2026-05-01T00:00:00" },
  { id: "baby-c", name: "Ended C", has_access: false, birth_date: null },
];

function sandbox() {
  const els = {};
  const $ = (id) => (els[id] ||= { id, textContent: "", innerHTML: "" });
  const calls = [];
  const state = { me: { babies: BABIES }, baby: BABIES[0] };
  const ctx = {
    $, t, tn, state,
    hideUndo: () => calls.push("hideUndo"),
    show: (view) => calls.push(`show ${view}`),
    selectBaby: (id) => { calls.push(`select ${id}`); state.baby = BABIES.find((b) => b.id === id); },
    openMain: () => calls.push("openMain"),
    Date, Math, String,
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { app: ctx.app, $, calls, state };
}

/** A click event on the list button for ``id``, as the browser's closest() would find it. */
const clickOn = (id) => ({ target: { closest: (sel) => (sel === ".baby-row" ? { dataset: { id } } : null) } });

test("babyAge: whole months, weeks under a month", () => {
  const { app } = sandbox();
  const on = (iso) => new Date(iso);
  assert.equal(app.babyAge("2026-05-01T00:00:00", on("2026-12-17T12:00:00")), "7 months");
  assert.equal(app.babyAge("2026-05-20T00:00:00", on("2026-12-17T12:00:00")), "6 months", "not 7 before the 20th");
  assert.equal(app.babyAge("2026-11-17T00:00:00", on("2026-12-17T12:00:00")), "1 month");
  assert.equal(app.babyAge("2026-11-20T00:00:00", on("2026-12-17T12:00:00")), "3 weeks");
  assert.equal(app.babyAge("2026-12-15T00:00:00", on("2026-12-17T12:00:00")), "1 week", "never 0 weeks");
  assert.equal(app.babyAge("2025-12-17T00:00:00", on("2026-12-17T12:00:00")), "12 months");
});

test("babyAge: the API's date-only birth date is a day on the phone's calendar, not UTC midnight", () => {
  // Review on #331: new Date("2026-11-18") is UTC midnight, which is still the 17th west of
  // UTC, so the age turned a month a day early there. Checked on a New York phone.
  const before = process.env.TZ;
  process.env.TZ = "America/New_York";
  try {
    const { app } = sandbox();
    assert.equal(app.babyAge("2026-11-18", new Date(2026, 11, 17, 23, 0)), "4 weeks", "not 1 month yet");
    assert.equal(app.babyAge("2026-11-18", new Date(2026, 11, 18, 0, 30)), "1 month");
  } finally {
    if (before === undefined) delete process.env.TZ; else process.env.TZ = before;
  }
});

test("fillBabyList: the names on the top lines, the babies with access, the current one marked", () => {
  const { app, $ } = sandbox();
  app.fillBabyList();
  for (const id of ["today-baby", "log-baby", "more-baby-name"]) assert.equal($(id).textContent, "Synthetic <A>", id);
  const html = $("baby-list").innerHTML;
  const rows = html.split("<button").slice(1);
  assert.equal(rows.length, 2, "an ended consultant's baby isn't listed");
  assert.match(rows[0], /data-id="baby-a" aria-current="true"/);
  assert.match(rows[0], /class="baby-tick"/);
  assert.ok(rows[0].includes('dir="auto">Synthetic &lt;A&gt;</span>'), "the name is escaped, with dir=auto");
  assert.ok(!rows[0].includes("baby-age"), "no age without a birth date");
  assert.ok(!rows[1].includes("aria-current"));
  assert.ok(!rows[1].includes("baby-tick"));
  assert.match(rows[1], /class="baby-age"> · \d+ months</);
});

test("a tap on another baby switches to it and opens Today; on the current one, just Today", () => {
  const { app, calls, state } = sandbox();
  app.onBabyListClick(clickOn("baby-b"));
  // Today is on screen before the switch, so the card's height can be kept (#108).
  assert.deepEqual(calls, ["hideUndo", "show main", "select baby-b", "openMain"]);
  assert.equal(state.baby.id, "baby-b");
  calls.length = 0;
  app.onBabyListClick(clickOn("baby-b"));
  assert.deepEqual(calls, ["openMain"]);
  calls.length = 0;
  app.onBabyListClick({ target: { closest: () => null } }); // a tap between rows
  assert.deepEqual(calls, []);
});
