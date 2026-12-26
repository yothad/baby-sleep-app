// The offline queue for the big button (#26). Plain JS, no build step; imported by app.js.
//
// A SLEEP / WAKE UP tap that couldn't be sent (no connection, the server down) is kept on the
// phone, in localStorage, and sent later: when the phone is back online, when the app opens
// again, or on a timer. Only these two taps are ever queued, never an edit or a delete: an
// edit sent hours later could overwrite what the other parent fixed meanwhile.
//
// Each item keeps what the tap needs to be sent exactly as it was made:
//   - `at`: the phone's tap time (#16), so the sleep is logged when the parent tapped, not
//     when the phone got its connection back;
//   - `babyId`: the baby it was tapped for, so a baby switch meanwhile changes nothing;
//   - `userId`: the person signed in, so another account on the same phone never sends it;
//   - `sleepId` (WAKE UP only): the sleep the parent saw running, so the server refuses the
//     WAKE UP when another sleep is open by the time it syncs (the other parent ended that one
//     and started a new one meanwhile; Yotam on #231). Null when that sleep was itself still
//     waiting on the phone: the sync fills it in once that SLEEP is sent (syncQueue).
// Items are sent in the order they were tapped (a WAKE UP needs its SLEEP first).
//
// No duplicates, and no database column for it: the server refuses a start while the baby is
// already sleeping and a stop while not (409), and the app then checks whether that refusal is
// its own tap that already landed (a sleep starting or ending at exactly the tap time; see
// sendQueued in app.js). A tap the server refuses for real is taken off the queue and listed in
// DroppedTaps below, on the phone only, so the parent can see which taps weren't saved. This
// module holds only the logic that needs no page: tested in node (tests/js/tap_queue.test.cjs).

export const TAP_QUEUE_KEY = "tapQueue";

/** True for a stored item this version can send; anything else in storage is ignored. */
function isItem(x) {
  return Boolean(x) && typeof x === "object" && typeof x.id === "string" && typeof x.userId === "string"
    && typeof x.babyId === "string" && typeof x.isSleeping === "boolean" && typeof x.at === "string"
    && !Number.isNaN(Date.parse(x.at)) && (x.sleepId == null || typeof x.sleepId === "string");
}
/** Read a JSON list from ``store``; anything broken reads as empty. */
function readList(store, key) {
  let list;
  try { list = JSON.parse(store.get(key) ?? "[]"); } catch { return []; }
  return Array.isArray(list) ? list : [];
}
/** Write a JSON list to ``store``, removing the key when the list is empty. */
function writeList(store, key, list) {
  if (list.length) store.set(key, JSON.stringify(list));
  else store.del?.(key);
}
/** Remove every entry of ``userId`` from the list at ``key`` (Log out anyway, #261). Works on
 *  the raw list, not the valid items: an entry of theirs this version can't read goes too (the
 *  phone keeps nothing of theirs), and everyone else's entries are written back exactly as
 *  they were. */
function forgetUserIn(store, key, userId) {
  const list = readList(store, key);
  const rest = list.filter((x) => x?.userId !== userId);
  if (rest.length !== list.length) writeList(store, key, rest);
}
/** A new item id: random where the browser can, else time + random (old phones). */
function newId() {
  return globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

/** The waiting taps, kept in ``store`` (app.js's localStorage wrapper: get / set). Every call
 *  reads storage again, so another tab of the app (or a reload) sees the same list. */
export class TapQueue {
  constructor(store, key = TAP_QUEUE_KEY) {
    this.store = store;
    this.key = key;
  }
  /** Every valid item, oldest first. */
  all() { return readList(this.store, this.key).filter(isItem); }
  /** The items of one signed-in person, oldest first. */
  forUser(userId) { return this.all().filter((i) => i.userId === userId); }
  /** Keep a tap ({ userId, babyId, isSleeping, at, atLimit, sleepId }). Returns the stored item, or null
   *  when it couldn't be kept: no tap time (sent later it would be logged at the wrong time),
   *  or a phone that stores nothing (private mode, storage full). The caller then says "Not
   *  saved" as before rather than promising a sync that can't happen. */
  add({ userId, babyId, isSleeping, at, atLimit = false, sleepId = null }) {
    const item = { id: newId(), userId, babyId, isSleeping, at, atLimit: Boolean(atLimit),
      sleepId: isSleeping ? sleepId ?? null : null, queuedAt: new Date().toISOString() };
    if (!isItem(item)) return null;
    this.save([...this.all(), item]);
    return this.all().some((i) => i.id === item.id) ? item : null;
  }
  /** Take an item off the list (sent, or dropped). */
  remove(id) { this.save(this.all().filter((i) => i.id !== id)); }
  /** A waiting SLEEP was just sent and saved as sleep ``sleepId``: the next waiting tap of the
   *  same person and baby, when it is a WAKE UP that names no sleep yet, names this one. The
   *  parent saw that sleep running when they tapped WAKE UP, so the server may end only it. */
  nameSleep(userId, babyId, sleepId) {
    const list = this.all();
    const next = list.find((i) => i.userId === userId && i.babyId === babyId);
    if (!next || !next.isSleeping || next.sleepId || typeof sleepId !== "string") return;
    next.sleepId = sleepId;
    this.save(list);
  }
  save(list) { writeList(this.store, this.key, list); }
  /** Log out anyway (#261): delete this person's waiting taps, for all their babies. */
  forgetUser(userId) { forgetUserIn(this.store, this.key, userId); }
}

export const DROPPED_TAPS_KEY = "droppedTaps";
// Taps listed per person and baby: enough to see what happened, never a growing log.
export const DROPPED_TAPS_MAX = 5;

/** A stored dropped tap this version can show. */
function isDropped(x) {
  return Boolean(x) && typeof x === "object" && typeof x.userId === "string" && typeof x.babyId === "string"
    && typeof x.isSleeping === "boolean" && typeof x.at === "string" && !Number.isNaN(Date.parse(x.at))
    && typeof x.kind === "string";
}

/** Waiting taps the server refused for real (Yotam on #231, question a): kept on this phone
 *  only, never sent anywhere, so the main screen can say "1 tap not saved: see the log" with
 *  each tap's time and kind until the parent dismisses it. At most DROPPED_TAPS_MAX per person
 *  and baby (the oldest go first). */
export class DroppedTaps {
  constructor(store, key = DROPPED_TAPS_KEY) {
    this.store = store;
    this.key = key;
  }
  all() { return readList(this.store, this.key).filter(isDropped); }
  /** One person's dropped taps for one baby, oldest first. */
  forBaby(userId, babyId) { return this.all().filter((x) => x.userId === userId && x.babyId === babyId); }
  /** List a dropped queue item, with why it was dropped (syncQueue's kind). */
  add(item, kind) {
    const entry = { userId: item.userId, babyId: item.babyId, isSleeping: item.isSleeping, at: item.at, kind };
    if (!isDropped(entry)) return;
    const list = [...this.all(), entry];
    const mine = list.filter((x) => x.userId === entry.userId && x.babyId === entry.babyId);
    // Over the cap: forget this person's oldest entries for this baby; other lists stay.
    const oldest = new Set(mine.slice(0, Math.max(mine.length - DROPPED_TAPS_MAX, 0)));
    writeList(this.store, this.key, list.filter((x) => !oldest.has(x)));
  }
  /** The parent dismissed the notice: forget this person's list for this baby. */
  dismiss(userId, babyId) {
    writeList(this.store, this.key, this.all().filter((x) => !(x.userId === userId && x.babyId === babyId)));
  }
  /** Log out (#261): forget this person's lists, for all their babies. */
  forgetUser(userId) { forgetUserIn(this.store, this.key, userId); }
}

/** The status the main screen shows for a baby with taps still waiting: the last waiting tap
 *  decides (SLEEP waiting: asleep since its time, so the button offers WAKE UP; WAKE UP
 *  waiting: awake since its time). ``status`` is the server's (or null when it failed to load);
 *  ``items`` are that baby's waiting taps, oldest first. Nothing waiting: ``status`` unchanged.
 *  The sleep the server hasn't seen has no id and no automatic-stop time (so no "end it at the
 *  automatic stop time?" question for it). */
export function projectStatus(status, items) {
  const last = items.at(-1);
  if (!last) return status;
  const base = status ?? { is_sleeping: false, current: null, last_woke_at: null, auto_stop_at: null };
  return last.isSleeping
    ? { ...base, is_sleeping: false, current: null, last_woke_at: last.at, auto_stop_at: null }
    : { ...base, is_sleeping: true, current: { id: null, start_at: last.at }, auto_stop_at: null };
}

/** The status to keep for ``babyId`` after a sync, until the server's status loads (#263).
 *  ``status`` is the one on screen, projected from the waiting taps, so after a sync that
 *  dropped one of this baby's taps it may come from that tap (a dropped SLEEP's "Asleep
 *  since …"): it is forgotten, and only the taps this sync saved for the baby count (the last
 *  one decides, like projectStatus), else null (the caller then says the status didn't load).
 *  Taps still waiting are added by the caller (withQueued). No tap of this baby dropped:
 *  ``status`` as it is. ``result`` is syncQueue's. */
export function statusAfterSync(status, babyId, { sent, dropped }) {
  if (!dropped.some(({ item }) => item.babyId === babyId)) return status;
  return projectStatus(null, sent.filter((item) => item.babyId === babyId));
}

/** Why a refused item is dropped, for its message: "access" (403/404: access ended or the
 *  baby is gone), "otherSleep" (a WAKE UP that names a sleep while another one is open now:
 *  the server's code different_sleep_open), "future" (the server's clock says the tap time is still ahead: a phone clock
 *  that runs fast; never resent without a time, which would log it at the sync time), or
 *  "refused" (any other real answer, e.g. a 409 that isn't this tap having landed, a 422).
 *  null: not a real answer (no connection, a server error, signed out with 401, too many
 *  requests with 429), so the item stays and is tried again later. */
export function dropKind(e, futureMessages) {
  const status = e?.status ?? 0;
  if (status === 0 || status >= 500 || status === 401 || status === 429) return null;
  if (status === 403 || status === 404) return "access";
  if (status === 409 && e.code === "different_sleep_open") return "otherSleep";
  if (futureMessages.includes(e.message)) return "future";
  return "refused";
}

/** Send ``userId``'s waiting taps, oldest first, with ``send(item)`` (app.js: POST start/stop,
 *  and a 409 that is this tap having landed counts as sent; returns the saved sleep). A SLEEP
 *  sent names its sleep for the WAKE UP waiting right behind it (TapQueue.nameSleep). Stops at the first temporary
 *  failure, keeping that item and the rest for the next try (sending a later one first would
 *  break the order). A real refusal drops the item and goes on. Returns { sent, dropped:
 *  [{ item, kind }], waiting } (waiting: this person's items still kept).
 *  ``isCurrent(item)``: whether the person who tapped is still the one signed in. A request
 *  goes out with whoever is signed in at that moment, so once someone else has signed in
 *  (a sign-out and sign-in during a sync, QA on #231) nothing more is sent, and a refusal
 *  that arrives then is not held against the item: it stays for its own person. */
export async function syncQueue(queue, userId, send, futureMessages, isCurrent = () => true) {
  const sent = [], dropped = [];
  const tried = new Set();
  for (let item = queue.forUser(userId)[0]; item && !tried.has(item.id); item = queue.forUser(userId)[0]) {
    // An item seen twice was not removed (storage refused the write): stop, don't loop.
    if (!isCurrent(item)) break;
    tried.add(item.id);
    let saved = null;
    try {
      saved = await send(item);
      sent.push(item);
    } catch (e) {
      const kind = isCurrent(item) ? dropKind(e, futureMessages) : null;
      if (!kind) break;
      dropped.push({ item, kind });
    }
    queue.remove(item.id);
    if (!item.isSleeping && saved?.id != null) queue.nameSleep(userId, item.babyId, String(saved.id));
  }
  return { sent, dropped, waiting: queue.forUser(userId).length };
}
