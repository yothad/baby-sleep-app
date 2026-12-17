// The one median / mean switch on Trends (#315) redraws the "Last night" card from its last
// answers, without fetching. Those answers must be the baby on screen's: a consultant who
// goes from family A to family B, while B's numbers are slow or failing, must never see A's
// card again by tapping the switch (privacy, review of PR #342).
//
// The real renderDashboard, fillDashboard, redrawCard, selectBaby's card part and
// startRequest from app.js run in a small sandbox with a fake server that holds every request
// until the test answers it. The card's HTML is stubbed: it says whose numbers it holds.
// Run by tests/test_trends_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` / `async function name` in app.js. */
function topLevel(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}
function constLine(name) {
  const m = new RegExp(`^const ${name} = .*;(?: //.*)?$`, "m").exec(APP_JS);
  assert.ok(m, `const ${name} not found in app.js`);
  return m[0];
}

const CODE = [
  constLine("latestRequest"),
  ...["DASH_DAYS", "DASH_MIN_COMPLETE", "dashCenter", "trends"].map(constLine),
  ...["startRequest", "renderDashboard", "fillDashboard", "redrawCard", "forgetCard", "releaseCardSpace",
    "syncCenterSwitch", "markPressed"].map(topLevel),
  "globalThis.app = { renderDashboard, redrawCard, forgetCard, trends };",
].join("\n");

const A = { id: "baby-a", name: "Family A" };
const B = { id: "baby-b", name: "Family B" };

function sandbox() {
  const card = { id: "dash-main", hidden: true, innerHTML: "", style: {}, classList: { add() {}, remove() {} } };
  const center = { id: "trends-center", hidden: true, querySelectorAll: () => [] };
  const calls = [];
  const ctx = {
    state: { baby: A, me: { babies: [A, B] } },
    $: (id) => ({ "dash-main": card, "trends-center": center })[id] ?? null,
    t: (k) => k, isParent: () => false, isolate: (s) => s, store: { get: () => null, set() {} },
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    // The card's content: whose numbers and which centre (median / mean).
    dashboardHtml: (data) => `card of ${data.baby}`,
    weekHtml: () => "", hintsHtml: () => "", unsavedStop: () => null, showHeadline() {},
    api: (url) => new Promise((resolve, reject) => calls.push({ url, resolve, reject })),
    Promise, Map,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  const tick = () => new Promise((r) => setImmediate(r));
  /** Answer every open request for `baby` (stats with its name; compare and hints empty). */
  const answer = async (baby, fail = false, complete = 5) => {
    for (const c of calls.splice(0).filter((x) => x.url.includes(baby.id))) {
      if (fail) c.reject(new Error("offline"));
      else c.resolve(c.url.includes("/compare") ? { week: null } : c.url.includes("/hints") ? null : { baby: baby.name, summary: { complete_days: complete } });
    }
    await tick(); await tick();
  };
  return { ctx, card, center, answer, app: ctx.app };
}

test("the switch redraws the card of the baby on screen", async () => {
  const { app, card, answer } = sandbox();
  app.renderDashboard(card);
  await answer(A);
  assert.equal(card.innerHTML, "card of Family A");
  app.redrawCard();
  assert.equal(card.innerHTML, "card of Family A");
});

test("B's numbers still loading: the switch never brings back A's card", async () => {
  const { ctx, app, card, answer } = sandbox();
  app.renderDashboard(card);
  await answer(A);
  ctx.state.baby = B;
  card.innerHTML = ""; card.hidden = true; // selectBaby / holdCardSpace empty it
  app.renderDashboard(card); // B's requests are slow
  app.redrawCard();
  assert.doesNotMatch(card.innerHTML, /Family A/);
  await answer(B);
  assert.equal(card.innerHTML, "card of Family B");
});

test("B's numbers failing: the switch never brings back A's card", async () => {
  const { ctx, app, card, answer } = sandbox();
  app.renderDashboard(card);
  await answer(A);
  ctx.state.baby = B;
  card.innerHTML = ""; card.hidden = true;
  app.renderDashboard(card);
  await answer(B, true);
  assert.equal(card.hidden, true);
  app.redrawCard();
  assert.doesNotMatch(card.innerHTML, /Family A/);
});

test("another baby chosen before the card reloads: nothing is redrawn", async () => {
  const { ctx, app, card, answer } = sandbox();
  app.renderDashboard(card);
  await answer(A);
  ctx.state.baby = B; // no render for B yet
  card.innerHTML = "";
  app.redrawCard();
  assert.equal(card.innerHTML, "");
  // And after forgetCard (a baby switch or signing out), not even for A again.
  ctx.state.baby = A;
  app.forgetCard();
  app.redrawCard();
  assert.equal(card.innerHTML, "");
});

test("the switch shows for the card's averages even when the charts failed", async () => {
  const { app, card, center, answer } = sandbox();
  app.trends.averages = false; // the charts didn't load (or have no average line)
  app.renderDashboard(card);
  await answer(A);
  assert.equal(center.hidden, false);
  // Too few complete days for the card's averages either: nothing to switch.
  app.renderDashboard(card);
  await answer(A, false, 2);
  assert.equal(center.hidden, true);
  // The card's numbers failing after it had averages: the switch goes with them.
  app.renderDashboard(card);
  await answer(A);
  assert.equal(center.hidden, false);
  app.renderDashboard(card);
  await answer(A, true);
  assert.equal(center.hidden, true);
});
