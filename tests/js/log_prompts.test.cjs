// Questions about the log when a parent opens the app (#30), run in node with a fake page,
// a fake clock and a fake server. The real functions from app.js run in a sandbox:
//   - checkPrompt(): asks nothing for a consultant; opens "Was this right?" in the "Earlier…"
//     sheet (review mode) or the question sheet; each question at most once per run;
//   - "Was this right?": the picker holds the automatic end, so Save without a change is
//     "That's right"; another time is "woke_at"; "Still asleep" only when the server allows it;
//     "already answered" (the other parent) closes the sheet; so does "too long ago" (#245),
//     with its own toast; another refusal stays in the sheet, in the app's words when it has
//     them ("already asleep", a coded refusal, #527), else the server's text; a sleep the
//     other parent deleted meanwhile (404) closes the sheet with "no longer available" (#537);
//   - "No night sleep logged" / "Did you forget…?": "No" sends answer "no"; "Add it" opens the
//     Add sheet with the server's suggested times and saves through the question's endpoint.
//   - #194: an answer that arrives after a sleep was added on this phone is dropped.
// Run by tests/test_log_prompts.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const vm = require("node:vm");

const { APP_JS, topLevel, constLine, constDecl, sharedJs, fakeClassList } = require("./helpers.cjs");

const CODE = [
  sharedJs(),
  "let editing = null;",
  constLine("tz"),
  constLine("fmtTime"),
  constLine("fmtSleepDay"),
  ...["zonedInput", "zoneOffsetMs", "fromBabyInput", "fmtDur"].map(topLevel),
  constLine("toBabyInput"),
  constLine("when"),
  constLine("ALREADY_ANSWERED"),
  constLine("REVIEW_TOO_OLD"),
  constLine("promptKey"),
  constLine("promptPath"),
  // A refusal in the app's words (#253, #527): "already asleep" and the coded refusals.
  /^class ApiError [^]*?^\}/m.exec(APP_JS)[0],
  constLine("ALREADY_SLEEPING"),
  constLine("TAP_REFUSAL_KEYS"),
  constDecl("BULK_PROBLEM_KEYS"),
  topLevel("startStopRefusalText"),
  topLevel("sleepRefusalText"),
  // A sleep deleted meanwhile (#412, #537): closes every sheet about it and reloads.
  "let deleting = null;",
  topLevel("isSleepGone"),
  topLevel("closeGoneSleep"),
  // "Tell us about {baby}" (#455) comes after the questions and has its own test.
  "function checkDetailsPrompt() {}",
  ...["mainScreenBusy", "checkPrompt", "openReview", "answerReview", "openGapPrompt", "onPromptNo", "onPromptAdd",
    "whenProblem", "onWhenSubmit", "openManual", "onSaveManual", "showSheetError", "longSleepQuestion", "logChanged"].map(topLevel),
  // The sheet's over-16 h question (#236): onSaveManual asks it before saving.
  "let manualLongOk = null;",
  constLine("BULK_LONG_MIN"),
  "globalThis.app = { ApiError, checkPrompt, onWhenSubmit, onPromptNo, onPromptAdd, onSaveManual };",
].join("\n");

const NOW = Date.UTC(2026, 11, 7, 12, 43); // a fixed, synthetic moment (14:43 in Israel), whole minutes like the server's suggestions
const MIN = 6e4;
const iso = (ms) => new Date(ms).toISOString();
/** A value from the sandbox, as plain data (objects made in another realm fail deepEqual). */
const plain = (x) => JSON.parse(JSON.stringify(x));

function input(name) { return { name, value: "", max: "", min: "", required: name !== "notes" }; }

/** A fake page and server. `prompt` is what GET /sleep/prompt returns; `post` answers POSTs.
 *  `hold`: that answer waits until the test calls `arrive()` (a slow connection, #194). */
function sandbox({ role = "parent", prompt = null, post = async () => null, hold = false } = {}) {
  let now = NOW;
  class FakeDate extends Date {
    constructor(...a) { if (a.length) super(...a); else super(now); }
    static now() { return now; }
  }
  const els = {};
  const forms = {
    "when-form": { at: input("at") },
    "manual-form": { start_at: input("start_at"), end_at: input("end_at"), notes: input("notes") },
  };
  const $ = (id) => {
    if (forms[id]) return forms[id];
    return (els[id] ||= { id, hidden: false, disabled: false, textContent: "", innerHTML: "", open: false, buttons: [], classList: fakeClassList(),
      showModal() { this.open = true; }, close() { this.open = false; },
      // How often a sheet was scrolled to this element (showSheetError, #463).
      scrolled: 0, scrollIntoView() { this.scrolled += 1; },
      // The quick buttons openReview() writes as HTML: parsed back into clickable fakes.
      querySelectorAll() {
        return [...this.innerHTML.matchAll(/data-answer="(\w+)">([^<]*)</g)].map(([, answer, label]) => {
          const b = { dataset: { answer }, label, click: null, addEventListener(_, fn) { this.click = fn; } };
          this.buttons.push(b);
          return b;
        });
      } });
  };
  $("view-main").hidden = false;
  $("view-log").hidden = true;
  const calls = [];
  const toasts = [];
  let arrive = () => {};
  const ctx = {
    isolate: (s) => (s == null ? "" : String(s)), // i18n.js isolate() without its invisible marks (#44)
    $, t: (k, vars) => (vars ? `${k} ${JSON.stringify(vars)}` : k), toast: (m) => toasts.push(m),
    locale: () => "en-GB",
    state: { baby: { id: "baby-a", name: "Mia", timezone: "Asia/Jerusalem", role }, tap: null, prompt: null, promptsShown: new Set(), log: null, addingFor: null, logChanges: 0 },
    isParent: () => role === "parent",
    document: { querySelector: () => Object.values(els).find((e) => e.open) || null },
    babyPath: (p) => `/api/babies/baby-a${p}`,
    startRequest: () => () => false,
    busy() {}, refreshStatus() { calls.push({ url: "refreshStatus" }); }, openLog() {},
    fillTagChips() {}, readTagChips: () => ({}), tagsBody: () => ({}), rememberSleepTags() {},
    Date: FakeDate, Math, Number, Promise, Intl,
    api: async (url, opts = {}) => {
      calls.push({ url, method: opts.method || "GET", body: opts.body });
      if (!opts.method && hold) return new Promise((resolve) => { arrive = () => resolve({ prompt }); });
      if (!opts.method) return { prompt };
      return post(url, opts.body);
    },
  };
  ctx.globalThis = ctx;
  vm.createContext(ctx);
  vm.runInContext(CODE, ctx);
  const local = (ms) => vm.runInContext(`toBabyInput(${ms})`, ctx);
  return { ctx, app: ctx.app, $, forms, calls, toasts, local, posts: () => calls.filter((c) => c.method === "POST"), arrive: () => arrive() };
}

const STOPPED = {
  kind: "review_auto_stop", gap_key: "s1", night: false, can_still_asleep: true,
  sleep: { id: "s1", start_at: iso(NOW - 5 * 60 * MIN), end_at: iso(NOW - 2 * 60 * MIN), duration_minutes: 180, end_reason: "auto_limit" },
};

test("a consultant is never asked, and the server isn't even called", async () => {
  const s = sandbox({ role: "consultant", prompt: STOPPED });
  await s.app.checkPrompt();
  assert.equal(s.calls.length, 0);
  assert.equal(s.$("when-dialog").open, false);
});

test("'Was this right?' opens the Earlier sheet with the automatic end and both answers", async () => {
  const s = sandbox({ prompt: STOPPED });
  await s.app.checkPrompt();
  assert.equal(s.$("when-dialog").open, true);
  assert.match(s.$("when-title").textContent, /^prompt\.review\.nap .*"baby":"Mia".*"dur":"dur\.hm/);
  assert.equal(s.$("when-cancel").textContent, "prompt.notNow");
  assert.equal(s.$("when-close").hidden, true, "no ✕: that is only on the late WAKE UP question (#159)");
  assert.equal(s.forms["when-form"].at.value, s.local(NOW - 2 * 60 * MIN));
  assert.deepEqual(plain(s.$("when-options").buttons.map((b) => b.dataset.answer)), ["right", "still_asleep"]);
  // Shown once per run: opening the app again doesn't ask the same question again.
  s.$("when-dialog").close();
  await s.app.checkPrompt();
  assert.equal(s.$("when-dialog").open, false);
});

test("no 'Still asleep' when the server says the sleep can't be reopened", async () => {
  const s = sandbox({ prompt: { ...STOPPED, can_still_asleep: false, night: true } });
  await s.app.checkPrompt();
  assert.deepEqual(plain(s.$("when-options").buttons.map((b) => b.dataset.answer)), ["right"]);
  assert.match(s.$("when-title").textContent, /^prompt\.review\.night/);
});

test("Save with the time left as stopped is 'That's right'; another time is 'woke_at'", async () => {
  let s = sandbox({ prompt: STOPPED });
  await s.app.checkPrompt();
  s.app.onWhenSubmit({ preventDefault() {} });
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(plain(s.posts().map((c) => [c.url, c.body])), [["/api/babies/baby-a/sleep/prompt/review", { sleep_id: "s1", answer: "right" }]]);
  assert.equal(s.$("when-dialog").open, false);
  assert.deepEqual(plain(s.toasts), ["prompt.review.kept"]);

  s = sandbox({ prompt: STOPPED });
  await s.app.checkPrompt();
  s.forms["when-form"].at.value = s.local(NOW - 4 * 60 * MIN);
  s.app.onWhenSubmit({ preventDefault() {} });
  await new Promise((r) => setImmediate(r));
  assert.deepEqual(plain(s.posts()[0].body), { sleep_id: "s1", answer: "woke_at", woke_at: iso(NOW - 4 * 60 * MIN) });
  assert.deepEqual(plain(s.toasts), ["when.endUpdated"]);
});

test("a wake-up before the start is refused before sending", async () => {
  const s = sandbox({ prompt: STOPPED });
  await s.app.checkPrompt();
  s.forms["when-form"].at.value = s.local(NOW - 6 * 60 * MIN);
  s.app.onWhenSubmit({ preventDefault() {} });
  assert.match(s.$("when-error").textContent, /^when\.err\.beforeStart/);
  assert.equal(s.posts().length, 0);
});

// #196: a stop on an earlier day comes with its day (the server decides, by the sleep-day
// rules, and sends the local dates); a stop today keeps the plain question.
const EARLIER_DAY = { ...STOPPED, can_still_asleep: false, stopped_on: "2026-12-05", started_on: "2026-12-05" };

test("'Was this right?' about a stop on an earlier day names that day", async () => {
  const s = sandbox({ prompt: EARLIER_DAY });
  await s.app.checkPrompt();
  assert.match(s.$("when-title").textContent, /^prompt\.review\.napOnDay .*"day":"Sat 5 Dec".*"time":"\d\d:\d\d"/);
  const night = sandbox({ prompt: { ...EARLIER_DAY, night: true } });
  await night.app.checkPrompt();
  assert.match(night.$("when-title").textContent, /^prompt\.review\.nightOnDay .*"day":"Sat 5 Dec"/);
});

test("'Was this right?' about a stop today names no day", async () => {
  const s = sandbox({ prompt: { ...STOPPED, stopped_on: null, started_on: null } });
  await s.app.checkPrompt();
  assert.doesNotMatch(s.$("when-title").textContent, /OnDay|"day"/);
});

test("the 'before the start' error names the start's day when the server gives one", async () => {
  const s = sandbox({ prompt: EARLIER_DAY });
  await s.app.checkPrompt();
  s.forms["when-form"].at.value = s.local(NOW - 6 * 60 * MIN);
  s.app.onWhenSubmit({ preventDefault() {} });
  assert.match(s.$("when-error").textContent, /^when\.err\.beforeStartOnDay .*"day":"Sat 5 Dec".*"time":"\d\d:\d\d"/);
  assert.equal(s.posts().length, 0);
});

test("'Still asleep' sends its answer; 'already answered' on the other phone just closes", async () => {
  let s = sandbox({ prompt: STOPPED });
  await s.app.checkPrompt();
  await s.$("when-options").buttons.find((b) => b.dataset.answer === "still_asleep").click();
  assert.deepEqual(plain(s.posts()[0].body), { sleep_id: "s1", answer: "still_asleep" });
  assert.deepEqual(plain(s.toasts), ["sleep.reopened"]);

  s = sandbox({ prompt: STOPPED, post: async () => { throw new Error("This question has already been answered"); } });
  await s.app.checkPrompt();
  await s.$("when-options").buttons[0].click();
  assert.equal(s.$("when-dialog").open, false);
  assert.deepEqual(plain(s.toasts), ["prompt.answered"]);

  s = sandbox({ prompt: STOPPED, post: async () => { throw new Error("Overlaps an existing sleep entry"); } });
  await s.app.checkPrompt();
  await s.$("when-options").buttons[0].click();
  assert.equal(s.$("when-dialog").open, true);
  assert.equal(s.$("when-error").textContent, "Overlaps an existing sleep entry");
  assert.equal(s.$("when-error").scrolled, 1, "brought into view, also on a short screen (#463)");
});

test("#527: a refused answer shows the app's words when it has them, else the server's text", async () => {
  const cases = [
    // The other parent tapped SLEEP meanwhile: no code, recognised by its text (TAP_REFUSAL_KEYS).
    ["still_asleep", { message: "Baby is already sleeping", status: 409 }, "main.tapAlreadyAsleep"],
    // A coded refusal ("overlaps_existing") only comes with a changed time: its own test below.
    // No words for it: the server's text, as before (out of scope in #527).
    ["still_asleep", { message: "Only the most recent sleep can be reopened", status: 409 }, "Only the most recent sleep can be reopened"],
    // A lost connection and a server error: what api() put in the message, as before.
    ["right", { message: "common.err.network", status: 0 }, "common.err.network"],
    ["right", { message: "common.err.server", status: 503 }, "common.err.server"],
  ];
  for (const [answer, { message, status, code }, shown] of cases) {
    let ApiError;
    const s = sandbox({ prompt: STOPPED, post: async () => { throw Object.assign(new ApiError(message, status), code ? { code } : {}); } });
    ({ ApiError } = s.app);
    await s.app.checkPrompt();
    await s.$("when-options").buttons.find((b) => b.dataset.answer === answer).click();
    assert.equal(s.$("when-dialog").open, true, message); // the sheet stays open
    assert.equal(s.$("when-error").textContent, shown, message);
    assert.deepEqual(plain(s.toasts), [], message); // nothing saved, so no toast
  }
});

test("#527: a coded refusal of a changed time shows the Add / Edit sheet's words for it", async () => {
  // Only "woke_at" changes the sleep (answer_review -> update_session), so only a Save with
  // another time can be refused as overlapping; "That's right" only marks it reviewed.
  let ApiError;
  const s = sandbox({ prompt: STOPPED, post: async () => {
    throw Object.assign(new ApiError("Overlaps an existing sleep entry", 409), { code: "overlaps_existing" });
  } });
  ({ ApiError } = s.app);
  await s.app.checkPrompt();
  s.forms["when-form"].at.value = s.local(NOW - 3 * 60 * MIN);
  s.app.onWhenSubmit({ preventDefault() {} });
  await new Promise((r) => setImmediate(r));
  assert.equal(s.posts()[0].body.answer, "woke_at");
  assert.equal(s.$("when-dialog").open, true); // the sheet stays open
  assert.equal(s.$("when-error").textContent, "bulk.err.overlapsLog");
  assert.deepEqual(plain(s.toasts), []); // nothing saved, so no toast
});

test("#245: an answer about a stop older than the lookback closes with its own toast", async () => {
  // The server's 409 for it: English text plus the code (services/prompts.py REVIEW_TOO_OLD).
  const tooOld = Object.assign(new Error("This stop is too long ago to answer here"), { code: "review_too_old" });
  for (const answer of ["right", "still_asleep"]) {
    const s = sandbox({ prompt: STOPPED, post: async () => { throw tooOld; } });
    await s.app.checkPrompt();
    await s.$("when-options").buttons.find((b) => b.dataset.answer === answer).click();
    assert.equal(s.$("when-dialog").open, false, answer);
    assert.equal(s.$("when-error").textContent, "", answer); // no English text in the sheet
    assert.deepEqual(plain(s.toasts), ["prompt.tooOld"], answer); // not "another phone"
  }
  // "woke_at": a time picked and saved.
  const s = sandbox({ prompt: STOPPED, post: async () => { throw tooOld; } });
  await s.app.checkPrompt();
  s.forms["when-form"].at.value = s.local(NOW - 3 * 60 * MIN);
  s.app.onWhenSubmit({ preventDefault() {} });
  await new Promise((r) => setImmediate(r));
  assert.equal(s.posts()[0].body.answer, "woke_at");
  assert.equal(s.$("when-dialog").open, false);
  assert.deepEqual(plain(s.toasts), ["prompt.tooOld"]);
});

test("#537: an answer about a sleep deleted meanwhile closes the sheet and reloads Today", async () => {
  for (const answer of ["right", "still_asleep", "woke_at"]) {
    let ApiError;
    const s = sandbox({ prompt: STOPPED, post: async () => { throw new ApiError("Sleep entry not found", 404); } });
    ({ ApiError } = s.app);
    await s.app.checkPrompt();
    if (answer === "woke_at") {
      s.forms["when-form"].at.value = s.local(NOW - 3 * 60 * MIN);
      s.app.onWhenSubmit({ preventDefault() {} });
      await new Promise((r) => setImmediate(r));
    } else {
      await s.$("when-options").buttons.find((b) => b.dataset.answer === answer).click();
    }
    assert.equal(s.posts()[0].body.answer, answer);
    assert.equal(s.$("when-dialog").open, false, answer);
    assert.equal(s.$("when-error").textContent, "", answer); // not the server's English
    assert.deepEqual(plain(s.toasts), ["comments.sleepGone"], answer);
    assert.equal(s.calls.filter((c) => c.url === "refreshStatus").length, 1, answer);
  }
});

test("#537: a late 404 after the sheet closed or moved to another sleep changes nothing", async () => {
  for (const meanwhile of ["closed", "another sleep"]) {
    let ApiError, refuse;
    const s = sandbox({ prompt: STOPPED, post: () => new Promise((_, reject) => { refuse = reject; }) });
    ({ ApiError } = s.app);
    await s.app.checkPrompt();
    const sent = s.$("when-options").buttons.find((b) => b.dataset.answer === "right").click();
    if (meanwhile === "closed") s.$("when-dialog").close();
    else vm.runInContext('when.sleep = { ...when.sleep, id: "s2" }', s.ctx);
    refuse(new ApiError("Sleep entry not found", 404));
    await sent;
    assert.deepEqual(plain(s.toasts), [], meanwhile);
    assert.equal(s.calls.filter((c) => c.url === "refreshStatus").length, 0, meanwhile);
    assert.equal(s.$("when-error").textContent, "", meanwhile);
  }
});

const NIGHT = { kind: "missing_night", gap_key: "2026-12-06", night_date: "2026-12-06",
  suggested_start: iso(Date.UTC(2026, 11, 6, 17)), suggested_end: iso(Date.UTC(2026, 11, 7, 5)) };
const FORGOT = { kind: "forgot_sleep", gap_key: "s9", awake_since: iso(NOW - 370 * MIN),
  suggested_start: iso(NOW - 205 * MIN), suggested_end: iso(NOW - MIN) };

test("'No night sleep logged': No sends answer 'no' to its endpoint", async () => {
  const s = sandbox({ prompt: NIGHT });
  await s.app.checkPrompt();
  assert.equal(s.$("prompt-dialog").open, true);
  assert.match(s.$("prompt-question").textContent, /^prompt\.night\.question .*"day":"Sun 6 Dec"/);
  assert.equal(s.$("prompt-add").textContent, "prompt.add");
  await s.app.onPromptNo();
  assert.deepEqual(plain(s.posts().map((c) => [c.url, c.body])), [["/api/babies/baby-a/sleep/prompt/missing-night", { gap_key: "2026-12-06", answer: "no" }]]);
  assert.equal(s.$("prompt-dialog").open, false);
});

test("'Did you forget…?': the time awake, then Add it saves through the question", async () => {
  const s = sandbox({ prompt: FORGOT });
  await s.app.checkPrompt();
  assert.match(s.$("prompt-question").textContent, /"dur":"dur\.hm/);
  // The same "Add it" as the missing night (Yotam on PR #179).
  assert.equal(s.$("prompt-add").textContent, "prompt.add");
  s.app.onPromptAdd();
  assert.equal(s.$("prompt-dialog").open, false);
  assert.equal(s.$("manual-dialog").open, true);
  assert.equal(s.$("manual-title").textContent, "prompt.forgot.addTitle");
  assert.equal(s.$("manual-several").hidden, true);
  const f = s.forms["manual-form"];
  assert.equal(f.start_at.value, s.local(NOW - 205 * MIN));
  assert.equal(f.end_at.value, s.local(NOW - MIN));
  await s.app.onSaveManual({ preventDefault() {}, target: f });
  const [call] = s.posts();
  assert.equal(call.url, "/api/babies/baby-a/sleep/prompt/forgot-sleep");
  assert.equal(call.body.gap_key, "s9");
  assert.equal(call.body.answer, "add");
  assert.deepEqual([call.body.sleep.start_at, call.body.sleep.end_at], [iso(NOW - 205 * MIN), iso(NOW - MIN)]);
  assert.deepEqual(plain(s.toasts), ["manual.added"]);
});

test("the plain Add sheet after a question still adds a plain sleep", async () => {
  const s = sandbox({ prompt: FORGOT });
  await s.app.checkPrompt();
  s.app.onPromptAdd();
  s.$("manual-dialog").close();
  vm.runInContext("openManual()", s.ctx);
  assert.equal(s.$("manual-title").textContent, "manual.addTitle");
  const f = s.forms["manual-form"];
  f.start_at.value = s.local(NOW - 60 * MIN); f.end_at.value = s.local(NOW - 30 * MIN);
  await s.app.onSaveManual({ preventDefault() {}, target: f });
  assert.equal(s.posts()[0].url, "/api/babies/baby-a/sleep");
});

test("no question over another open sheet or while a tap is being saved", async () => {
  let s = sandbox({ prompt: FORGOT });
  s.$("manual-dialog").showModal();
  await s.app.checkPrompt();
  assert.equal(s.calls.length, 0);
  s = sandbox({ prompt: FORGOT });
  s.ctx.state.tap = { babyId: "baby-a" };
  await s.app.checkPrompt();
  assert.equal(s.calls.length, 0);
});

test("#194: a sleep added on this phone while the question was on its way: it doesn't open", async () => {
  const s = sandbox({ prompt: FORGOT, hold: true });
  const asking = s.app.checkPrompt();
  // The parent opens the Add sheet and saves a sleep before the slow answer arrives.
  vm.runInContext("openManual()", s.ctx);
  const f = s.forms["manual-form"];
  f.start_at.value = s.local(NOW - 200 * MIN); f.end_at.value = s.local(NOW - 20 * MIN);
  await s.app.onSaveManual({ preventDefault() {}, target: f });
  assert.equal(s.posts()[0].url, "/api/babies/baby-a/sleep");
  assert.equal(s.$("manual-dialog").open, false);
  s.arrive(); await asking;
  assert.equal(s.$("prompt-dialog").open, false);
  assert.equal(s.ctx.state.promptsShown.size, 0, "not marked as shown: the next check may ask it");
});
