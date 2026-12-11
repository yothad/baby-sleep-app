// The offline queue (#26), run in node: src/baby_sleep/static/tapqueue.js.
//
// A SLEEP / WAKE UP tap that couldn't be sent is kept on the phone (localStorage) and sent
// later, in order, with its own tap time. These tests check the queue on its own:
//   - items are kept in the order they were tapped, with their baby, person and tap time,
//     and survive a reload (a new TapQueue on the same storage);
//   - broken or foreign entries in storage are ignored, and a phone that can't store
//     anything (private mode) says so instead of pretending the tap was kept;
//   - the status the screen shows: the last waiting tap for that baby decides SLEEP / WAKE UP;
//   - syncing sends the items in order, stops at the first temporary failure (and keeps it
//     and everything after it), and drops an item the server refuses for a real reason
//     (403/404 access ended, a time in the future, another 409 / 422), saying which kind;
//   - only the signed-in person's items are sent; another person's stay;
//   - a 401 (signed out) or a 429 (too many requests) keeps the item for later;
//   - once another person is signed in (a sign-out and sign-in during a sync), nothing more
//     is sent and nothing is dropped: the rest stays for the person who tapped (QA on #231).
// The app's side (when a tap is queued, the status line, the sync triggers) is in
// tap_time_retry.test.cjs; the real browser in tests/e2e/test_offline_queue.py.
// Run by tests/test_offline_queue.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const QUEUE_JS = pathToFileURL(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "tapqueue.js")).href;
const FUTURE = ["Start time cannot be in the future", "Wake-up time cannot be in the future"];

/** The app's `store` (app.js) over a plain object; `broken`: a phone that stores nothing. */
function memoryStore({ broken = false } = {}) {
  const data = {};
  return {
    data,
    get: (k) => (k in data ? data[k] : null),
    set: (k, v) => { if (!broken) data[k] = String(v); },
    del: (k) => { delete data[k]; },
  };
}
/** An error like app.js's ApiError: a message and an HTTP status (0: no answer). */
const apiError = (message, status) => Object.assign(new Error(message), { status });
const tap = (over = {}) => ({ userId: "u1", babyId: "baby-a", isSleeping: false, at: "2026-12-07T01:12:00.250Z", atLimit: false, ...over });

let mod;
test.before(async () => { mod = await import(QUEUE_JS); });

test("items keep their order, baby, person and tap time, and survive a reload", () => {
  const store = memoryStore();
  const q = new mod.TapQueue(store);
  const a = q.add(tap());
  const b = q.add(tap({ babyId: "baby-b", isSleeping: false, at: "2026-12-07T01:20:00.000Z" }));
  const c = q.add(tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z", atLimit: true }));
  assert.ok(a.id && b.id && c.id && new Set([a.id, b.id, c.id]).size === 3, "each item has its own id");
  const again = new mod.TapQueue(store); // the app reopened
  const items = again.forUser("u1");
  assert.deepEqual(items.map((i) => [i.babyId, i.isSleeping, i.at, i.atLimit]), [
    ["baby-a", false, "2026-12-07T01:12:00.250Z", false],
    ["baby-b", false, "2026-12-07T01:20:00.000Z", false],
    ["baby-a", true, "2026-12-07T02:00:00.000Z", true],
  ]);
  again.remove(b.id);
  assert.deepEqual(new mod.TapQueue(store).forUser("u1").map((i) => i.id), [a.id, c.id]);
});

test("another person's items are kept but never listed for this one", () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap({ userId: "u2" }));
  q.add(tap());
  assert.equal(q.forUser("u1").length, 1);
  assert.equal(q.forUser("u2").length, 1);
  assert.equal(q.all().length, 2);
});

test("broken or unknown entries in storage are ignored, not thrown", () => {
  const store = memoryStore();
  store.set(mod.TAP_QUEUE_KEY, "not json");
  assert.deepEqual(new mod.TapQueue(store).all(), []);
  store.set(mod.TAP_QUEUE_KEY, JSON.stringify({ not: "a list" }));
  assert.deepEqual(new mod.TapQueue(store).all(), []);
  store.set(mod.TAP_QUEUE_KEY, JSON.stringify([
    { id: "1", userId: "u1", babyId: "baby-a", isSleeping: false, at: "2026-12-07T01:12:00.250Z" },
    { id: "2", userId: "u1", babyId: "baby-a", isSleeping: "yes", at: "2026-12-07T01:12:00.250Z" },
    { id: "3", userId: "u1", babyId: "baby-a", isSleeping: true, at: "not a time" },
    null, 7,
  ]));
  assert.deepEqual(new mod.TapQueue(store).all().map((i) => i.id), ["1"]);
});

test("a phone that can't store anything: add() says so (null), nothing is listed", () => {
  const q = new mod.TapQueue(memoryStore({ broken: true }));
  assert.equal(q.add(tap()), null);
  assert.deepEqual(q.all(), []);
});

test("a tap without a time is never queued (it would be logged at the wrong time later)", () => {
  const q = new mod.TapQueue(memoryStore());
  assert.equal(q.add(tap({ at: null })), null);
  assert.deepEqual(q.all(), []);
});

test("the status on screen: the last waiting tap for the baby decides SLEEP / WAKE UP", () => {
  const awake = { is_sleeping: false, current: null, last_woke_at: "2026-12-06T18:00:00Z", auto_stop_at: null };
  assert.equal(mod.projectStatus(awake, []), awake, "nothing waiting: the server's status as it is");
  const sleeping = mod.projectStatus(awake, [tap()]);
  assert.equal(sleeping.is_sleeping, true);
  assert.equal(sleeping.current.start_at, "2026-12-07T01:12:00.250Z");
  assert.equal(sleeping.current.id, null);
  assert.equal(sleeping.auto_stop_at, null, "no automatic-stop question for a sleep the server hasn't seen");
  const woke = mod.projectStatus(awake, [tap(), tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" })]);
  assert.equal(woke.is_sleeping, false);
  assert.equal(woke.current, null);
  assert.equal(woke.last_woke_at, "2026-12-07T02:00:00.000Z");
  // Without a status (it failed to load), the waiting taps alone still give one.
  assert.equal(mod.projectStatus(null, [tap()]).is_sleeping, true);
  assert.equal(mod.projectStatus(null, []), null);
  // Applying it twice changes nothing (the screen may project an already projected status).
  assert.deepEqual(mod.projectStatus(sleeping, [tap()]), sleeping);
});

test("sync sends the items in order, removes each one sent, and counts what is left", async () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap());
  q.add(tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" }));
  const sent = [];
  const result = await mod.syncQueue(q, "u1", async (item) => { sent.push([item.isSleeping, item.at]); }, FUTURE);
  assert.deepEqual(sent, [[false, "2026-12-07T01:12:00.250Z"], [true, "2026-12-07T02:00:00.000Z"]]);
  assert.equal(result.sent.length, 2);
  assert.deepEqual(result.dropped, []);
  assert.equal(result.waiting, 0);
  assert.deepEqual(q.all(), []);
});

for (const [status, label] of [[0, "no answer"], [503, "a server error"], [429, "too many requests"], [401, "signed out"]]) {
  test(`sync stops at ${label}: that item and everything after it stay, in order`, async () => {
    const q = new mod.TapQueue(memoryStore());
    const first = q.add(tap());
    const second = q.add(tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" }));
    let calls = 0;
    const result = await mod.syncQueue(q, "u1", async () => { calls++; throw apiError("x", status); }, FUTURE);
    assert.equal(calls, 1, "nothing after the failed one is tried (it would be out of order)");
    assert.equal(result.waiting, 2);
    assert.deepEqual(q.all().map((i) => i.id), [first.id, second.id]);
  });
}

for (const [status, message, kind] of [
  [403, "No access to this baby", "access"],
  [404, "Baby not found", "access"],
  [409, FUTURE[0], "future"],
  [409, FUTURE[1], "future"],
  [422, "Input should be a valid datetime", "refused"],
  [409, "Baby is already sleeping", "refused"],
]) {
  test(`a ${status} "${message}" drops the item as "${kind}" and goes on with the next`, async () => {
    const q = new mod.TapQueue(memoryStore());
    q.add(tap());
    q.add(tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" }));
    let n = 0;
    const result = await mod.syncQueue(q, "u1", async () => { if (n++ === 0) throw apiError(message, status); }, FUTURE);
    assert.deepEqual(result.dropped.map((d) => [d.kind, d.item.at]), [[kind, "2026-12-07T01:12:00.250Z"]]);
    assert.equal(result.sent.length, 1);
    assert.deepEqual(q.all(), []);
  });
}

test("sync sends only this person's items", async () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap({ userId: "u2" }));
  q.add(tap());
  const sent = [];
  const result = await mod.syncQueue(q, "u1", async (item) => { sent.push(item.userId); }, FUTURE);
  assert.deepEqual(sent, ["u1"]);
  assert.equal(result.waiting, 0);
  assert.deepEqual(q.all().map((i) => i.userId), ["u2"]);
});

test("a tap queued while syncing is sent in the same run, after the others", async () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap());
  const sent = [];
  await mod.syncQueue(q, "u1", async (item) => {
    sent.push(item.at);
    if (sent.length === 1) q.add(tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" }));
  }, FUTURE);
  assert.deepEqual(sent, ["2026-12-07T01:12:00.250Z", "2026-12-07T02:00:00.000Z"]);
});

test("a storage that won't remove an item can't make sync loop forever", async () => {
  const store = memoryStore();
  const q = new mod.TapQueue(store);
  q.add(tap());
  q.remove = () => {}; // removing fails silently (storage full or blocked)
  let calls = 0;
  const result = await mod.syncQueue(q, "u1", async () => { calls++; }, FUTURE);
  assert.equal(calls, 1);
  assert.equal(result.waiting, 1);
});

test("an item is not sent once someone else has signed in (QA on #231)", async () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap({ userId: "A" }));
  q.add(tap({ userId: "A", isSleeping: true, at: "2026-12-07T02:00:00.000Z" }));
  let me = "A";
  const sentAs = [];
  // The first request is in flight when A signs out and B signs in.
  const send = async () => { sentAs.push(me); me = "B"; };
  const result = await mod.syncQueue(q, "A", send, FUTURE, (item) => me === item.userId);
  assert.deepEqual(sentAs, ["A"], "nothing is sent as B");
  assert.equal(result.sent.length, 1);
  assert.deepEqual(q.forUser("A").map((i) => i.isSleeping), [true], "A's WAKE UP is still waiting");
});

test("a refusal that arrives after another person signed in is not a reason to drop (QA on #231)", async () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap({ userId: "A" }));
  let me = "A";
  // B's sign-in happened while the request (or its 401 resend) was out: B's 404 says nothing about A.
  const send = async () => { me = "B"; throw apiError("Baby not found", 404); };
  const result = await mod.syncQueue(q, "A", send, FUTURE, (item) => me === item.userId);
  assert.deepEqual(result.dropped, []);
  assert.equal(q.forUser("A").length, 1);
});
