// The chat request id in app.js (#71), run in node with a stubbed crypto.randomUUID.
//
// Real browsers on localhost and https always have crypto.randomUUID, so a local run never
// exercises the missing case, and the server tests can't see how the phone picks the id.
// This loads the real chat functions from app.js (onChatSend, askChat, markChatFailed,
// newChatRequestId) into a small sandbox with a fake chat list, a fake api() and a fake
// crypto, and checks:
//   - every new question gets a fresh id, straight from crypto.randomUUID (a valid v4 UUID);
//   - every resend of the same question (automatic 500 resend, 409 checks, "Try again",
//     retyping the failed text) reuses its id; different questions never share one;
//   - the id never comes from the text, the time or a counter;
//   - without crypto.randomUUID the question is sent with no request_id, and Send still works.
// Run by tests/test_chat_request_id_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const nodeCrypto = require("node:crypto");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");
const V4 = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/** Source of a top-level `function name` / `async function name` / `class name` in app.js: from
 * its first line to the first `}` at the start of a line (app.js's layout, as in
 * tests/test_translations.py `_function_span`). */
function topLevel(kind, name) {
  const start = new RegExp(`^(?:async\\s+)?${kind}\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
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
  constLine("CHAT_RETRY_DELAY_MS"),
  constLine("CHAT_RESEND_STATUSES"),
  constLine("CHAT_ANSWERING_POLL_MS"),
  constLine("CHAT_ANSWERING_MAX_WAIT_MS"),
  constLine("newChatRequestId"),
  constLine("hasVisibleText"),
  topLevel("function", "savedChatTurn"),
  topLevel("function", "askChat"),
  topLevel("function", "markChatFailed"),
  topLevel("function", "onChatSend"),
  "globalThis.app = { ApiError, newChatRequestId, askChat, onChatSend };",
].join("\n");

/** A tiny stand-in for the chat list: just what onChatSend and markChatFailed touch. */
function fakeChatList() {
  const children = [];
  const element = (html) => {
    const el = {
      html,
      id: (/id="([^"]+)"/.exec(html) || [])[1] || null,
      dataset: {},
      failed: false,
      classList: { add: (c) => { if (c === "failed") el.failed = true; } },
      insertAdjacentHTML() {},
      remove() { const i = children.indexOf(el); if (i >= 0) children.splice(i, 1); },
      set outerHTML(v) { el.html = v; el.id = null; },
    };
    return el;
  };
  return {
    children,
    querySelector: () => null,
    querySelectorAll: (sel) => (sel === ".chat-msg.failed" ? children.filter((c) => c.failed) : []),
    insertAdjacentHTML: (_pos, html) => children.push(element(html)),
    get lastElementChild() { return children[children.length - 1]; },
  };
}

/**
 * A sandbox running the app.js chat code.
 * `crypto`: the browser's crypto object (or undefined). `respond(body, n)`: the fake server for
 * POST /chat; returns a turn, or throws `{ status }` (made into an ApiError). Every POST body is
 * recorded as it would go over the wire (JSON).
 */
function sandbox({ crypto, respond, clock }) {
  const list = fakeChatList();
  const error = { textContent: "" };
  const posts = [];
  let nextId = 1;
  const ctx = {
    crypto,
    // One chat visit that never ends (the visit rules are tested in chat_late_answer.test.cjs).
    state: { chatIds: new Set(), baby: { id: "b1" }, chatVisitOver: () => false },
    t: (k) => k,
    wait: async (ms) => { if (clock) clock.now += ms; },
    babyPath: (p) => `/api/babies/b1${p}`,
    chatBubble: (m) => `<div class="chat-msg ${m.role}">${m.content}</div>`,
    scrollChatToEnd: () => {},
    $: (id) => (id === "chat-list" ? list : id === "chat-error" ? error : list.children.find((c) => c.id === id) || null),
    Date: clock ? { now: () => clock.now } : Date, Promise, JSON, Set, Error, Boolean,
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  ctx.api = async (url, opts = {}) => {
    if (!opts.method) return []; // the history check on "Try again": nothing saved yet
    const body = JSON.parse(JSON.stringify(opts.body));
    posts.push(body);
    const r = respond(body, posts.length);
    if (r && "status" in r) throw new ctx.app.ApiError(`HTTP ${r.status}`, r.status);
    return { question: { id: nextId++, content: body.message }, answer: { id: nextId++, role: "assistant", content: "ok" } };
  };
  const form = { message: { value: "" }, querySelector: () => ({ disabled: false }) };
  /** Type `text` and tap Send (what "Try again" does too: it puts the failed text back and submits). */
  const send = async (text) => { form.message.value = text; await ctx.app.onChatSend({ preventDefault() {}, target: form }); };
  return { ctx, list, error, posts, send, form };
}

/** A crypto.randomUUID stub that hands out real random v4 UUIDs and counts its calls. */
function stubCrypto() {
  const made = [];
  return { made, randomUUID: () => { const id = nodeCrypto.randomUUID(); made.push(id); return id; } };
}
const ok = () => null;

test("every new question gets a fresh v4 id from crypto.randomUUID", async () => {
  const crypto = stubCrypto();
  const s = sandbox({ crypto, respond: ok });
  const questions = ["Any tips for bedtime?", "When should naps end?", "Any tips for bedtime? ", "any tips for bedtime?"];
  for (const q of questions) await s.send(q);
  assert.equal(s.posts.length, 4);
  const ids = s.posts.map((b) => b.request_id);
  for (const id of ids) assert.match(id, V4);
  // Each id is exactly what crypto.randomUUID returned, one call per question.
  assert.deepEqual(ids, crypto.made);
  assert.equal(new Set(ids).size, 4, "two questions shared an id");
  // ("Any tips for bedtime? " is trimmed to the first question's text, but it is a new send of
  // an answered question, so it is a new question with a new id.)
  assert.equal(s.error.textContent, "");
});

test("newChatRequestId returns crypto.randomUUID's value and nothing else", () => {
  const s = sandbox({ crypto: { randomUUID: () => "11111111-2222-4333-8444-555555555555" }, respond: ok });
  assert.equal(s.ctx.app.newChatRequestId(), "11111111-2222-4333-8444-555555555555");
});

test("the id is never made from the text, the time or a counter", async () => {
  // A crypto that returns the same value every time: if the app mixed in the text, the time or a
  // counter, the ids would differ. They don't, so the id comes from crypto.randomUUID alone.
  const fixed = "9b2e6f7a-3c1d-4e5f-8a9b-0c1d2e3f4a5b";
  const s = sandbox({ crypto: { randomUUID: () => fixed }, respond: ok });
  await s.send("first question");
  await new Promise((r) => setTimeout(r, 5)); // a different time
  await s.send("a completely different second question");
  assert.deepEqual(s.posts.map((b) => b.request_id), [fixed, fixed]);
  // And the source never builds one by hand.
  const fn = constLine("newChatRequestId");
  assert.match(fn, /crypto\?\.randomUUID\?\.\(\)/);
  assert.doesNotMatch(fn, /Date|Math\.random|text|counter|\+\+/);
});

test("the automatic 500 resend reuses the question's id", async () => {
  const crypto = stubCrypto();
  const s = sandbox({ crypto, respond: (_b, n) => (n === 1 ? { status: 500 } : null) });
  await s.send("Why does she wake at 5?");
  assert.equal(s.posts.length, 2);
  assert.equal(s.posts[0].request_id, s.posts[1].request_id);
  assert.equal(crypto.made.length, 1);
  assert.equal(s.error.textContent, "");
});

test("409 checks send the same id until the saved turn comes back", async () => {
  const crypto = stubCrypto();
  const s = sandbox({ crypto, respond: (_b, n) => (n <= 3 ? { status: 409 } : null) });
  await s.send("Is 7 pm too early?");
  assert.equal(s.posts.length, 4);
  assert.equal(new Set(s.posts.map((b) => b.request_id)).size, 1);
  assert.equal(crypto.made.length, 1);
});

test("409 for 2 minutes: it stops with 'still answering', keeping the id for Try again", async () => {
  const crypto = stubCrypto();
  const clock = { now: 1_000_000 };
  let answering = true;
  const s = sandbox({ crypto, clock, respond: () => (answering ? { status: 409 } : null) });
  await s.send("Why is she up at 4?");
  // One send, then a check every 3 s until 2 minutes have passed: 41 sends, one id.
  assert.equal(s.posts.length, 41);
  assert.equal(clock.now - 1_000_000, 120_000);
  assert.equal(new Set(s.posts.map((b) => b.request_id)).size, 1);
  assert.equal(s.error.textContent, "chat.err.stillAnswering");
  const failed = s.list.children.find((c) => c.failed);
  assert.equal(failed.dataset.requestId, s.posts[0].request_id);
  // Tapping Try again (the server lets a stuck id ask again from 3 minutes on): same id.
  answering = false;
  await s.send(failed.dataset.text);
  assert.equal(s.posts.at(-1).request_id, s.posts[0].request_id);
  assert.equal(s.error.textContent, "");
  assert.equal(crypto.made.length, 1);
});

for (const failure of [500, 503, 504, 502, 0]) {
  test(`"Try again" after a ${failure || "network"} failure reuses the id; the next question gets a new one`, async () => {
    const crypto = stubCrypto();
    let failing = true;
    const s = sandbox({ crypto, respond: () => (failing ? { status: failure } : null) });
    await s.send("Should we drop the third nap?");
    const failed = s.list.children.find((c) => c.failed);
    assert.ok(failed, "the question shows as not sent");
    const first = s.posts[0].request_id;
    assert.match(first, V4);
    assert.equal(failed.dataset.requestId, first, "the failed bubble keeps its id");
    assert.ok(s.posts.every((b) => b.request_id === first), "the automatic resend used another id");
    failing = false;
    // "Try again" puts the failed text back in the box and submits it.
    await s.send(failed.dataset.text);
    assert.equal(s.posts.at(-1).request_id, first, "Try again sent a different id");
    assert.equal(s.list.children.filter((c) => c.failed).length, 0);
    assert.equal(crypto.made.length, 1, "Try again made a new id");
    await s.send("A new question");
    assert.notEqual(s.posts.at(-1).request_id, first);
    assert.match(s.posts.at(-1).request_id, V4);
    assert.equal(crypto.made.length, 2);
  });
}

test("a failed question edited into a different one gets a new id", async () => {
  const crypto = stubCrypto();
  let failing = true;
  const s = sandbox({ crypto, respond: () => (failing ? { status: 503 } : null) });
  await s.send("Is 6 pm bedtime ok?");
  const first = s.posts[0].request_id;
  failing = false;
  await s.send("Is 6:30 pm bedtime ok?");
  assert.notEqual(s.posts.at(-1).request_id, first);
  assert.equal(crypto.made.length, 2);
});

test("two failed questions keep their own ids", async () => {
  const crypto = stubCrypto();
  let failing = true;
  const s = sandbox({ crypto, respond: () => (failing ? { status: 0 } : null) });
  await s.send("question A");
  const a = s.posts.at(-1).request_id;
  // Sending B replaces A's failed bubble (only one failed question shows at a time), so A
  // retyped later is a new question with a new id; B keeps its own.
  await s.send("question B");
  const b = s.posts.at(-1).request_id;
  assert.notEqual(a, b);
  failing = false;
  await s.send("question B");
  assert.equal(s.posts.at(-1).request_id, b);
});

test("without crypto.randomUUID the question is sent without an id, and Send still works", async () => {
  for (const crypto of [undefined, {}, { getRandomValues() {} }]) {
    const s = sandbox({ crypto, respond: ok });
    await s.send("Any tips?");
    await s.send("Another one?");
    assert.equal(s.posts.length, 2);
    for (const body of s.posts) {
      assert.ok(!("request_id" in body), `sent request_id ${body.request_id}`);
      assert.equal(typeof body.message, "string");
    }
    assert.equal(s.error.textContent, "", "Send showed an error");
    assert.ok(s.list.children.some((c) => c.html.includes("ok")), "the answer is shown");
    assert.equal(s.ctx.app.newChatRequestId(), undefined);
  }
});

test("without crypto.randomUUID, Try again still works (no id to reuse)", async () => {
  let failing = true;
  const s = sandbox({ crypto: undefined, respond: () => (failing ? { status: 500 } : null) });
  await s.send("Any tips?");
  const failed = s.list.children.find((c) => c.failed);
  assert.ok(failed);
  assert.equal(failed.dataset.requestId, undefined);
  failing = false;
  await s.send(failed.dataset.text);
  assert.ok(s.posts.every((b) => !("request_id" in b)));
  assert.equal(s.error.textContent, "");
});
