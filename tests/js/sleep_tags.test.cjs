// Where and how the baby fell asleep (#21): the chips after WAKE UP and in the edit sheet, run in
// node with the real functions from app.js, a small fake page and a fake server.
//
// It checks:
//   - the chips: one choice per row (Where, How), a tap presses a chip and releases the others in
//     its row, a tap on the pressed chip clears it;
//   - after WAKE UP the card appears and each tap saves at once (PATCH with only that tag) on the
//     sleep that was stopped, for the baby it was stopped for, even after switching baby;
//   - no card after SLEEP, nor after a wake-up that offers Undo (a mistaken double tap, #76);
//     the ✕ hides it;
//   - the phone remembers each baby's last choice: "Same as last time" is offered from the second
//     wake-up on, sends both tags in one tap, and is per baby;
//   - the log text ("Crib · Breast", "other place" / "other way");
//   - a save that fails (offline, a timeout) puts the row back to what the server has, says
//     "not saved", and isn't remembered; saves go out one at a time in tap order, each with a
//     time limit, and a failure doesn't undo a later tap on that row;
//   - a save confirmed once the person logged out (or while logging out) isn't remembered (#363);
//   - openMain (a baby switch, back from the log) hides the card;
//   - the edit sheet shows the sleep's tags, and Save sends both (null = cleared); a new sleep
//     starts with none pressed; only the add sheet and the newest finished sleep's edit are
//     remembered (a running sleep may come first in the log).
// Run by tests/test_sleep_tags_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");

const { topLevel, constLine, fakeClassList } = require("./helpers.cjs");

const CODE = [
  ...["SLEEP_TAGS", "TAG_FIELDS", "sleepTags", "tagsBody", "MISTAP_MINUTES", "TAGS_SAVE_TIMEOUT_MS", "PARENT_ONLY_TODAY"].map(constLine),
  ...["sleepTagsText", "lastSleepTags", "rememberSleepTags", "tagChipsHtml", "readTagChips", "fillTagChips",
    "offerSleepTags", "drawOfferedChips", "onSameTags", "saveOfferedTags", "toastLogged", "openMain", "drawBigLinks", "isMistap", "openManual", "onSaveManual", "showManualError", "longSleepQuestion", "logChanged"].map(topLevel),
  "let editing = null;",
  // The sheet's over-16 h question (#236): onSaveManual asks it before saving.
  "let manualLongOk = null;",
  constLine("BULK_LONG_MIN"),
  "globalThis.app = { sleepTagsText, offerSleepTags, onSameTags, toastLogged, openManual, onSaveManual, readTagChips, openMain };",
].join("\n");

/** A chip or a row of chips, with what the functions touch. */
function node(props) {
  const listeners = [];
  return {
    ...props, attrs: { ...(props.attrs || {}) },
    getAttribute(k) { return this.attrs[k] ?? null; },
    setAttribute(k, v) { this.attrs[k] = String(v); },
    addEventListener(ev, fn) { if (ev === "click") listeners.push(fn); },
    click() { listeners.forEach((fn) => fn()); },
  };
}
/** A box whose innerHTML is parsed into rows and chips (only the markup tagChipsHtml writes). */
function chipBox(id) {
  let html = "";
  let groups = [];
  return {
    id,
    get innerHTML() { return html; },
    set innerHTML(v) {
      html = v;
      groups = [...v.matchAll(/<div class="tag-group"[^>]*aria-label="([^"]*)"[^>]*data-group="(\w+)">([^]*?)<\/div>\s*<\/div>/g)].map(([, label, group, inner]) => {
        const g = node({ label, dataset: { group } });
        g.chips = [...inner.matchAll(/<button[^>]*data-value="(\w+)" aria-pressed="(true|false)">([^<]*)<\/button>/g)]
          .map(([, value, pressed, text]) => node({ dataset: { value }, textContent: text, attrs: { "aria-pressed": pressed }, closest: () => g }));
        g.querySelector = (sel) => (sel === '.tag-chip[aria-pressed="true"]' ? g.chips.find((c) => c.attrs["aria-pressed"] === "true") ?? null : null);
        return g;
      });
    },
    querySelectorAll(sel) {
      if (sel === ".tag-group") return groups;
      if (sel === ".tag-chip") return groups.flatMap((g) => g.chips);
      const m = /^\.tag-group\[data-group="(\w+)"\] \.tag-chip$/.exec(sel);
      if (m) return groups.find((g) => g.dataset.group === m[1]).chips;
      throw new Error(`selector not faked: ${sel}`);
    },
    // Test helpers: the chip with this value in this row, and what is pressed.
    chip(group, value) { return groups.find((g) => g.dataset.group === group).chips.find((c) => c.dataset.value === value); },
    pressed() {
      return Object.fromEntries(groups.map((g) => [g.dataset.group, g.chips.filter((c) => c.attrs["aria-pressed"] === "true").map((c) => c.dataset.value)]));
    },
  };
}

const BABIES = [
  { id: "baby-a", name: "Synthetic A", role: "parent", timezone: "UTC" },
  { id: "baby-b", name: "Synthetic B", role: "parent", timezone: "UTC" },
];

function sandbox() {
  const els = { "tags-chips": chipBox("tags-chips"), "manual-tags": chipBox("manual-tags") };
  const input = (name, value = "") => ({ name, value });
  const form = { start_at: input("start_at"), end_at: input("end_at"), notes: input("notes") };
  const $ = (id) => (id === "manual-form" ? form : (els[id] ||= { id, hidden: true, textContent: "", open: false, classList: fakeClassList(),
    showModal() { this.open = true; }, close() { this.open = false; } }));
  const storage = new Map();
  const calls = [], toasts = [];
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    $, t: (k, p) => (p ? `${k} ${JSON.stringify(p)}` : k),
    toast: (m, action) => toasts.push({ m, action }),
    undoMistap() {}, refreshStatus() {}, openLog() {},
    show() {}, refreshInviteCard() {}, refreshUnread() {}, checkPrompt() {}, renderDashboard() {}, setInterval: () => 1, clearInterval() {},
    syncTaps() { ctx.synced = (ctx.synced || 0) + 1; }, // the offline queue (#26) has its own tests
    isParent: () => ctx.state.baby?.role === "parent",
    store: { get: (k) => storage.get(k) ?? null, set: (k, v) => storage.set(k, String(v)) },
    state: { baby: BABIES[0], tagsFor: null, me: { id: "u1" }, loggingOut: false },
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    // The baby's clock is UTC here; the manual sheet's own time handling has its own tests.
    toBabyInput: (d) => new Date(d).toISOString().slice(0, 16),
    fromBabyInput: (v) => Date.parse(`${v}Z`),
    Date, Promise, JSON, Object, String, Boolean, Number, Error,
    // ``fail``: the next requests fail like an offline phone; ``hold``: they wait for release().
    fail: false, hold: false, held: [],
    api: (url, opts = {}) => {
      calls.push({ url, method: opts.method || "GET", body: opts.body, timeoutMs: opts.timeoutMs });
      if (ctx.hold) return new Promise((resolve, reject) => ctx.held.push({ resolve, reject }));
      return ctx.fail ? Promise.reject(Object.assign(new Error("Couldn't connect"), { status: 0 })) : Promise.resolve({});
    },
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  $("view-log").hidden = true;
  return { ctx, app: ctx.app, $, els, form, calls, toasts, storage };
}

const stopped = (over = {}) => ({ id: "s1", baby_id: "baby-a", start_at: "2026-12-01T10:00:00Z", end_at: "2026-12-01T11:00:00Z",
  duration_minutes: 60, notes: null, comment_count: 0, fell_asleep_where: null, fell_asleep_how: null, ...over });
/** deepEqual across the sandbox boundary (its objects have the sandbox's prototypes). */
const eq = (actual, expected, msg) => assert.deepEqual(JSON.parse(JSON.stringify(actual)), expected, msg);
const flush = () => new Promise((r) => setImmediate(r));

test("after WAKE UP the card offers the chips, and each tap saves that tag at once", async () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped(), true);
  assert.equal(w.$("tags-card").hidden, false);
  assert.match(w.$("tags-title").textContent, /tags\.title .*Synthetic A/);
  eq(w.els["tags-chips"].pressed(), { where: [], how: [] });
  assert.equal(w.$("tags-same").hidden, true, "nothing remembered yet");

  w.els["tags-chips"].chip("where", "crib").click();
  await flush();
  eq(w.els["tags-chips"].pressed(), { where: ["crib"], how: [] });
  eq(w.calls, [{ url: "/api/babies/baby-a/sleep/s1", method: "PATCH", body: { fell_asleep_where: "crib" }, timeoutMs: 10000 }]);

  // Another chip in the same row replaces it; the other row is untouched.
  w.els["tags-chips"].chip("where", "contact").click();
  w.els["tags-chips"].chip("how", "breast").click();
  await flush();
  eq(w.els["tags-chips"].pressed(), { where: ["contact"], how: ["breast"] });
  eq(w.calls.slice(1).map((c) => c.body), [{ fell_asleep_where: "contact" }, { fell_asleep_how: "breast" }]);

  // A tap on the pressed chip clears it (null).
  w.els["tags-chips"].chip("how", "breast").click();
  await flush();
  eq(w.els["tags-chips"].pressed(), { where: ["contact"], how: [] });
  eq(w.calls.at(-1).body, { fell_asleep_how: null });
});

test("the card saves on the sleep it was shown for, even after switching baby", async () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped(), true);
  w.ctx.state.baby = BABIES[1];
  w.els["tags-chips"].chip("how", "rocked").click();
  await flush();
  assert.equal(w.calls[0].url, "/api/babies/baby-a/sleep/s1");
});

test("no card after SLEEP, nor after a mistaken double tap; the ✕ hides it", () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped(), true);
  assert.equal(w.$("tags-card").hidden, false);
  w.app.toastLogged(false, { ...stopped({ id: "s2", end_at: null, duration_minutes: null }) }, true);
  assert.equal(w.$("tags-card").hidden, true, "a new sleep started: the card goes");
  w.app.toastLogged(true, stopped({ id: "s3", duration_minutes: 0.1 }), true);
  assert.equal(w.$("tags-card").hidden, true, "a seconds-long sleep offers Undo, not tags");
  assert.ok(w.toasts.at(-1).action, "the Undo is offered");
  // From the "Earlier…" sheet (no Undo) even a short sleep gets the card.
  w.app.toastLogged(true, stopped({ id: "s4", duration_minutes: 0.1 }), false);
  assert.equal(w.$("tags-card").hidden, false);
  w.app.offerSleepTags(null); // what the ✕ (and openMain) does
  assert.equal(w.$("tags-card").hidden, true);
  assert.equal(w.ctx.state.tagsFor, null);
});

test("'Same as last time' sends both remembered tags in one tap, per baby", async () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped(), true);
  w.els["tags-chips"].chip("where", "stroller").click();
  w.els["tags-chips"].chip("how", "on_their_own").click();
  await flush();

  w.app.toastLogged(true, stopped({ id: "s2" }), true);
  assert.equal(w.$("tags-same").hidden, false);
  assert.match(w.$("tags-same").textContent, /tags\.same .*tags\.where\.stroller · tags\.how\.on_their_own/);
  eq(w.els["tags-chips"].pressed(), { where: [], how: [] }, "nothing pressed until chosen");
  await w.app.onSameTags();
  eq(w.calls.at(-1), { url: "/api/babies/baby-a/sleep/s2", method: "PATCH",
    body: { fell_asleep_where: "stroller", fell_asleep_how: "on_their_own" }, timeoutMs: 10000 });
  eq(w.els["tags-chips"].pressed(), { where: ["stroller"], how: ["on_their_own"] });
  assert.equal(w.$("tags-same").hidden, true);

  // Clearing a tag doesn't forget the earlier choice.
  w.els["tags-chips"].chip("how", "on_their_own").click();
  await flush();
  assert.equal(JSON.parse(w.storage.get("sleepTags:baby-a")).how, "on_their_own");

  // Another baby has its own memory: nothing to offer yet.
  w.ctx.state.baby = BABIES[1];
  w.app.toastLogged(true, stopped({ id: "s9", baby_id: "baby-b" }), true);
  assert.equal(w.$("tags-same").hidden, true);

  // A sleep that already has tags (set on the other parent's phone) shows them, no offer.
  w.ctx.state.baby = BABIES[0];
  w.app.toastLogged(true, stopped({ id: "s3", fell_asleep_where: "car" }), true);
  eq(w.els["tags-chips"].pressed(), { where: ["car"], how: [] });
  assert.equal(w.$("tags-same").hidden, true);
});

test("a remembered value the app no longer knows is ignored", () => {
  const w = sandbox();
  w.storage.set("sleepTags:baby-a", JSON.stringify({ where: "sofa", how: "breast" }));
  w.app.toastLogged(true, stopped(), true);
  assert.match(w.$("tags-same").textContent, /"tags":"tags\.how\.breast"/);
  w.storage.set("sleepTags:baby-a", "not json");
  w.app.toastLogged(true, stopped(), true);
  assert.equal(w.$("tags-same").hidden, true);
});

test("the log text names the tags, and 'other' reads as other place / other way", () => {
  const w = sandbox();
  assert.equal(w.app.sleepTagsText(stopped()), "");
  assert.equal(w.app.sleepTagsText(stopped({ fell_asleep_where: "crib", fell_asleep_how: "breast" })), "tags.where.crib · tags.how.breast");
  assert.equal(w.app.sleepTagsText(stopped({ fell_asleep_how: "rocked" })), "tags.how.rocked");
  assert.equal(w.app.sleepTagsText(stopped({ fell_asleep_where: "other", fell_asleep_how: "other" })), "tags.logWhereOther · tags.logHowOther");
});

test("the edit sheet shows the sleep's tags and Save sends both; clearing sends null", async () => {
  const w = sandbox();
  const entry = stopped({ fell_asleep_where: "crib", fell_asleep_how: "breast" });
  w.ctx.state.log = { current: true, rows: [entry] }; // this week's newest sleep: its tags become "last time"
  w.app.openManual(entry);
  eq(w.els["manual-tags"].pressed(), { where: ["crib"], how: ["breast"] });
  w.els["manual-tags"].chip("how", "breast").click(); // clear
  w.els["manual-tags"].chip("where", "car").click();
  assert.equal(w.calls.length, 0, "the sheet saves only on Save");
  await w.app.onSaveManual({ preventDefault() {}, target: w.form });
  assert.equal(w.calls.length, 1);
  assert.equal(w.calls[0].method, "PATCH");
  assert.equal(w.calls[0].body.fell_asleep_where, "car");
  assert.equal(w.calls[0].body.fell_asleep_how, null);
  assert.equal(JSON.parse(w.storage.get("sleepTags:baby-a")).where, "car");
});

test("adding a sleep starts with no chips pressed and sends the ones chosen", async () => {
  const w = sandbox();
  w.storage.set("sleepTags:baby-a", JSON.stringify({ where: "crib", how: "breast" }));
  w.app.openManual();
  eq(w.els["manual-tags"].pressed(), { where: [], how: [] }, "nothing is saved without a tap");
  w.els["manual-tags"].chip("how", "rocked").click();
  await w.app.onSaveManual({ preventDefault() {}, target: w.form });
  assert.equal(w.calls[0].method, "POST");
  assert.equal(w.calls[0].body.fell_asleep_where, null);
  assert.equal(w.calls[0].body.fell_asleep_how, "rocked");
});

test("a failed save puts the chip back, says 'not saved' and remembers nothing", async () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped({ fell_asleep_how: "breast" }), true);
  w.ctx.fail = true;
  w.els["tags-chips"].chip("where", "crib").click();
  assert.deepEqual(w.els["tags-chips"].pressed().where, ["crib"], "pressed while saving");
  await flush();
  eq(w.els["tags-chips"].pressed(), { where: [], how: ["breast"] }, "back to what the server has");
  assert.equal(w.toasts.at(-1).m, "tags.notSaved");
  assert.equal(w.storage.get("sleepTags:baby-a"), undefined, "a choice that wasn't saved isn't remembered");
  // Clearing a saved tag that fails puts it back too.
  w.els["tags-chips"].chip("how", "breast").click();
  await flush();
  eq(w.els["tags-chips"].pressed(), { where: [], how: ["breast"] });
  // Tapping again once online saves it (a tap, not a clear).
  w.ctx.fail = false;
  w.els["tags-chips"].chip("where", "crib").click();
  await flush();
  eq(w.calls.at(-1).body, { fell_asleep_where: "crib" });
  assert.equal(JSON.parse(w.storage.get("sleepTags:baby-a")).where, "crib");
  eq(w.els["tags-chips"].pressed(), { where: ["crib"], how: ["breast"] });
});

test("'Same as last time' that fails releases both rows", async () => {
  const w = sandbox();
  w.storage.set("sleepTags:baby-a", JSON.stringify({ where: "car", how: "rocked" }));
  w.app.toastLogged(true, stopped(), true);
  w.ctx.fail = true;
  await w.app.onSameTags();
  eq(w.els["tags-chips"].pressed(), { where: [], how: [] });
  assert.equal(w.toasts.at(-1).m, "tags.notSaved");
});

test("saves go out one at a time, in tap order; a failure doesn't undo a later tap", async () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped(), true);
  w.ctx.hold = true;
  w.els["tags-chips"].chip("where", "crib").click();
  w.els["tags-chips"].chip("where", "car").click();
  await flush();
  assert.equal(w.calls.length, 1, "the second waits for the first answer");
  w.ctx.held.shift().reject(Object.assign(new Error("timeout"), { status: 0 }));
  await flush();
  assert.equal(w.calls.length, 2);
  eq(w.calls.map((c) => c.body.fell_asleep_where), ["crib", "car"]);
  eq(w.els["tags-chips"].pressed().where, ["car"], "the later tap still shows while it saves");
  w.ctx.held.shift().resolve({});
  await flush();
  eq(w.els["tags-chips"].pressed().where, ["car"]);
  assert.equal(JSON.parse(w.storage.get("sleepTags:baby-a")).where, "car");
});

// A save still on its way when the parent logs out (QA on #476): Log out has just deleted the
// baby's tags from the phone (#363), and the answer must not write them back.
for (const [when, after] of [
  ["during Log out (signing out)", (state) => { state.loggingOut = true; }],
  ["after Log out", (state) => { state.me = null; }],
  ["after Log out, once another person signed in", (state) => { state.me = { id: "u2" }; }],
]) {
  test(`a tag save confirmed ${when} isn't remembered`, async () => {
    const w = sandbox();
    w.app.toastLogged(true, stopped(), true);
    w.ctx.hold = true;
    w.els["tags-chips"].chip("where", "crib").click();
    await flush();
    after(w.ctx.state);
    w.ctx.held.shift().resolve({});
    await flush();
    assert.equal(w.storage.get("sleepTags:baby-a"), undefined);
  });
}

test("opening the main screen (baby switch, back from the log) hides the card", async () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped(), true);
  assert.equal(w.$("tags-card").hidden, false);
  await w.app.openMain();
  assert.equal(w.$("tags-card").hidden, true);
  assert.equal(w.ctx.state.tagsFor, null);
});

test("a consultant's Today (#309): no big button, links or chips, and no waiting taps sent", async () => {
  const w = sandbox();
  w.ctx.state.baby = { id: "baby-c", name: "Synthetic C", role: "consultant", timezone: "UTC" };
  await w.app.openMain();
  for (const id of ["big-btn", "earlier-btn", "manual-btn", "fix-start-btn"]) assert.equal(w.$(id).hidden, true, id);
  assert.equal(w.ctx.synced, undefined, "no taps sent from a consultant's Today");
  // A wake-up shown to a consultant (it can't happen from their screen) never offers chips.
  w.app.offerSleepTags(stopped({ baby_id: "baby-c" }));
  assert.equal(w.$("tags-card").hidden, true);
  assert.equal(w.ctx.state.tagsFor, null);
  eq(w.calls, []);

  // A parent's Today has them all again.
  w.ctx.state.baby = BABIES[0];
  await w.app.openMain();
  for (const id of ["big-btn", "earlier-btn", "manual-btn"]) assert.equal(w.$(id).hidden, false, id);
  // "Fix start time" only while asleep (#311): this baby's status isn't loaded here.
  assert.equal(w.$("fix-start-btn").hidden, true);
  assert.equal(w.ctx.synced, 1);
});

test("editing an older sleep doesn't change 'Same as last time'", async () => {
  const w = sandbox();
  const older = stopped({ id: "old", fell_asleep_where: "crib" });
  w.ctx.state.log = { current: true, rows: [stopped({ id: "newest" }), older] };
  w.app.openManual(older);
  w.els["manual-tags"].chip("where", "car").click();
  await w.app.onSaveManual({ preventDefault() {}, target: w.form });
  assert.equal(w.calls[0].body.fell_asleep_where, "car");
  assert.equal(w.storage.get("sleepTags:baby-a"), undefined);
});

test("editing the newest sleep of an earlier week doesn't change 'Same as last time' (#312)", async () => {
  const w = sandbox();
  const entry = stopped({ id: "week-ago" });
  // The log shows an earlier week: its newest sleep is not the baby's newest.
  w.ctx.state.log = { current: false, rows: [entry] };
  w.app.openManual(entry);
  w.els["manual-tags"].chip("where", "car").click();
  await w.app.onSaveManual({ preventDefault() {}, target: w.form });
  assert.equal(w.calls[0].body.fell_asleep_where, "car");
  assert.equal(w.storage.get("sleepTags:baby-a"), undefined);
});

test("after a saved tap, a failed one goes back to the saved chip, not to none", async () => {
  const w = sandbox();
  w.app.toastLogged(true, stopped(), true);
  w.els["tags-chips"].chip("where", "crib").click();
  await flush();
  w.ctx.fail = true;
  w.els["tags-chips"].chip("where", "car").click();
  await flush();
  eq(w.els["tags-chips"].pressed().where, ["crib"]);
  assert.equal(JSON.parse(w.storage.get("sleepTags:baby-a")).where, "crib");
  // "bottle" is one of the How chips (Yotam, 7 Dec: breast / bottle instead of fed).
  w.ctx.fail = false;
  w.els["tags-chips"].chip("how", "bottle").click();
  await flush();
  eq(w.calls.at(-1).body, { fell_asleep_how: "bottle" });
});

test("editing the newest finished sleep is remembered while the baby sleeps again", async () => {
  const w = sandbox();
  const justEnded = stopped({ id: "ended" });
  w.ctx.state.log = { current: true, rows: [stopped({ id: "running", end_at: null, duration_minutes: null }), justEnded] };
  w.app.openManual(justEnded);
  w.els["manual-tags"].chip("how", "bottle").click();
  await w.app.onSaveManual({ preventDefault() {}, target: w.form });
  assert.equal(JSON.parse(w.storage.get("sleepTags:baby-a")).how, "bottle");
});
