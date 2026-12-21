// The invite card on Today only speaks for the baby on screen (#257), run in node with the
// real refreshInviteCard and startRequest from app.js, a fake page and a fake server that
// holds every /members request until the test answers it. It checks that a late answer (or
// error) for the baby shown before a switch, or from an older call for the same baby, changes
// nothing: not the card (shown, text, role), not its "pending" state, not state.members.
// The browser runs are tests/e2e/test_invite_card_switch.py.
// Run by tests/test_invite_card_stale.py (skipped where node is missing).

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");

const { topLevel, constLine } = require("./helpers.cjs");

const CODE = [
  constLine("latestRequest"),
  ...["startRequest", "refreshInviteCard"].map(topLevel),
  "globalThis.app = { refreshInviteCard };",
].join("\n");

const ADA = { id: "ada", role: "parent" };
const BEN = { id: "ben", role: "parent" };
// Ada: only this parent, so "Invite your partner". Ben: two parents and a consultant, no card.
const MEMBERS = {
  ada: { members: [{ role: "parent", has_access: true }], invitations: [], can_invite_parent: true, can_invite_consultant: true },
  ben: {
    members: [{ role: "parent", has_access: true }, { role: "parent", has_access: true }, { role: "consultant", has_access: true }],
    invitations: [], can_invite_parent: false, can_invite_consultant: false,
  },
};

/** A page element with just what refreshInviteCard touches. */
function element(id) {
  const classes = new Set(["nudge"]);
  return {
    id, hidden: true, textContent: "", dataset: {},
    classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c) },
  };
}

/** A sandbox with Ada selected and her card on screen; ``held`` collects /members requests. */
function sandbox() {
  const els = {};
  const held = [];
  const ctx = {
    $: (id) => (els[id] ||= element(id)),
    t: (k) => k,
    isParent: () => true,
    store: { get: () => null },
    state: { baby: ADA, members: null },
    babyPath: (p) => `/api/babies/${ctx.state.baby.id}${p}`,
    api: (url) => new Promise((resolve, reject) => held.push({ url, resolve, reject })),
    Map, Promise,
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { ctx, held, card: ctx.$("invite-card"), text: ctx.$("invite-card-text") };
}

const settle = () => new Promise((r) => setImmediate(r));
const answer = async (req) => { req.resolve(MEMBERS[req.url.split("/")[3]]); await settle(); };

test("Ada's late members after switching to Ben don't show her card on Ben", async () => {
  const { ctx, held, card } = sandbox();
  ctx.app.refreshInviteCard(); // Ada's, slow
  ctx.state.baby = BEN;
  ctx.app.refreshInviteCard(); // Ben's, slow too
  await answer(held[0]);
  assert.equal(card.hidden, true);
  assert.equal(card.classList.contains("pending"), true, "Ben's wait goes on");
  assert.equal(ctx.state.members, null, "Ada's members are not kept for Ben");
  await answer(held[1]);
  assert.equal(card.hidden, true);
  assert.equal(card.classList.contains("pending"), false);
  assert.equal(ctx.state.members, MEMBERS.ben);
});

test("Ben's late members keep Ada's card pending until her own answer", async () => {
  const { ctx, held, card, text } = sandbox();
  ctx.state.baby = BEN;
  ctx.app.refreshInviteCard();
  ctx.state.baby = ADA;
  ctx.app.refreshInviteCard();
  await answer(held[0]);
  assert.equal(card.classList.contains("pending"), true);
  await answer(held[1]);
  assert.equal(card.classList.contains("pending"), false);
  assert.equal(card.hidden, false);
  assert.equal(text.textContent, "main.invitePartner");
  assert.equal(card.dataset.role, "parent");
});

test("a late failure for the previous baby doesn't hide the selected baby's card", async () => {
  const { ctx, held, card } = sandbox();
  ctx.state.baby = BEN;
  ctx.app.refreshInviteCard();
  ctx.state.baby = ADA;
  ctx.app.refreshInviteCard();
  await answer(held[1]);
  assert.equal(card.hidden, false);
  held[0].reject(new Error("Not found"));
  await settle();
  assert.equal(card.hidden, false);
  assert.equal(card.dataset.role, "parent");
});

test("an older call for the same baby is ignored too", async () => {
  const { ctx, held, card } = sandbox();
  ctx.app.refreshInviteCard();
  ctx.app.refreshInviteCard(); // e.g. the Family sheet closed meanwhile
  held[0].reject(new Error("Couldn't connect"));
  await settle();
  assert.equal(card.classList.contains("pending"), true, "the newer call is still waiting");
  await answer(held[1]);
  assert.equal(card.hidden, false);
});
