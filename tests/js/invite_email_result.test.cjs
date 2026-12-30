// The Family sheet after an invitation, and the first visit from a Supabase invite email (#172),
// run in node with the real functions from app.js, a fake page and a fake server.
//
// It checks:
//   - the invite sheet (#318): a refused invitation shows its reason under the form there,
//     not in the Family sheet behind it;
//   - a problem with what was typed (#326) shows the app's own words, in English and Hebrew,
//     never the server's English text: no email, a malformed one (both caught before sending),
//     an email the server's checker refuses (a reserved domain like x@family.test: its 422
//     points at the email field), a consultant's end date missing, past or refused;
//   - a refusal with a fixed code (#360: own email, already a member, no parent / consultant
//     seat, the hourly limit with its minutes) shows the app's words in the invite sheet and in
//     "Add family"'s toast; no code or an unknown one keeps the server's text;
//   - Family sheet: email_sent=true shows "Invitation sent to …"; email_sent=false (an error or
//     nothing set up) shows "The email couldn't be sent: copy this link…", never "sent"; the
//     copy-link button is there in both cases and copies the link from the answer;
//   - consultant "Add family": both invitations are sent at once (not one after the other);
//     when every email went, the toast says "Invitations sent"; when one didn't, no "sent"
//     toast, and "My families" lists that invitation with its own copy-link button; the same
//     email typed twice (any case) gets one invitation and a message saying so (#177);
//   - two refusals in "Add family"'s toast (#548): joined by one space (no ".;"), a reason
//     without its own full stop gets one only when another follows, and the toast stays
//     REFUSALS_TOAST_MS (tuning.js); one refusal keeps the plain toast's time;
//   - a page opened from the invite email (session in the URL hash with type=invite) asks for a
//     first password and a name before the invitation, saves the name with the password and
//     gets a fresh token before routing, then puts the normal "Set a new password" back; other
//     links (sign-up confirmation, password reset, an error) don't.
// Run by tests/test_invite_email_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const EN = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "en.json"), "utf8"));
const HE = JSON.parse(fs.readFileSync(path.join(STATIC, "locales", "he.json"), "utf8"));

const { topLevel, constDecl, constLine } = require("./helpers.cjs");

const CODE = [
  constDecl("INVITE_REFUSAL_KEYS"),
  constLine("REFUSALS_TOAST_MS"),
  ...["onInvite", "inviteFormProblem", "inviteRefusalText", "inviteResultHtml", "wireCopyButtons", "copyInviteLink", "onAddFamily",
    "showAddFamilyResult", "refusalsText", "emailHtml", "openedFromInviteEmail", "askForFirstPassword", "setResetMode", "onReset"].map(topLevel),
  "globalThis.app = { onInvite, onAddFamily, openedFromInviteEmail, askForFirstPassword, onReset };",
].join("\n");

/** A page element. querySelector(All) understands the few selectors these functions use, by
 * reading the buttons out of innerHTML (there is no real DOM here). */
function element(id) {
  const listeners = {};
  const buttons = {};
  const el = {
    id, hidden: true, textContent: "", innerHTML: "", dataset: {}, disabled: false,
    addEventListener(ev, fn) { listeners[ev] = fn; },
    click() { return listeners.click?.(); },
    querySelectorAll(sel) {
      assert.equal(sel, "button[data-copy]");
      return [...el.innerHTML.matchAll(/data-copy="(\d+)"/g)].map((m) => button(`copy${m[1]}`, { copy: m[1] }));
    },
    querySelector(sel) {
      if (sel === "[data-act=dismiss]") { assert.ok(el.innerHTML.includes('data-act="dismiss"')); return button("dismiss", {}); }
      if (sel === "input") return (el.input ??= { required: false });
      return button(sel, {});
    },
    buttons,
  };
  function button(key, dataset) { return (buttons[key] ??= element(`${id}/${key}`, dataset)) && Object.assign(buttons[key], { dataset }); }
  return el;
}

/** The sandbox. `answers`: what each POST /invitations returns, by email (an Error = refused). */
function sandbox(strings, answers = {}) {
  const els = {};
  const $ = (id) => (els[id] ??= element(id));
  const copied = [], toasts = [], toastMs = [], posts = [], updates = [], calls = [];
  let open = 0, maxOpen = 0;
  const form = {
    // `validity` as the browser works it out for a type=email input (the form is novalidate,
    // so the app checks it itself and words the problem, #326).
    email: { value: " dad@example.com ", validity: { valid: true, valueMissing: false, typeMismatch: false } },
    role: { value: "parent" },
    access_until: { value: "", validity: { valid: true } }, querySelector: () => $("submit"),
  };
  const ctx = {
    $, state: { baby: { id: "baby-1" }, recovering: false, firstPassword: false, me: null },
    toasts, toastMs, copied, posts, updates, calls,
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    t: (k, vars = {}) => (strings[k] ?? k).replace(/\{(\w+)\}/g, (_, v) => String(vars[v])),
    // i18n.js tn() for whole counts: "<key>.one" for 1 when the language has it, else the key.
    tn: (k, n, vars = {}) => ctx.t(n === 1 && `${k}.one` in strings ? `${k}.one` : k, vars),
    escapeHtml: (s) => String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;"),
    babyPath: (p) => `/api/babies/baby-1${p}`,
    endOfDayIso: (d) => d,
    busy: () => {},
    api: async (url, opts = {}) => {
      if (url === "/api/me") return { babies: [] };
      if (url === "/api/babies") return { id: "baby-9" };
      assert.match(url, /\/invitations$/);
      assert.equal(opts.method, "POST");
      posts.push(opts.body.email);
      open += 1; maxOpen = Math.max(maxOpen, open);
      await new Promise((r) => setTimeout(r, 5));
      open -= 1;
      const a = answers[opts.body.email];
      if (a instanceof Error) throw a;
      return { email: opts.body.email, link: `https://app.test/?invite=tok-${opts.body.email}`, ...a };
    },
    maxOpen: () => maxOpen,
    renderFamily: async () => {},
    openClients: () => { calls.push("openClients"); $("add-family-result").hidden = true; },
    route: async () => { calls.push("route"); },
    authErrorText: (e) => e.message,
    store: { set: () => {} },
    // toast(msg, action, ms): ms null = the plain toast's own time (3.2 s in app.js).
    toast: (m, action = null, ms = null) => { toasts.push(m); toastMs.push(ms); },
    prompt: () => {},
    navigator: { clipboard: { writeText: async (s) => { copied.push(s); } } },
    Intl,
    URLSearchParams,
  };
  ctx.state.sb = { auth: {
    updateUser: async (u) => { updates.push(["updateUser", u]); return { error: null }; },
    refreshSession: async () => { updates.push(["refreshSession"]); return {}; },
  } };
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  return { app: ctx.app, $, form, ctx };
}

const LINK = "https://app.test/?invite=synthetic-token";

async function inviteWith(strings, emailSent) {
  const sb = sandbox(strings, { "dad@example.com": { email_sent: emailSent, link: LINK } });
  await sb.app.onInvite({ preventDefault() {}, target: sb.form });
  return sb;
}

for (const [lang, strings] of [["en", EN], ["he", HE]]) {
  test(`${lang}: sent invitation says sent, with the copy button`, async () => {
    const { $, ctx } = await inviteWith(strings, true);
    const html = $("invite-result").innerHTML;
    assert.equal($("invite-result").hidden, false);
    assert.ok(html.includes(strings["family.sentTo"].split("<strong>")[0]), html);
    assert.ok(html.includes("dad@example.com") && html.includes('data-copy="0"'), html);
    await $("invite-result").buttons.copy0.click();
    assert.deepEqual(ctx.copied, [LINK]);
  });

  test(`${lang}: email not sent says so (never "sent") and offers the copy link`, async () => {
    const { $, ctx } = await inviteWith(strings, false);
    const html = $("invite-result").innerHTML;
    assert.ok(html.includes(strings["family.emailNotSent"].split("<strong>")[0]), html);
    assert.ok(!html.includes(strings["family.sentTo"].split("<strong>")[0]), html);
    assert.ok(html.includes("dad@example.com") && html.includes(strings["family.copyLink"]), html);
    await $("invite-result").buttons.copy0.click();
    assert.deepEqual(ctx.copied, [LINK]);
  });
}

test("a refused invitation shows its reason in the invite sheet, not the Family sheet (#318)", async () => {
  const sb = sandbox(EN, { "dad@example.com": new Error("You can't invite your own email") });
  await sb.app.onInvite({ preventDefault() {}, target: sb.form });
  assert.equal(sb.$("invite-send-error").textContent, "You can't invite your own email");
  assert.equal(sb.$("family-error").textContent, "");
  assert.equal(sb.$("invite-result").hidden, true);
});

/** A refusal as apiFetch throws it: the server's English text, its status and fixed code (#360). */
function coded(status, code, msg, minutes) {
  const e = new Error(msg);
  e.status = status;
  e.code = code;
  if (minutes !== undefined) e.retryAfterMinutes = minutes;
  return e;
}

const CODED = [
  [422, "invite_own_email", "family.err.ownEmail"],
  [409, "invite_already_member", "family.err.alreadyMember"],
  [409, "invite_parents_full", "family.err.parentsFull"],
  [409, "invite_consultant_full", "family.err.consultantFull"],
];

for (const [lang, strings] of [["en", EN], ["he", HE]]) {
  for (const [status, code, key] of CODED) {
    test(`${lang}: ${code} shows the app's words in the invite sheet (#360)`, async () => {
      const sb = sandbox(strings, { "dad@example.com": coded(status, code, "Server English") });
      await sb.app.onInvite({ preventDefault() {}, target: sb.form });
      assert.equal(sb.$("invite-send-error").textContent, strings[key]);
    });
  }

  for (const [minutes, want] of [[1, strings["family.err.rateLimited.one"]], [7, strings["family.err.rateLimited"].replace("{n}", "7")]]) {
    test(`${lang}: the hourly limit says ${minutes} min in the app's words (#360)`, async () => {
      const e = coded(429, "invite_rate_limited", `Too many invitations. Try again in ${minutes} min.`, minutes);
      const sb = sandbox(strings, { "dad@example.com": e });
      await sb.app.onInvite({ preventDefault() {}, target: sb.form });
      assert.equal(sb.$("invite-send-error").textContent, want);
    });
  }

  test(`${lang}: Add family's toast gives the refusal in the app's words (#360)`, async () => {
    const { app, ctx } = sandbox(strings, {
      "dad@example.com": coded(422, "invite_own_email", "That's your own email"),
      "mum@example.com": { email_sent: true },
    });
    await app.onAddFamily({ preventDefault() {}, target: addFamilyForm() });
    const errors = `\u2066dad@example.com\u2069: ${strings["family.err.ownEmail"]}`;
    assert.deepEqual(ctx.toasts, [strings["addFamily.addedBut"].replace("{errors}", errors)]);
    assert.deepEqual(ctx.toastMs, [null], "one refusal: the plain toast's time, as before #548");
  });

  test(`${lang}: two refusals in Add family's toast: one space between, no ";", and longer (#548)`, async () => {
    const { app, ctx } = sandbox(strings, {
      "dad@example.com": coded(422, "invite_own_email", "That's your own email"),
      "mum@example.com": coded(429, "invite_rate_limited", "Too many invitations. Try again in 7 min.", 7),
    });
    await app.onAddFamily({ preventDefault() {}, target: addFamilyForm() });
    const errors = `\u2066dad@example.com\u2069: ${strings["family.err.ownEmail"]}`
      + ` \u2066mum@example.com\u2069: ${strings["family.err.rateLimited"].replace("{n}", "7")}`;
    assert.deepEqual(ctx.toasts, [strings["addFamily.addedBut"].replace("{errors}", errors)]);
    assert.ok(!ctx.toasts[0].includes(";"), ctx.toasts[0]);
    assert.deepEqual(ctx.toastMs, [8000]);
  });
}

test("two uncoded refusals get a full stop between them, none after the last (#548)", async () => {
  const { app, ctx } = sandbox(EN, {
    "dad@example.com": coded(409, undefined, "Server says no"),
    "mum@example.com": coded(409, undefined, "Server says no"),
  });
  await app.onAddFamily({ preventDefault() {}, target: addFamilyForm() });
  const errors = "\u2066dad@example.com\u2069: Server says no. \u2066mum@example.com\u2069: Server says no";
  assert.deepEqual(ctx.toasts, [EN["addFamily.addedBut"].replace("{errors}", errors)]);
  assert.deepEqual(ctx.toastMs, [8000]);
});

test("one uncoded refusal reads exactly as before: no full stop added (#548)", async () => {
  const { app, ctx } = sandbox(EN, { "dad@example.com": coded(409, undefined, "Server says no"), "mum@example.com": { email_sent: true } });
  await app.onAddFamily({ preventDefault() {}, target: addFamilyForm() });
  assert.deepEqual(ctx.toasts, [EN["addFamily.addedBut"].replace("{errors}", "\u2066dad@example.com\u2069: Server says no")]);
  assert.deepEqual(ctx.toastMs, [null]);
});

test("no code, an unknown code, or a rate limit without minutes: the server's text (#360)", async () => {
  for (const e of [
    coded(409, undefined, "Server says no"),
    coded(409, "invite_brand_new", "Something new"),
    coded(429, "invite_rate_limited", "Too many"),
  ]) {
    const sb = sandbox(HE, { "dad@example.com": e });
    await sb.app.onInvite({ preventDefault() {}, target: sb.form });
    assert.equal(sb.$("invite-send-error").textContent, e.message);
  }
});

test("the #360 refusals are real Hebrew, each different from the English", () => {
  for (const key of [...CODED.map((c) => c[2]), "family.err.rateLimited", "family.err.rateLimited.one"]) {
    assert.ok(HE[key] && EN[key], key);
    assert.notEqual(HE[key], EN[key], key);
    assert.match(HE[key], /[\u0590-\u05FF]/, key);
  }
});

/** The server's 422 for a body field it refused (FastAPI's list of problems, #145). */
function refused422(field, msg) {
  const e = new Error(msg);
  e.status = 422;
  e.detail = [{ type: "value_error", loc: ["body", field], msg }];
  return e;
}
const RESERVED_MSG = "value is not a valid email address: The part after the @-sign is a special-use or reserved name that cannot be used with email.";

for (const [lang, strings] of [["en", EN], ["he", HE]]) {
  test(`${lang}: an email the server's checker refuses shows "Check the email address" (#326)`, async () => {
    const sb = sandbox(strings, { "x@family.test": refused422("email", RESERVED_MSG) });
    sb.form.email.value = "x@family.test";
    await sb.app.onInvite({ preventDefault() {}, target: sb.form });
    assert.equal(sb.$("invite-send-error").textContent, strings["family.err.checkEmail"]);
    assert.ok(!sb.$("invite-send-error").textContent.includes("value is not"));
    assert.equal(sb.$("invite-result").hidden, true);
  });

  test(`${lang}: no email or a malformed one is caught before sending, in the app's words (#326)`, async () => {
    for (const [validity, key] of [
      [{ valid: false, valueMissing: true, typeMismatch: false }, "family.err.enterEmail"],
      [{ valid: false, valueMissing: false, typeMismatch: true }, "family.err.checkEmail"],
    ]) {
      const sb = sandbox(strings);
      sb.form.email.validity = validity;
      await sb.app.onInvite({ preventDefault() {}, target: sb.form });
      assert.equal(sb.$("invite-send-error").textContent, strings[key], key);
      assert.deepEqual(sb.ctx.posts, [], "nothing sent");
    }
  });

  test(`${lang}: a consultant's end date missing, past or refused: "Pick an end date after today" (#326)`, async () => {
    const sb = sandbox(strings);
    sb.form.role.value = "consultant";
    sb.form.access_until.validity = { valid: false };
    await sb.app.onInvite({ preventDefault() {}, target: sb.form });
    assert.equal(sb.$("invite-send-error").textContent, strings["family.err.pickUntil"]);
    assert.deepEqual(sb.ctx.posts, []);

    const later = sandbox(strings, { "dad@example.com": refused422("access_until", "Value error, must be in the future") });
    later.form.role.value = "consultant";
    later.form.access_until.value = "2030-01-01";
    await later.app.onInvite({ preventDefault() {}, target: later.form });
    assert.equal(later.$("invite-send-error").textContent, strings["family.err.pickUntil"]);
  });
}

test("the invite form's problems are real Hebrew, each different from the English (#326)", () => {
  for (const k of ["family.err.enterEmail", "family.err.checkEmail", "family.err.pickUntil"]) {
    assert.ok(EN[k], k);
    assert.match(HE[k], /[א-ת]{3}/, k);
    assert.notEqual(HE[k], EN[k], k);
  }
  assert.equal(EN["family.err.checkEmail"], "Check the email address.");
});

test("the not-sent text is real Hebrew and different from the sent text", () => {
  assert.match(HE["family.emailNotSent"], /[א-ת]{3}/);
  assert.notEqual(EN["family.emailNotSent"], EN["family.sentTo"]);
  assert.match(EN["family.emailNotSent"], /couldn't be sent/);
});

test("a page opened from the invite email asks for a first password and a name", async () => {
  const { app, $, ctx } = sandbox(EN);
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
  assert.equal($("reset-name").hidden, false);
  assert.equal($("reset-name").querySelector("input").required, true);

  const f = { password: { value: "longpassword" }, password2: { value: "longpassword" },
    display_name: { value: " Dad " }, reset() {} };
  await app.onReset({ preventDefault() {}, target: f });
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.updates)), [
    ["updateUser", { password: "longpassword", data: { display_name: "Dad" } }],
    ["refreshSession"],
  ]);
  assert.deepEqual(ctx.calls, ["route"]);
  // Back to the normal screen, for a password-reset link later in the same page.
  assert.equal(ctx.state.recovering, false);
  assert.equal($("reset-title").textContent, "Set a new password");
  assert.equal($("reset-title").dataset.i18n, "reset.title");
  assert.equal($("reset-name").hidden, true);
  assert.equal($("reset-name").querySelector("input").required, false);
});

test("a normal password reset sends only the password", async () => {
  const { app, ctx } = sandbox(EN);
  ctx.state.recovering = true;
  const f = { password: { value: "longpassword" }, password2: { value: "longpassword" },
    display_name: { value: "" }, reset() {} };
  await app.onReset({ preventDefault() {}, target: f });
  assert.deepEqual(JSON.parse(JSON.stringify(ctx.updates)), [["updateUser", { password: "longpassword" }]]);
});

function addFamilyForm(p2 = "mum@example.com") {
  return { name: { value: "Synthetic" }, birth_date: { value: "" }, access_until: { value: "2027-01-01" },
    parent1: { value: "dad@example.com" }, parent2: { value: p2 }, querySelector: () => ({}) };
}

for (const [lang, strings] of [["en", EN], ["he", HE]]) {
  test(`${lang}: Add family, both emails sent: "Invitations sent", sent at once`, async () => {
    const { app, $, ctx } = sandbox(strings, { "dad@example.com": { email_sent: true }, "mum@example.com": { email_sent: true } });
    await app.onAddFamily({ preventDefault() {}, target: addFamilyForm() });
    assert.deepEqual(ctx.posts.sort(), ["dad@example.com", "mum@example.com"]);
    assert.equal(ctx.maxOpen(), 2); // in parallel
    assert.deepEqual(ctx.toasts, [strings["addFamily.addedMany"]]);
    assert.equal($("add-family-result").hidden, true);
  });

  test(`${lang}: Add family, one email not sent: no "sent", that link to copy`, async () => {
    const { app, $, ctx } = sandbox(strings, { "dad@example.com": { email_sent: true }, "mum@example.com": { email_sent: false } });
    await app.onAddFamily({ preventDefault() {}, target: addFamilyForm() });
    assert.deepEqual(ctx.toasts, []);
    const box = $("add-family-result");
    assert.equal(box.hidden, false);
    assert.ok(box.innerHTML.includes(strings["addFamily.added"]), box.innerHTML);
    assert.ok(box.innerHTML.includes(strings["family.emailNotSent"].split("<strong>")[0]) && box.innerHTML.includes("mum@example.com"), box.innerHTML);
    assert.ok(!box.innerHTML.includes("dad@example.com"), "only the ones that didn't go");
    await box.buttons.copy0.click();
    assert.deepEqual(ctx.copied, ["https://app.test/?invite=tok-mum@example.com"]);
    await box.buttons.dismiss.click();
    assert.equal(box.hidden, true);
  });
}

test("Add family: a refused invitation still says why, and lists the unsent one", async () => {
  const { app, $, ctx } = sandbox(EN, { "dad@example.com": new Error("Too many invitations"), "mum@example.com": { email_sent: false } });
  await app.onAddFamily({ preventDefault() {}, target: addFamilyForm() });
  assert.equal(ctx.toasts.length, 1);
  assert.match(ctx.toasts[0], /dad@example.com\u2069: Too many invitations/);
  assert.equal($("add-family-result").hidden, false);
});

test("Add family with one parent: one invitation, \"Invitation sent\"", async () => {
  const { app, ctx } = sandbox(EN, { "dad@example.com": { email_sent: true } });
  await app.onAddFamily({ preventDefault() {}, target: addFamilyForm("") });
  assert.deepEqual(ctx.posts, ["dad@example.com"]);
  assert.deepEqual(ctx.toasts, [EN["addFamily.addedOne"]]);
});

for (const [lang, strings] of [["en", EN], ["he", HE]]) {
  test(`${lang}: Add family with the same email twice: one invitation, and says so`, async () => {
    const { app, $, ctx } = sandbox(strings, { "dad@example.com": { email_sent: true } });
    await app.onAddFamily({ preventDefault() {}, target: addFamilyForm(" DAD@Example.com ") });
    assert.deepEqual(ctx.posts, ["dad@example.com"]); // one invitation, not two
    // The toast is plain text, so the address is wrapped in Unicode LTR isolation marks there.
    const same = strings["addFamily.sameEmail"].replace("{email}", "\u2066dad@example.com\u2069");
    assert.deepEqual(ctx.toasts, [`${strings["addFamily.addedOne"]} ${same}`]);
    assert.equal($("add-family-result").hidden, true);
  });

  test(`${lang}: Add family, same email twice and not sent: the note is in the result box`, async () => {
    const { app, $, ctx } = sandbox(strings, { "dad@example.com": { email_sent: false } });
    await app.onAddFamily({ preventDefault() {}, target: addFamilyForm("dad@example.com") });
    assert.deepEqual(ctx.posts, ["dad@example.com"]);
    assert.deepEqual(ctx.toasts, []);
    const box = $("add-family-result");
    assert.equal(box.hidden, false);
    assert.ok(box.innerHTML.includes(strings["addFamily.sameEmail"].split("{email}")[0]), box.innerHTML);
    // The address is isolated left-to-right (as everywhere else), so it reads in order in Hebrew.
    assert.ok(box.innerHTML.includes("<bdi>dad<wbr>@example.com</bdi>"), box.innerHTML);
    assert.equal(box.innerHTML.match(/data-copy=/g).length, 1);
  });
}

test("Add family, same email twice: the email in the note is escaped", async () => {
  const email = "a<b@example.com";
  const { app, $ } = sandbox(EN, { [email]: { email_sent: false } });
  const f = addFamilyForm(email); f.parent1.value = email;
  await app.onAddFamily({ preventDefault() {}, target: f });
  assert.ok(!$("add-family-result").innerHTML.includes("a<b"), $("add-family-result").innerHTML);
});

test("connect() checks for the invite email before routing", () => {
  const connect = topLevel("connect");
  const check = connect.indexOf("openedFromInviteEmail(hash)");
  assert.ok(check > 0 && check < connect.indexOf("await route()"), connect);
});
