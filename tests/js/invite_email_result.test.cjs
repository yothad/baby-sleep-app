// The Family sheet after an invitation, and the first visit from a Supabase invite email (#172),
// run in node with the real functions from app.js, a fake page and a fake server.
//
// It checks:
//   - email_sent=true shows "Invitation sent to …"; email_sent=false (failed, not set up, or an
//     address that already has a login: the server answers the same) shows "The email couldn't
//     be sent: copy this link…", never "sent"; the copy-link button is there in both cases and
//     copies the link from the answer;
//   - a page opened from the invite email (session in the URL hash with type=invite) asks for a
//     first password before the invitation; other links (sign-up confirmation, password reset,
//     an error) don't.
// Run by tests/test_invite_email_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");
const EN = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "en.json"), "utf8"));
const HE = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "he.json"), "utf8"));

/** Source of a top-level `function name` / `async function name` in app.js (as in the other
 * node tests: from its first line to the first `}` at the start of a line). */
function topLevel(name) {
  const start = new RegExp(`^(?:async\\s+)?function\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}

const CODE = [
  ...["onInvite", "openedFromInviteEmail", "askForFirstPassword"].map(topLevel),
  "globalThis.app = { onInvite, openedFromInviteEmail, askForFirstPassword };",
].join("\n");

function element(id) {
  const listeners = {};
  return {
    id, hidden: true, textContent: "", innerHTML: "", dataset: {}, disabled: false,
    addEventListener(ev, fn) { listeners[ev] = fn; },
    click() { return listeners.click?.(); },
  };
}

/** The sandbox: `answer` is what POST /invitations returns. */
function sandbox(strings, answer) {
  const els = {};
  const $ = (id) => (els[id] ??= element(id));
  const copied = [];
  const toasts = [];
  const form = {
    email: { value: " dad@example.com " }, role: { value: "parent" },
    access_until: { value: "" }, querySelector: () => $("submit"),
  };
  const ctx = {
    $, state: { baby: { id: "baby-1" }, recovering: false }, toasts, copied,
    t: (k, vars = {}) => (strings[k] ?? k).replace(/\{(\w+)\}/g, (_, v) => String(vars[v])),
    escapeHtml: (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;"),
    babyPath: (p) => `/api/babies/baby-1${p}`,
    endOfDayIso: (d) => d,
    busy: () => {},
    api: async (url, opts) => {
      assert.equal(url, "/api/babies/baby-1/invitations");
      assert.equal(opts.method, "POST");
      return answer;
    },
    renderFamily: async () => {},
    store: { set: () => {} },
    toast: (m) => toasts.push(m),
    prompt: () => {},
    navigator: { clipboard: { writeText: async (s) => { copied.push(s); } } },
    URLSearchParams,
  };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { app: ctx.app, $, form, ctx };
}

const LINK = "https://app.test/?invite=synthetic-token";

async function inviteWith(strings, emailSent) {
  const sb = sandbox(strings, { email: "dad@example.com", email_sent: emailSent, link: LINK });
  await sb.app.onInvite({ preventDefault() {}, target: sb.form });
  return sb;
}

for (const [lang, strings] of [["en", EN], ["he", HE]]) {
  test(`${lang}: sent invitation says sent, with the copy button`, async () => {
    const { $, ctx } = await inviteWith(strings, true);
    const html = $("invite-result").innerHTML;
    assert.equal($("invite-result").hidden, false);
    assert.ok(html.startsWith(strings["family.sentTo"].split("<strong>")[0]), html);
    assert.ok(html.includes("dad@example.com") && html.includes('id="copy-link"'), html);
    await $("copy-link").click();
    assert.deepEqual(ctx.copied, [LINK]);
  });

  test(`${lang}: email not sent says so (never "sent") and offers the copy link`, async () => {
    const { $, ctx } = await inviteWith(strings, false);
    const html = $("invite-result").innerHTML;
    assert.ok(html.startsWith(strings["family.emailNotSent"].split("<strong>")[0]), html);
    assert.ok(!html.includes(strings["family.sentTo"].split("<strong>")[0]), html);
    assert.ok(html.includes("dad@example.com") && html.includes(strings["family.copyLink"]), html);
    await $("copy-link").click();
    assert.deepEqual(ctx.copied, [LINK]);
  });
}

test("the not-sent text is real Hebrew and different from the sent text", () => {
  assert.match(HE["family.emailNotSent"], /[א-ת]{3}/);
  assert.notEqual(EN["family.emailNotSent"], EN["family.sentTo"]);
  assert.match(EN["family.emailNotSent"], /couldn't be sent/);
});

test("a page opened from the invite email asks for a first password", () => {
  const { app, $, ctx } = sandbox(EN, null);
  const p = (s) => new URLSearchParams(s);
  assert.equal(app.openedFromInviteEmail(p("access_token=x&refresh_token=y&type=invite")), true);
  for (const other of ["access_token=x&type=signup", "access_token=x&type=recovery",
    "access_token=x&type=magiclink", "type=invite", "error=access_denied&error_description=expired", ""]) {
    assert.equal(app.openedFromInviteEmail(p(other)), false, other);
  }
  app.askForFirstPassword();
  assert.equal(ctx.state.recovering, true); // route() then shows the password screen first
  assert.equal($("reset-title").textContent, "Choose a password");
  assert.equal($("reset-title").dataset.i18n, "reset.inviteTitle"); // survives a re-translate
});

test("connect() checks for the invite email before routing", () => {
  const connect = topLevel("connect");
  const check = connect.indexOf("openedFromInviteEmail(hash)");
  assert.ok(check > 0 && check < connect.indexOf("await route()"), connect);
});
