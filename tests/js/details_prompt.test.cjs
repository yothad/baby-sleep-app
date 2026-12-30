// "Tell us about {baby}" (#455 slice 2), run in node with the real babiesToAskAbout,
// checkDetailsPrompt, onDetailsClosed and mainScreenBusy from app.js, a fake page, a fake
// phone store and a fake server. It checks who is asked (parents only, the baby on screen
// first, babies already saved or put off today left out) and when nothing opens (a tap being
// saved, an open sheet, another screen, offline, a server error).
// The browser runs are tests/e2e/test_details_popup.py.
// Run by tests/test_details_prompt.py (skipped where node is missing).

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");

const { topLevel, constLine } = require("./helpers.cjs");

const CODE = [
  constLine("latestRequest"),
  constLine("detailsKnownSaved"),
  constLine("detailsLaterKey"),
  "let detailsSheet = null;",
  ...["startRequest", "mainScreenBusy", "babiesToAskAbout", "checkDetailsPrompt", "onDetailsClosed"].map(topLevel),
  "globalThis.app = { babiesToAskAbout, checkDetailsPrompt, onDetailsClosed, detailsKnownSaved,",
  "  openSheet: (s) => { detailsSheet = s; } };",
].join("\n");

// Noon UTC on 10 Dec 2026; the babies' timezone is UTC, so the sleep day is 2026-12-10
// until 07:00 on the 11th.
const NOON = Date.parse("2026-12-10T12:00:00Z");
const LIOR = { id: "lior", name: "Lior", role: "parent", has_access: true, timezone: "UTC" };
const MAYA = { id: "maya", name: "Maya", role: "parent", has_access: true, timezone: "UTC" };
const ENDED = { id: "ended", name: "Ended", role: "consultant", has_access: false, timezone: "UTC" };
const COACHED = { id: "coached", name: "Coached", role: "consultant", has_access: true, timezone: "UTC" };

/** A sandbox with ``baby`` on screen and ``babies`` in /api/me; ``saved``: ids whose details
 *  the server has saved. ``opened`` collects the babies the pop-up opened for. */
function sandbox({ baby = LIOR, babies = [LIOR], saved = [], fail = false, during = null } = {}) {
  const stored = new Map();
  const asked = [];
  const opened = [];
  const page = { mainHidden: false, dialogOpen: false };
  const ctx = {
    $: (id) => ({ hidden: id === "view-main" ? page.mainHidden : false }),
    document: { querySelector: (sel) => (sel === "dialog[open]" && page.dialogOpen ? {} : null) },
    navigator: { onLine: true },
    state: { baby, me: { babies }, tap: null, logChanges: 0 },
    store: { get: (k) => stored.get(k) ?? null, set: (k, v) => stored.set(k, v) },
    isParent: () => baby.role === "parent",
    sleepDayOf: (ms) => new Date(ms - 7 * 3600e3).toISOString().slice(0, 10),
    Date: { now: () => NOON },
    api: async (path) => {
      asked.push(path);
      during?.(ctx.state); // something that happens while the request is on its way
      if (fail) throw Object.assign(new Error("offline"), { status: 0 });
      const id = path.split("/")[3];
      return { sex: null, saved_at: saved.includes(id) ? "2026-12-01T10:00:00Z" : null };
    },
    showDetailsSheet: (b, d, opts) => { opened.push({ id: b.id, ...opts }); page.dialogOpen = true; },
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { ...ctx.app, ctx, stored, asked, opened, page };
}

test("a parent is asked about the baby on screen", async () => {
  const s = sandbox();
  await s.checkDetailsPrompt();
  assert.deepEqual(s.opened, [{ id: "lior", ask: true, parent: true }]);
});

test("the baby on screen first, then the other babies where the person is a parent", () => {
  const s = sandbox();
  const order = s.babiesToAskAbout(MAYA, [LIOR, ENDED, COACHED, MAYA], () => null, NOON);
  assert.deepEqual(Array.from(order, (b) => b.id), ["maya", "lior"]);
});

test("a baby already saved is skipped and the next one is asked, without asking twice", async () => {
  const s = sandbox({ babies: [LIOR, MAYA], saved: ["lior"] });
  await s.checkDetailsPrompt();
  assert.deepEqual(s.opened.map((o) => o.id), ["maya"]);
  assert.ok(s.detailsKnownSaved.has("lior"));
  s.page.dialogOpen = false;
  s.asked.length = 0;
  await s.checkDetailsPrompt();
  assert.deepEqual(s.asked, ["/api/babies/maya/details"]); // Lior isn't asked about again
});

test("nothing opens when every baby is saved", async () => {
  const s = sandbox({ babies: [LIOR, MAYA], saved: ["lior", "maya"] });
  await s.checkDetailsPrompt();
  assert.deepEqual(s.opened, []);
});

test("a consultant is never asked", async () => {
  const s = sandbox({ baby: COACHED, babies: [COACHED] });
  await s.checkDetailsPrompt();
  assert.deepEqual(s.asked, []);
  assert.deepEqual(s.opened, []);
});

for (const [what, busy] of [
  ["a tap is still being saved", (s) => { s.ctx.state.tap = { at: NOON }; }],
  ["a sheet is open", (s) => { s.page.dialogOpen = true; }],
  ["Today isn't shown (another screen, the invitation)", (s) => { s.page.mainHidden = true; }],
  ["the phone is offline", (s) => { s.ctx.navigator.onLine = false; }],
]) {
  test(`nothing is asked while ${what}`, async () => {
    const s = sandbox();
    busy(s);
    await s.checkDetailsPrompt();
    assert.deepEqual(s.asked, []);
    assert.deepEqual(s.opened, []);
  });
}

test("a server error opens nothing (it waits for the next check)", async () => {
  const s = sandbox({ fail: true });
  await s.checkDetailsPrompt();
  assert.deepEqual(s.opened, []);
});

// QA on #486 (S4): a tap saved while the details were on their way changes the screen under
// the pop-up; dropped like the questions about the log, it waits for the next check.
test("a tap saved while the details load opens nothing", async () => {
  const s = sandbox({ during: (state) => { state.logChanges += 1; } });
  await s.checkDetailsPrompt();
  assert.deepEqual(s.opened, []);
});

// Security on #486: the person signed out and someone else signed in on the phone while the
// details were on their way (the baby on screen can be the same one, a shared baby): the
// first person's other baby must not be shown to them.
test("another person signed in while the details load: nothing opens", async () => {
  const s = sandbox({ during: (state) => { state.me = { babies: [LIOR] }; } });
  await s.checkDetailsPrompt();
  assert.deepEqual(s.opened, []);
});

test("Not now puts the baby off for its sleep day and asks about the next baby", async () => {
  const s = sandbox({ babies: [LIOR, MAYA] });
  await s.checkDetailsPrompt();
  assert.deepEqual(s.opened.map((o) => o.id), ["lior"]);
  s.openSheet({ baby: LIOR, ask: true, saved: false });
  s.page.dialogOpen = false;
  s.onDetailsClosed();
  assert.equal(s.stored.get("detailsLater:lior"), "2026-12-10");
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(s.opened.map((o) => o.id), ["lior", "maya"]);
});

test("after Save nothing is put off", () => {
  const s = sandbox();
  s.openSheet({ baby: LIOR, ask: true, saved: true });
  s.onDetailsClosed();
  assert.equal(s.stored.get("detailsLater:lior"), undefined);
});

test("closing More's Baby details sheet puts nothing off", () => {
  const s = sandbox();
  s.openSheet({ baby: LIOR, ask: false, saved: false });
  s.onDetailsClosed();
  assert.equal(s.stored.size, 0);
});

test("put off today: not asked again until 07:00 the next morning", () => {
  const s = sandbox();
  const later = () => "2026-12-10";
  // Array.from: the sandbox's arrays come from another realm, which deepEqual tells apart.
  const at = (iso) => Array.from(s.babiesToAskAbout(LIOR, [LIOR], later, Date.parse(iso)), (b) => b.id);
  assert.deepEqual(at("2026-12-10T23:00:00Z"), []);
  assert.deepEqual(at("2026-12-11T06:59:00Z"), []); // a night waking: the same sleep day
  assert.deepEqual(at("2026-12-11T07:00:00Z"), ["lior"]);
});

// QA on #486 (S4): Save reads the form before its first request. The form is shared: on a slow
// connection, "Not now" can open the next baby's pop-up in it before the re-check answers,
// and the first baby must still be saved with what was typed for it.
test("a stalled Save sends the form as it was at the tap, not the next baby's", async () => {
  const fields = { sex: "girl", milk: "", feeding: "", solids: "", note: "Lior's note" };
  const form = {
    elements: Object.fromEntries(Object.keys(fields).map((k) => [k, { value: fields[k] }])),
    querySelector: () => ({ disabled: false }),
  };
  const sent = [], sexSaved = [];
  const ctx = {
    $: () => ({ open: true, textContent: "", close() {} }), // the sheet closes after the save
    babySexSaved: (id, sex) => sexSaved.push([id, sex]), // rewords Hebrew texts (#549)
    busy: () => {},
    toast: () => {},
    t: (k) => k,
    api: async (path, opts) => {
      if (opts?.method === "PUT") { sent.push({ path, body: opts.body }); return {}; }
      // The re-check stalls; meanwhile "Not now" opened Maya's blank pop-up in the same form.
      for (const el of Object.values(form.elements)) el.value = "";
      return { saved_at: null };
    },
  };
  vm.createContext(ctx);
  vm.runInContext([
    constLine("detailsKnownSaved"),
    "let detailsOpening = 1;",
    "let detailsSheet = { baby: { id: 'lior' }, ask: true, saved: false };",
    ...["detailsFromForm", "showSheetError", "answeredMeanwhile", "onSaveDetails"].map(topLevel),
    "globalThis.onSaveDetails = onSaveDetails;",
  ].join("\n"), ctx);
  await ctx.onSaveDetails({ preventDefault: () => {}, target: form });
  assert.equal(sent.length, 1);
  assert.equal(sent[0].path, "/api/babies/lior/details");
  assert.deepEqual({ ...sent[0].body }, { sex: "girl", milk: null, feeding: null, solids: null, note: "Lior's note" });
  assert.deepEqual(sexSaved, [["lior", "girl"]], "the sheet's baby and the sex that was sent");
});
