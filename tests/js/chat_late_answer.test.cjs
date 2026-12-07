// A chat answer that arrives after Back + reopening the chat (#102), run in node.
//
// The parent sends a question, taps Back before the answer arrives, and opens the chat again,
// for the same baby or after switching baby. openChat() replaces the chat list, so the old
// question's "typing" bubble is gone when its answer arrives. Before the fix, app.js then
// threw ("Cannot set properties of null (setting 'outerHTML')"), wrote that raw message into the
// error line and put the old question back in the text box of the chat now shown, where Send
// would ask it again with a new request id, or for the other baby.
//
// This loads the real chat functions from app.js (openChat, onChatSend, askChat, ...) into a
// sandbox with a small fake chat screen (a list whose innerHTML replaces its children, like the
// DOM), a fake api() whose answers the test releases by hand, and two synthetic babies. It checks:
//   - a late answer or a late error never touches another visit's chat: no error line, nothing
//     put back in the text box, no "not sent" bubble, the Send button stays usable;
//   - nothing is ever sent (or resent, or checked) for the other baby;
//   - for the same baby, the answered question shows once, and is never sent again;
//   - a slow history from a visit already left doesn't replace the current one, or fail into it;
//   - Send waits while the history loads (#148), so a question sent then can't be wiped;
//   - in a single visit, answers and failures still show as before.
// Run by tests/test_chat_late_answer.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `function name` / `async function name` / `class name` in app.js, from
 * its first line to the first `}` at the start of a line (app.js's layout). `optional`: return ""
 * when it doesn't exist, so this file still runs (and fails on behaviour) against older app.js. */
function topLevel(kind, name, optional = false) {
  const start = new RegExp(`^(?:async\\s+)?${kind}\\s+${name}\\b`, "m").exec(APP_JS);
  if (!start && optional) return "";
  assert.ok(start, `${name} not found in app.js`);
  // A one-line function (`function busy(btn, on) { ... }`) ends on its own line.
  const line = APP_JS.slice(start.index, APP_JS.indexOf("\n", start.index));
  if (line.endsWith("}") && line.split("{").length === line.split("}").length) return line;
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}
/** A one-line top-level `const name = ...;` from app.js. */
function constLine(name) {
  const m = new RegExp(`^const ${name} = .*;$`, "m").exec(APP_JS);
  assert.ok(m, `const ${name} not found in app.js`);
  return m[0];
}

const CODE = [
  topLevel("class", "ApiError"),
  topLevel("function", "busy"),
  constLine("latestRequest"),
  topLevel("function", "startRequest"),
  constLine("babyPath"),
  constLine("CHAT_RETRY_DELAY_MS"),
  constLine("CHAT_RESEND_STATUSES"),
  constLine("CHAT_ANSWERING_POLL_MS"),
  constLine("CHAT_ANSWERING_MAX_WAIT_MS"),
  constLine("newChatRequestId"),
  constLine("hasVisibleText"),
  topLevel("function", "startChatVisit", true),
  topLevel("function", "openChat"),
  topLevel("function", "savedChatTurn"),
  topLevel("function", "askChat"),
  topLevel("function", "markChatFailed"),
  topLevel("function", "showLateChatTurn", true),
  topLevel("function", "onChatSend"),
  "globalThis.app = { ApiError, openChat, onChatSend };",
].join("\n");

const BABY_A = { id: "aaaaaaaa-0000-4000-8000-000000000001", name: "Synthetic A" };
const BABY_B = { id: "bbbbbbbb-0000-4000-8000-000000000002", name: "Synthetic B" };

/** Parse the bubbles app.js writes (`<div class="chat-msg ...">text</div>`, `<p class="empty">`). */
function parse(html) {
  const out = [];
  for (const m of html.matchAll(/<(div|p) class="([^"]*)"([^>]*)>(.*?)<\/\1>/gs)) {
    out.push({ cls: m[2], id: (/id="([^"]+)"/.exec(m[3]) || [])[1] || null, text: m[4] });
  }
  return out;
}

/** The chat list: enough of the DOM for app.js, including the parts that matter here: setting
 * innerHTML detaches the old children, and setting outerHTML on a detached element throws (as
 * in browsers). */
function fakeChatList() {
  const list = { children: [] };
  const element = ({ cls, id, text }) => {
    const el = {
      cls, id, text, dataset: {}, parent: null,
      classList: { add: (c) => { el.cls += ` ${c}`; } },
      insertAdjacentHTML: (_pos, html) => { el.text += html.replace(/<[^>]+>/g, ""); },
      remove() { if (el.parent) { el.parent.children.splice(el.parent.children.indexOf(el), 1); el.parent = null; } },
      set outerHTML(html) {
        if (!el.parent) throw new Error("This element has no parent node.");
        const i = el.parent.children.indexOf(el);
        const made = parse(html).map((p) => { const n = element(p); n.parent = el.parent; return n; });
        el.parent.children.splice(i, 1, ...made);
        el.parent = null;
      },
    };
    return el;
  };
  const matches = (el, sel) => sel.split(".").filter(Boolean).every((c) => el.cls.split(" ").includes(c));
  // Getters and setters copied with defineProperties (Object.assign would call them once).
  Object.defineProperties(list, Object.getOwnPropertyDescriptors({
    set innerHTML(html) {
      for (const c of list.children) c.parent = null;
      list.children = parse(html).map((p) => { const n = element(p); n.parent = list; return n; });
    },
    insertAdjacentHTML: (_pos, html) => { for (const p of parse(html)) { const n = element(p); n.parent = list; list.children.push(n); } },
    querySelector: (sel) => list.children.find((c) => matches(c, sel)) || null,
    querySelectorAll: (sel) => list.children.filter((c) => matches(c, sel)),
    get lastElementChild() { return list.children.at(-1); },
    texts: () => list.children.map((c) => c.text),
  }));
  return list;
}

/** A promise the test resolves or rejects by hand: a server answer that is "still on its way". */
function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}
const settle = () => new Promise((r) => setTimeout(r, 0)); // let the app's awaits run

/**
 * A sandbox with the app's chat code, two babies and a fake server.
 * `history[babyId]`: the saved messages GET /chat returns. Every request is recorded in
 * `calls`; a POST /chat waits until the test calls `answer(turnOrStatus)` for it.
 */
function sandbox() {
  const list = fakeChatList();
  const view = { hidden: true };
  const error = { textContent: "" };
  const button = { disabled: false };
  const form = { message: { value: "" }, querySelector: () => button };
  const history = { [BABY_A.id]: [], [BABY_B.id]: [] };
  const calls = [];
  const pendingPosts = [];
  const pendingGets = [];
  let holdHistory = false;
  let nextId = 1;
  const ctx = {
    state: { baby: BABY_A, chatIds: null },
    t: (k) => k,
    wait: async () => {},
    chatBubble: (m) => `<div class="chat-msg ${m.role === "user" ? "user" : "assistant"}">${m.content}</div>`,
    scrollChatToEnd: () => {},
    show: (v) => { view.hidden = v !== "chat"; },
    $: (id) => ({ "chat-list": list, "chat-error": error, "view-chat": view, "chat-form": form })[id]
      || list.children.find((c) => c.id === id) || null,
    crypto: { randomUUID: () => `00000000-0000-4000-8000-${String(nextId++).padStart(12, "0")}` },
    Date, Promise, JSON, Set, Map, Error, Boolean,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  const babyOf = (url) => url.split("/")[3];
  ctx.api = async (url, opts = {}) => {
    calls.push({ method: opts.method || "GET", baby: babyOf(url), body: opts.body && JSON.parse(JSON.stringify(opts.body)) });
    if (!opts.method) {
      const rows = history[babyOf(url)].slice();
      if (!holdHistory) return rows;
      const d = deferred();
      pendingGets.push({ ...d, rows });
      return d.promise;
    }
    const d = deferred();
    pendingPosts.push({ ...d, baby: babyOf(url), body: opts.body });
    return d.promise;
  };
  /** The server saves the oldest waiting question's turn in that baby's history, but its
   * response is still on its way (released by the next `answer()`). */
  const serverSaves = () => {
    const p = pendingPosts[0];
    assert.ok(p, "no question is waiting for an answer");
    const question = { id: `q${nextId++}`, role: "user", content: p.body.message };
    const reply = { id: `a${nextId++}`, role: "assistant", content: `Answer to: ${p.body.message}` };
    history[p.baby].push(question, reply);
    p.turn = { question, answer: reply };
  };
  /** The oldest waiting POST gets its answer: a saved turn (also added to that baby's history,
   * as the server saves it before answering), or an HTTP status to fail with. */
  const answer = async (statusOrNothing) => {
    if (typeof statusOrNothing === "number") {
      const p = pendingPosts.shift();
      assert.ok(p, "no question is waiting for an answer");
      p.reject(new ctx.app.ApiError(`HTTP ${statusOrNothing}`, statusOrNothing));
    } else {
      if (!pendingPosts[0]?.turn) serverSaves();
      const p = pendingPosts.shift();
      p.resolve(p.turn);
    }
    for (let i = 0; i < 5; i++) await settle();
  };
  const open = async () => { await ctx.app.openChat(); await settle(); };
  const back = () => ctx.show("main");
  const switchTo = (baby) => { ctx.state.baby = baby; };
  /** Type `text` and tap Send. Doesn't wait for the answer (the server holds it). */
  const send = async (text) => {
    form.message.value = text;
    const sent = ctx.app.onChatSend({ preventDefault() {}, target: form });
    await settle();
    return sent;
  };
  return {
    ctx, list, view, error, button, form, history, calls, pendingGets, serverSaves, answer, open, back, switchTo, send,
    holdHistory: (on) => { holdHistory = on; },
    posts: () => calls.filter((c) => c.method === "POST"),
  };
}

/** Nothing from the late question shows in the chat now on screen. */
function assertUntouched(s, question, label) {
  assert.equal(s.error.textContent, "", `${label}: the error line shows "${s.error.textContent}"`);
  assert.equal(s.form.message.value, "", `${label}: the text box was refilled with "${s.form.message.value}"`);
  assert.equal(s.list.querySelectorAll(".chat-msg.failed").length, 0, `${label}: a "not sent" bubble shows`);
  assert.equal(s.button.disabled, false, `${label}: Send is disabled`);
  if (question) assert.ok(!s.list.texts().some((x) => x.includes(question)), `${label}: the question shows in this chat`);
}

test("answer after Back + switching baby: the other baby's chat is untouched", async () => {
  const s = sandbox();
  await s.open();
  const sent = s.send("Late question about A");
  s.back(); s.switchTo(BABY_B); await s.open();
  await s.answer();
  await sent;
  assertUntouched(s, "Late question about A", "after the answer");
  // Tapping Send now sends nothing (the box is empty), so B is never asked A's question.
  await s.send("");
  assert.equal(s.posts().length, 1);
  assert.equal(s.posts()[0].baby, BABY_A.id);
  // B's chat still works, with a new id.
  const next = s.send("A question about B");
  await s.answer(); await next;
  assert.deepEqual(s.list.texts(), ["A question about B", "Answer to: A question about B"]);
  assert.equal(s.posts()[1].baby, BABY_B.id);
  assert.notEqual(s.posts()[1].body.request_id, s.posts()[0].body.request_id);
});

for (const status of [429, 504, 0]) {
  test(`a ${status || "network"} failure after Back + switching baby says nothing and refills nothing`, async () => {
    const s = sandbox();
    await s.open();
    const sent = s.send("Late question about A");
    s.back(); s.switchTo(BABY_B); await s.open();
    await s.answer(status);
    await sent;
    assertUntouched(s, "Late question about A", `after the ${status} failure`);
    // The check after an unclear failure (504 / no response) looked at A's history, not B's.
    assert.ok(s.calls.filter((c) => c.method === "POST").every((c) => c.baby === BABY_A.id));
    assert.equal(s.calls.filter((c) => c.baby === BABY_B.id).length, 1, "only B's own history load went to B");
  });
}

test("a late 504 while the other baby's history still loads: the check reads the question's own baby's chat", async () => {
  // The check after an unclear failure uses the ids of the visit the question was sent in
  // (`chat.ids`), not `state.chatIds`, which is the new visit's (null while B loads). With
  // the new visit's, it would give up before reading A's history (review on #142).
  const s = sandbox();
  await s.open();
  const sent = s.send("Late question about A");
  s.back(); s.switchTo(BABY_B);
  s.holdHistory(true);
  const openingB = s.open(); // B's history is still loading: state.chatIds is null
  s.holdHistory(false);
  s.serverSaves(); // the server saved A's turn, then the answer was lost (504)
  const aGets = () => s.calls.filter((c) => c.method === "GET" && c.baby === BABY_A.id).length;
  assert.equal(aGets(), 1, "A's history was loaded once, when A's chat opened");
  await s.answer(504);
  await sent;
  assert.equal(aGets(), 2, "after the 504, the app looked in A's history for the saved turn");
  const get = s.pendingGets.shift();
  get.resolve(get.rows); await openingB; await settle();
  assertUntouched(s, "Late question about A", "B's chat after A's late 504");
});

test("the automatic resend after a 500 still goes to the baby the question was for", async () => {
  const s = sandbox();
  await s.open();
  const sent = s.send("Late question about A");
  s.back(); s.switchTo(BABY_B); await s.open();
  await s.answer(500); // nothing saved: askChat sends once more, with the same id
  assert.equal(s.posts().length, 2);
  assert.equal(s.posts()[1].baby, BABY_A.id, "the resend went to the other baby");
  assert.equal(s.posts()[1].body.request_id, s.posts()[0].body.request_id);
  await s.answer();
  await sent;
  assertUntouched(s, "Late question about A", "after the resend's answer");
});

test("same baby reopened before the answer was saved: the answered question shows once", async () => {
  const s = sandbox();
  await s.open();
  const sent = s.send("Late question");
  s.back(); await s.open(); // the history loads before the answer is saved
  assert.deepEqual(s.list.texts().filter((x) => x.includes("Late question")), []);
  await s.answer();
  await sent;
  assertUntouched(s, null, "same baby");
  assert.deepEqual(s.list.texts(), ["Late question", "Answer to: Late question"]);
  // It was answered once and is never sent again.
  await s.send("");
  assert.equal(s.posts().length, 1);
  // Opening the chat once more shows it once (from the server).
  s.back(); await s.open();
  assert.deepEqual(s.list.texts(), ["Late question", "Answer to: Late question"]);
});

test("same baby reopened after the answer was saved: it isn't shown twice", async () => {
  const s = sandbox();
  await s.open();
  s.holdHistory(true);
  const sent = s.send("Late question");
  s.back();
  const reopened = s.open(); // history request on its way...
  await s.answer(); // ...the answer is saved and arrives first
  const get = s.pendingGets.shift();
  get.resolve(s.history[BABY_A.id].slice()); // the history includes the saved turn
  await reopened; await sent; await settle();
  assertUntouched(s, null, "same baby");
  assert.deepEqual(s.list.texts(), ["Late question", "Answer to: Late question"]);
});

test("same baby reopened: the history already has the saved turn when the old answer arrives", async () => {
  // The order the duplicate check is for: the server saves the turn, the reopened chat's
  // history returns it, and only then does the old question's response arrive.
  const s = sandbox();
  await s.open();
  const sent = s.send("Late question");
  s.back();
  s.holdHistory(true);
  const reopened = s.open();
  s.serverSaves();
  const get = s.pendingGets.shift();
  get.resolve(s.history[BABY_A.id].slice());
  await reopened; await settle();
  assert.deepEqual(s.list.texts(), ["Late question", "Answer to: Late question"]);
  await s.answer(); await sent; // the same saved turn, now from the old POST
  assertUntouched(s, null, "same baby");
  assert.deepEqual(s.list.texts(), ["Late question", "Answer to: Late question"], "the turn shows twice");
  assert.equal(s.posts().length, 1);
});

test("a newer question waiting in the reopened chat keeps its own bubble and answer", async () => {
  const s = sandbox();
  await s.open();
  const first = s.send("First question");
  s.back(); await s.open();
  const second = s.send("Second question");
  await s.answer(); await first; // the first answer arrives while the second waits
  assert.deepEqual(s.list.texts(), ["Second question", "chat.typing"], "the late answer replaced the new typing bubble");
  assert.equal(s.button.disabled, true, "the late answer re-enabled Send while the new question waits");
  await s.answer(); await second;
  assert.deepEqual(s.list.texts(), ["Second question", "Answer to: Second question"]);
  assertUntouched(s, null, "after both answers");
});

test("Back without reopening, then a late failure: nothing is put back when the chat opens again", async () => {
  const s = sandbox();
  await s.open();
  const sent = s.send("Late question about A");
  s.back();
  await s.answer(503); await s.answer(503); // the resend fails too
  await sent;
  s.switchTo(BABY_B); await s.open();
  assertUntouched(s, "Late question about A", "after reopening");
});

test("a slow history from a visit already left doesn't replace the current chat", async () => {
  const s = sandbox();
  s.history[BABY_A.id].push({ id: "old1", role: "user", content: "A's saved question" });
  s.holdHistory(true);
  const firstOpen = s.open(); // A's history is slow
  s.back(); s.switchTo(BABY_B);
  const secondOpen = s.open();
  const [a, b] = s.pendingGets.splice(0);
  b.resolve(b.rows); await secondOpen;
  a.resolve(a.rows); await firstOpen; await settle();
  assert.ok(!s.list.texts().includes("A's saved question"), "A's history replaced B's chat");
  assert.deepEqual(s.list.texts(), ["chat.empty"]);
});

test("a slow history from a visit already left that then fails doesn't touch the current chat", async () => {
  const s = sandbox();
  s.history[BABY_B.id].push({ id: "b1", role: "user", content: "B's saved question" });
  s.holdHistory(true);
  const firstOpen = s.open(); // A's history is slow, and will fail
  s.back(); s.switchTo(BABY_B);
  const secondOpen = s.open();
  const [a, b] = s.pendingGets.splice(0);
  b.resolve(b.rows); await secondOpen;
  a.reject(new s.ctx.app.ApiError("common.err.network", 0)); await firstOpen; await settle();
  assert.equal(s.error.textContent, "", "A's failed history wrote into B's error line");
  assert.deepEqual(s.list.texts(), ["B's saved question"], "A's failed history cleared B's chat");
  assert.equal(s.button.disabled, false);
});

test("#148: Send waits while the history loads, so a question can't be wiped by it", async () => {
  const s = sandbox();
  s.history[BABY_A.id].push({ id: "old1", role: "user", content: "Saved question" }, { id: "old2", role: "assistant", content: "Saved answer" });
  s.holdHistory(true);
  const opening = s.open();
  assert.equal(s.button.disabled, true, "Send is usable while the history loads");
  // Enter (requestSubmit) still submits the form: nothing is sent, the text stays in the box.
  // Not awaited: without the guard its POST would wait for an answer forever, and the test
  // would hang (node reports it as cancelled) instead of failing here (review on #142).
  s.send("During load");
  await settle();
  assert.equal(s.posts().length, 0, "a question was sent while the history loads");
  assert.equal(s.form.message.value, "During load");
  const get = s.pendingGets.shift();
  get.resolve(get.rows); await opening; await settle();
  assert.equal(s.button.disabled, false, "Send stays disabled after the history loaded");
  s.holdHistory(false);
  const sent = s.send(s.form.message.value);
  await s.answer(); await sent;
  assertUntouched(s, null, "after the answer");
  assert.deepEqual(s.list.texts(), ["Saved question", "Saved answer", "During load", "Answer to: During load"]);
  assert.equal(s.posts().length, 1);
});

test("#148: if the history fails to load, Send works again", async () => {
  const s = sandbox();
  s.holdHistory(true);
  const opening = s.open();
  assert.equal(s.button.disabled, true);
  s.pendingGets.shift().reject(new s.ctx.app.ApiError("common.err.network", 0));
  await opening; await settle();
  assert.equal(s.error.textContent, "common.err.network");
  assert.equal(s.button.disabled, false, "Send stays disabled after the history failed");
});

test("#148: reopening while an earlier visit's question waits, Send is disabled only while loading", async () => {
  const s = sandbox();
  await s.open();
  const sent = s.send("Late question");
  s.back(); s.holdHistory(true);
  const reopened = s.open();
  assert.equal(s.button.disabled, true);
  const get = s.pendingGets.shift();
  get.resolve(get.rows); await reopened; await settle();
  assert.equal(s.button.disabled, false, "the earlier visit's question still holds Send");
  await s.answer(); await sent;
  assert.equal(s.button.disabled, false);
});

test("in one visit, an answer and a failure still show as before", async () => {
  const s = sandbox();
  await s.open();
  const ok = s.send("Any tips?");
  await s.answer(); await ok;
  assert.deepEqual(s.list.texts(), ["Any tips?", "Answer to: Any tips?"]);
  assert.equal(s.button.disabled, false);
  const bad = s.send("Another one?");
  await s.answer(429); await bad;
  assert.equal(s.error.textContent, "chat.err.limit");
  assert.equal(s.form.message.value, "Another one?", "the failed question goes back in the box");
  assert.equal(s.list.querySelectorAll(".chat-msg.failed").length, 1);
  assert.equal(s.button.disabled, false);
});
