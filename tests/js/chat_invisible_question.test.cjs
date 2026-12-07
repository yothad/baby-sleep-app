// Send with only invisible characters in the chat box (#119), run in node.
//
// JS trim() strips U+FEFF but not a zero-width space (U+200B) or a word joiner (U+2060), so a
// box holding only those (from a paste, say) was sent: an empty bubble, and a 422 from the
// server since #119. This loads the real hasVisibleText and onChatSend from app.js into a small
// sandbox with a fake chat list and a fake api(), and checks:
//   - hasVisibleText follows the server's rule (schemas.py `_stripped_text`): nothing left after
//     removing separators (Z*), control (Cc) and format (Cf) characters means nothing to send;
//   - Send with an invisible-only box does nothing: no request, no bubble, the text stays;
//   - real questions with invisible characters inside (Hebrew with an RTL mark, a ZWJ emoji)
//     are sent as typed (trimmed only).
// Run by tests/test_chat_invisible_question_js.py (skipped where node is missing).

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const APP_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "app.js"), "utf8");

/** Source of a top-level `async function name` in app.js, up to the first `}` at the start of a
 * line (as in chat_request_id.test.cjs). */
function topLevelFunction(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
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

/** A sandbox with the real onChatSend; `posts` records every message sent to the server. */
function sandbox() {
  const children = [];
  const list = {
    children,
    querySelector: () => null,
    querySelectorAll: () => [],
    insertAdjacentHTML: (_pos, html) => children.push({ html, id: (/id="([^"]+)"/.exec(html) || [])[1] || null, remove() { children.splice(children.indexOf(this), 1); }, set outerHTML(v) { this.html = v; this.id = null; } }),
    get lastElementChild() { return children[children.length - 1]; },
  };
  const error = { textContent: "" };
  const posts = [];
  const ctx = {
    // One chat visit that never ends, for one baby (the visit rules: chat_late_answer.test.cjs).
    state: { chatIds: new Set(), baby: { id: "b1" }, chatVisitOver: () => false },
    babyPath: (p) => `/api/babies/b1${p}`,
    t: (k) => k,
    busy: () => {},
    scrollChatToEnd: () => {},
    newChatRequestId: () => "11111111-2222-4333-8444-555555555555",
    chatBubble: (m) => `<div class="chat-msg ${m.role}">${m.content}</div>`,
    askChat: async (text) => { posts.push(text); return { question: { id: 1 }, answer: { id: 2, role: "assistant", content: "ok" } }; },
    savedChatTurn: async () => null,
    $: (id) => (id === "chat-list" ? list : id === "chat-error" ? error : children.find((c) => c.id === id) || null),
    Boolean,
  };
  vm.createContext(ctx);
  vm.runInContext([constLine("hasVisibleText"), topLevelFunction("onChatSend"), "globalThis.app = { hasVisibleText, onChatSend };"].join("\n"), ctx);
  const form = { message: { value: "" }, querySelector: () => ({ disabled: false }) };
  const send = async (text) => { form.message.value = text; await ctx.app.onChatSend({ preventDefault() {}, target: form }); };
  return { app: ctx.app, children, posts, form, send };
}

// Zero-width space, word joiner, byte-order mark, soft hyphen, RTL/LTR marks, a bidi isolate,
// a zero-width joiner, NUL and bell, and mixes with whitespace (no-break space, U+3000).
const INVISIBLE = ["", " \n\t", "\u200b", "\u2060", "\ufeff", "\u00ad", "\u200f\u200e", "\u2066\u2069", "\u200d", "\x00", "\x07", " \u200b\n", "\u00a0\u200b\u3000\ufeff\t"];
// Hebrew, Hebrew with an RTL mark inside, a ZWJ family emoji, a lone emoji, an emoji with a
// variation selector, a soft hyphen inside a word.
const VISIBLE = ["למה היא מתעוררת?", "שנת ליל\u200f 7pm?", "\u{1f468}\u200d\u{1f469}\u200d\u{1f467}", "\u{1f634}", "\u2764\ufe0f", "bed\u00adtime?"];

test("hasVisibleText: false for invisible-only text, true for real text", () => {
  const { app } = sandbox();
  for (const s of INVISIBLE) assert.equal(app.hasVisibleText(s), false, JSON.stringify(s));
  for (const s of VISIBLE) assert.equal(app.hasVisibleText(s), true, JSON.stringify(s));
});

test("Send with only invisible characters sends nothing and shows no bubble", async () => {
  for (const s of INVISIBLE) {
    const box = sandbox();
    await box.send(s);
    assert.deepEqual(box.posts, [], JSON.stringify(s));
    assert.equal(box.children.length, 0, JSON.stringify(s));
    assert.equal(box.form.message.value, s, "the box is left as it was");
  }
});

test("real questions with invisible characters inside are sent as typed", async () => {
  for (const s of VISIBLE) {
    const box = sandbox();
    await box.send(`  ${s}\n`);
    assert.deepEqual(box.posts, [s]);
  }
});

// Used by the pytest wrapper to compare the rule with the server's, code point by code point.
// `unassigned`: the code points this node's Unicode table doesn't know yet (\p{Cn}), which the
// wrapper skips, as it skips the ones Python doesn't know (review on #140).
if (process.env.LIST_INVISIBLE_CODE_POINTS) {
  const { app } = sandbox();
  const invisible = [], unassigned = [];
  for (let cp = 0; cp <= 0x10ffff; cp++) {
    if (cp >= 0xd800 && cp <= 0xdfff) continue; // lone surrogates aren't characters
    const ch = String.fromCodePoint(cp);
    if (!app.hasVisibleText(ch)) invisible.push(cp);
    if (/^\p{Cn}$/u.test(ch)) unassigned.push(cp);
  }
  fs.writeFileSync(process.env.LIST_INVISIBLE_CODE_POINTS, JSON.stringify({ invisible, unassigned }));
}
