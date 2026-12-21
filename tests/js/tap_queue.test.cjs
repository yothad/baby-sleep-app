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

test("after a sync that dropped a tap of this baby, nothing of the dropped tap stays on screen (#263)", () => {
  const sleep = tap(); // SLEEP at 01:12
  const wake = tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" }); // WAKE UP at 02:00
  const fromDropped = mod.projectStatus(null, [sleep]); // "Asleep since 01:12", from the waiting SLEEP
  // The SLEEP was refused: no status is known any more (the caller shows "Couldn't load").
  assert.equal(mod.statusAfterSync(fromDropped, "baby-a", { sent: [], dropped: [{ item: sleep, kind: "access" }] }), null);
  // A dropped WAKE UP: no "Awake since 02:00" either.
  const awakeFromDropped = mod.projectStatus(null, [sleep, wake]);
  assert.equal(mod.statusAfterSync(awakeFromDropped, "baby-a", { sent: [], dropped: [{ item: wake, kind: "otherSleep" }] }), null);
  // A tap saved in the same sync still shows: the SLEEP saved, its WAKE UP refused.
  const saved = mod.statusAfterSync(awakeFromDropped, "baby-a", { sent: [sleep], dropped: [{ item: wake, kind: "refused" }] });
  assert.equal(saved.is_sleeping, true);
  assert.equal(saved.current.start_at, sleep.at);
  // Nothing of this baby dropped (only another baby's, or nothing at all): the status as it was.
  const other = tap({ babyId: "baby-b" });
  assert.equal(mod.statusAfterSync(fromDropped, "baby-a", { sent: [], dropped: [{ item: other, kind: "access" }] }), fromDropped);
  assert.equal(mod.statusAfterSync(fromDropped, "baby-a", { sent: [sleep], dropped: [] }), fromDropped);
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

// ---------- a waiting WAKE UP names the sleep it saw (Yotam on #231, question c) ----------

test("a WAKE UP keeps the id of the sleep the parent saw; old items without one still load", () => {
  const store = memoryStore();
  const q = new mod.TapQueue(store);
  q.add(tap({ isSleeping: true, sleepId: "s1" }));
  q.add(tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" })); // seen sleep was itself waiting
  assert.deepEqual(new mod.TapQueue(store).forUser("u1").map((i) => i.sleepId), ["s1", null]);
  // An item stored by the previous version has no sleepId at all.
  store.set(mod.TAP_QUEUE_KEY, JSON.stringify([
    { id: "1", userId: "u1", babyId: "baby-a", isSleeping: true, at: "2026-12-07T01:12:00.250Z" },
    { id: "2", userId: "u1", babyId: "baby-a", isSleeping: true, at: "2026-12-07T01:12:00.250Z", sleepId: 7 },
  ]));
  assert.deepEqual(new mod.TapQueue(store).all().map((i) => i.id), ["1"], "a sleepId that isn't text is not ours");
});

test("a SLEEP sent by the sync names its sleep for the WAKE UP waiting behind it", async () => {
  const store = memoryStore();
  const q = new mod.TapQueue(store);
  q.add(tap());
  q.add(tap({ babyId: "baby-b" })); // another baby's SLEEP in between
  q.add(tap({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" }));
  const sent = [];
  let n = 0;
  // The WAKE UP fails (no answer) on this sync: the id must still be there next time.
  const send = async (item) => {
    sent.push([item.babyId, item.isSleeping, item.sleepId ?? null]);
    if (item.isSleeping) throw apiError("x", 0);
    return { id: `new-${++n}` };
  };
  await mod.syncQueue(q, "u1", send, FUTURE);
  assert.deepEqual(sent, [["baby-a", false, null], ["baby-b", false, null], ["baby-a", true, "new-1"]]);
  assert.equal(new mod.TapQueue(store).forUser("u1")[0].sleepId, "new-1", "kept on the phone");
});

test("a WAKE UP that already names a sleep keeps it", async () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap({ isSleeping: true, sleepId: "seen" }));
  const sent = [];
  await mod.syncQueue(q, "u1", async (item) => { sent.push(item.sleepId); return { id: "other" }; }, FUTURE);
  assert.deepEqual(sent, ["seen"]);
});

test("a 409 different_sleep_open drops the WAKE UP as \"otherSleep\"", async () => {
  const q = new mod.TapQueue(memoryStore());
  q.add(tap({ isSleeping: true, sleepId: "s1" }));
  const refused = Object.assign(apiError("A different sleep is running now", 409), { code: "different_sleep_open" });
  const result = await mod.syncQueue(q, "u1", async () => { throw refused; }, FUTURE);
  assert.deepEqual(result.dropped.map((d) => d.kind), ["otherSleep"]);
  assert.deepEqual(q.all(), []);
});

// ---------- dropped taps, listed on the phone only (Yotam on #231, question a) ----------

const dropped = (over = {}) => ({ item: { id: "x", ...tap(over) }, kind: "refused" });

test("dropped taps are kept per person and baby, newest last, and survive a reload", () => {
  const store = memoryStore();
  const d = new mod.DroppedTaps(store);
  d.add(dropped().item, "refused");
  d.add(dropped({ isSleeping: true, at: "2026-12-07T02:00:00.000Z" }).item, "otherSleep");
  d.add(dropped({ babyId: "baby-b" }).item, "access");
  d.add(dropped({ userId: "u2" }).item, "future");
  const again = new mod.DroppedTaps(store);
  assert.deepEqual(again.forBaby("u1", "baby-a").map((x) => [x.isSleeping, x.at, x.kind]), [
    [false, "2026-12-07T01:12:00.250Z", "refused"],
    [true, "2026-12-07T02:00:00.000Z", "otherSleep"],
  ]);
  assert.equal(again.forBaby("u1", "baby-b").length, 1);
  assert.equal(again.forBaby("u2", "baby-a").length, 1);
  assert.deepEqual(Object.keys(again.forBaby("u1", "baby-a")[0]).sort(),
    ["at", "babyId", "isSleeping", "kind", "userId"], "only what the notice shows");
});

test("at most a few dropped taps per person and baby: the oldest go first", () => {
  const d = new mod.DroppedTaps(memoryStore());
  for (let i = 0; i < mod.DROPPED_TAPS_MAX + 3; i++) {
    d.add(dropped({ at: new Date(Date.UTC(2026, 11, 7, 1, i)).toISOString() }).item, "refused");
  }
  d.add(dropped({ babyId: "baby-b" }).item, "refused");
  const kept = d.forBaby("u1", "baby-a");
  assert.equal(kept.length, mod.DROPPED_TAPS_MAX);
  assert.equal(kept.at(-1).at, new Date(Date.UTC(2026, 11, 7, 1, mod.DROPPED_TAPS_MAX + 2)).toISOString());
  assert.equal(d.forBaby("u1", "baby-b").length, 1, "another baby's list has its own cap");
});

test("dismiss clears one person's list for one baby only", () => {
  const d = new mod.DroppedTaps(memoryStore());
  d.add(dropped().item, "refused");
  d.add(dropped({ babyId: "baby-b" }).item, "refused");
  d.add(dropped({ userId: "u2" }).item, "refused");
  d.dismiss("u1", "baby-a");
  assert.deepEqual(d.forBaby("u1", "baby-a"), []);
  assert.equal(d.forBaby("u1", "baby-b").length, 1);
  assert.equal(d.forBaby("u2", "baby-a").length, 1);
});

test("broken dropped-taps storage is ignored, and a phone that stores nothing doesn't throw", () => {
  const store = memoryStore();
  store.set(mod.DROPPED_TAPS_KEY, "not json");
  assert.deepEqual(new mod.DroppedTaps(store).forBaby("u1", "baby-a"), []);
  store.set(mod.DROPPED_TAPS_KEY, JSON.stringify([{ userId: "u1", babyId: "baby-a", isSleeping: false, at: "bad", kind: "refused" }, 3]));
  assert.deepEqual(new mod.DroppedTaps(store).forBaby("u1", "baby-a"), []);
  const none = new mod.DroppedTaps(memoryStore({ broken: true }));
  none.add(dropped().item, "refused");
  assert.deepEqual(none.forBaby("u1", "baby-a"), []);
});

// ---------- Log out anyway: one person's taps forgotten on this phone (#261) ----------

test("forgetUser removes one person's waiting taps, for every baby, and nothing else", () => {
  const store = memoryStore();
  const q = new mod.TapQueue(store);
  q.add(tap());
  q.add(tap({ userId: "u2", at: "2026-12-07T01:15:00.000Z" }));
  q.add(tap({ babyId: "baby-b", isSleeping: true, at: "2026-12-07T01:20:00.000Z" }));
  q.add(tap({ userId: "u2", babyId: "baby-b", isSleeping: true, at: "2026-12-07T01:30:00.000Z" }));
  const theirs = JSON.stringify(JSON.parse(store.data[mod.TAP_QUEUE_KEY]).filter((i) => i.userId === "u2"));
  q.forgetUser("u1");
  assert.deepEqual(q.forUser("u1"), [], "every baby's waiting taps of that person");
  assert.equal(store.data[mod.TAP_QUEUE_KEY], theirs, "the other person's items, byte for byte");
  q.forgetUser("u2");
  assert.ok(!(mod.TAP_QUEUE_KEY in store.data), "an empty queue leaves no key behind");
});

test("forgetUser also removes that person's entries this version can't read", () => {
  const store = memoryStore();
  const foreign = { userId: "u2", note: "from a later version" };
  store.set(mod.TAP_QUEUE_KEY, JSON.stringify([{ userId: "u1", babyId: "baby-a", at: "bad" }, foreign, 7]));
  new mod.TapQueue(store).forgetUser("u1");
  assert.equal(store.data[mod.TAP_QUEUE_KEY], JSON.stringify([foreign, 7]), "nothing of u1's stays; the rest as it was");
});

test("DroppedTaps.forgetUser clears one person's not-saved list, for every baby", () => {
  const store = memoryStore();
  const d = new mod.DroppedTaps(store);
  d.add(dropped().item, "refused");
  d.add(dropped({ babyId: "baby-b" }).item, "access");
  d.add(dropped({ userId: "u2" }).item, "future");
  const theirs = JSON.stringify(JSON.parse(store.data[mod.DROPPED_TAPS_KEY]).filter((x) => x.userId === "u2"));
  d.forgetUser("u1");
  assert.deepEqual([...d.forBaby("u1", "baby-a"), ...d.forBaby("u1", "baby-b")], []);
  assert.equal(store.data[mod.DROPPED_TAPS_KEY], theirs, "the other person's list, byte for byte");
  d.forgetUser("u2");
  assert.ok(!(mod.DROPPED_TAPS_KEY in store.data));
});

test("forgetUser with nothing stored, or on a phone that stores nothing, doesn't throw", () => {
  new mod.TapQueue(memoryStore()).forgetUser("u1");
  new mod.DroppedTaps(memoryStore()).forgetUser("u1");
  new mod.TapQueue(memoryStore({ broken: true })).forgetUser("u1");
});
