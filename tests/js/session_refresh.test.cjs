// Staying signed in (#28), run in node with the real supabase-js and a fake Supabase + API.
//
// The installed app used to land people on the log-in screen after a while: when the access
// token had expired and refreshing it failed for a temporary reason (no network, Supabase or our
// server restarting), the app signed out or showed log-in. This loads the vendored supabase-js
// (static/vendor/supabase-*.js) and the real session code from app.js (newSupabaseClient,
// supabaseFetch, refreshFailure, token, apiFetch, api, onAuthChange, route, onResume) into one
// sandbox, with a fake fetch that plays Supabase Auth and our API, and a virtual clock (so
// supabase-js's retry back-off and "hours later" take no real time). It checks:
//   - expired access token + valid refresh token: refreshed, the app opens, still signed in;
//   - the refresh fails for a temporary reason (no network, 500, 503, 429): the "can't reach the
//     server" screen, the session kept, and the app opens once the refresh works;
//   - Supabase refuses the refresh token (refresh_token_not_found, invalid_grant): signed out,
//     log-in screen with "Please log in again";
//   - an API 401: refresh and resend; a temporary refresh failure keeps the session; a 401 for
//     the brand-new token too signs out with "Please log in again";
//   - Log out (also offline, hours after the token expired): log-in screen without that message,
//     nothing saved; this person's waiting taps and not-saved list are deleted from the phone,
//     another person's stay (#261); so are the invite they opened, the last baby chosen, and the
//     sleep tags and hidden invite card of their babies, while another baby's and the phone's
//     settings (language, night mode...) stay (#363), also for a baby whose access has ended,
//     and this tab's emailClashSeen goes;
//   - a forced sign-out (refresh token refused, a 401 for the new token) keeps the waiting taps,
//     the not-saved list and the other items above (#363), so they sync after signing in again, and closes the "Log out?"
//     question if it was open (#261);
//   - back to the app after hours: the session is refreshed before the API is called;
//   - after a refresh failed for a temporary reason, supabase-js answers every refresh of that
//     refresh token from a cached failure for 60 s, without sending anything (#114): "Try again"
//     (and the automatic retries, which run the same retryOffline()), the `online` event and
//     coming back to the app still send a refresh, and open the app once the network is back; a
//     refresh token Supabase refuses by then still leads to log-in;
//   - the first open with a failing refresh shows "can't reach the server" after 10 s, not after
//     supabase-js's ~25 s of retries, and opens by itself as soon as one of those retries works;
//   - clearing that cached failure never sends one refresh token twice: callers join the refresh
//     that is running (#114).
// Run by tests/test_session_refresh_js.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const STATIC = path.join(__dirname, "..", "..", "src", "baby_sleep", "static");
const APP_JS = fs.readFileSync(path.join(STATIC, "app.js"), "utf8");
const VENDOR = fs.readdirSync(path.join(STATIC, "vendor")).find((f) => /^supabase-[\d.]+\.js$/.test(f));
const SUPABASE_JS = fs.readFileSync(path.join(STATIC, "vendor", VENDOR), "utf8");

// The offline queue's module (#26), which app.js imports: its exports become plain names here.
const QUEUE_JS = fs.readFileSync(path.join(STATIC, "tapqueue.js"), "utf8").replace(/^export /gm, "");

const SB_URL = "https://sbtest.supabase.co";
const STORAGE_KEY = "sb-sbtest-auth-token"; // supabase-js: sb-<first part of the host>-auth-token
const HOUR = 3600 * 1000;

/** Source of a top-level `function name` / `async function name` / `class name` in app.js: from
 * its first line to the first `}` at the start of a line (as in tests/js/chat_request_id.test.cjs). */
function topLevel(kind, name) {
  const start = new RegExp(`^(?:async\\s+)?${kind}\\s+${name}\\b`, "m").exec(APP_JS);
  assert.ok(start, `${name} not found in app.js`);
  const end = /^\}/m.exec(APP_JS.slice(start.index));
  return APP_JS.slice(start.index, start.index + end.index + 1);
}

const { constLine } = require("./helpers.cjs");

// What the code under test calls but this test doesn't check: recorded into `screens`.
const STUBS = `
const state = { sb: null, me: null, baby: null, recovering: false, loggingOut: false,
  // A comment's unsent text and the Sends in flight (#525): a sign-out drops them.
  commentsSending: new Set(), unsentComments: new Map(), signOuts: 0 };
const t = (key) => key;
const screens = [];
const views = { "view-offline": { hidden: true }, "view-main": { hidden: false }, "view-log": { hidden: true },
  "sleep-dialog": { open: false }, toast: { hidden: false }, "offline-retry": { disabled: false }, "offline-status": { textContent: "" },
  // The "Log out?" question (#261): a forced sign-out closes it.
  "logout-dialog": { open: false, close() { this.open = false; } } };
const $ = (id) => views[id];
function show(view) { screens.push(view); }
function cancelTap() {}
function stopSync() {} // the offline queue (#26) has its own tests
function forgetBabyDetailsForms() {} // the baby details forms (#455): e2e/test_baby_details.py
function showAuth(notice = "") { screens.push(notice ? "auth: " + notice : "auth"); }
// The offline screen without its timer (tests/js/offline_retry.test.cjs covers the timer): it
// records the step to retry, and the real retryOffline() below runs it.
const offline = { retry: null, timer: null, delayMs: 0, retrying: false };
function showOffline(retry) { screens.push("offline"); offline.retry = retry; }
function busy(btn, on) { btn.disabled = on; }
async function pendingInviteInfo() { return null; }
const isConsultantAccount = () => false;
const isParent = () => true;
function openLog() { screens.push("log"); }
// localStorage as app.js's store wraps it: the offline queue (#26) keeps its taps there.
const store = { get: (k) => localStorage.getItem(k), set: (k, v) => localStorage.setItem(k, v), del: (k) => localStorage.removeItem(k) };
function fillBabyList() {}
function applyTheme() {} // night mode: not part of these tests
function setBabySex() {} // the Hebrew wording by sex (#549): not part of these tests
function forgetCard() {} // the "Last night" card on Trends (#315): not part of these tests
function openMain() { screens.push("main"); }
function openPickBaby() { screens.push("pick baby"); } // "Which baby?" (#363): its own e2e test
async function refreshStatus() {
  try { await api("/api/babies/b1/sleep/status"); screens.push("status shown"); }
  catch (e) { screens.push("toast: " + e.message); }
}
function checkPrompt() {} // the questions about the log (#30) have their own test
// The unread-comments badge (#20) has its own test; here only whether it is refreshed.
function refreshUnread() { state.unreadRefreshes = (state.unreadRefreshes || 0) + 1; }
`;

const CODE = [
  STUBS,
  topLevel("class", "ApiError"),
  topLevel("function", "newSupabaseClient"),
  topLevel("function", "supabaseFetch"),
  topLevel("function", "refreshFailure"),
  topLevel("function", "token"),
  topLevel("function", "forgetFailedRefresh"),
  topLevel("function", "withTimeLimit"),
  constLine("SIGN_IN_WAIT_MS"),
  topLevel("function", "apiFetch"),
  topLevel("function", "beforeDeadline"),
  topLevel("function", "noAnswer"),
  topLevel("function", "api"),
  topLevel("function", "isTemporary"),
  topLevel("function", "onAuthChange"),
  topLevel("function", "forgetUnsentComments"), // called by onAuthChange on SIGNED_OUT (#525)
  topLevel("function", "route"),
  topLevel("function", "openBaby"), // called by route() once the baby is known (#363)
  topLevel("function", "noticeEmailClash"), // called by route(); returns at once without a clash
  topLevel("function", "onResume"),
  topLevel("function", "logOut"),
  // What Log out deletes from the phone (#261): the real queue and its clean-up.
  QUEUE_JS,
  constLine("tapQueue"),
  constLine("droppedTaps"),
  constLine("sync"),
  topLevel("function", "forgetPhoneTaps"),
  topLevel("function", "forgetPerson"),
  topLevel("function", "forgetBabyOnPhone"),
  "let detailsSheet = null;", // onResume re-checks an open "Tell us about {baby}" (#486): none here
  topLevel("function", "retryOffline"),
  topLevel("function", "onOnline"),
  "globalThis.app = { state, screens, views, offline, ApiError, newSupabaseClient, token, apiFetch, api, isTemporary, onAuthChange, route, onResume, logOut, refreshFailure, retryOffline, onOnline, tapQueue, droppedTaps };",
].join("\n");

/** A fresh sandbox: the browser bits supabase-js looks for, a virtual clock, and a fake fetch
 * playing Supabase Auth (`refresh` says how it answers a refresh) and our API. */
function world({ refresh = "ok", session = "expired" } = {}) {
  const clock = { now: Date.UTC(2026, 11, 6, 3, 0, 0) };
  const RealDate = Date;
  class FakeDate extends RealDate {
    constructor(...a) { if (a.length) super(...a); else super(clock.now); }
    static now() { return clock.now; }
  }
  // A virtual timer queue: whenever nothing else is left to run (no pending promise callbacks),
  // the timer due first fires and the clock jumps to its due time, as if that time had passed.
  const timers = {
    queue: new Map(), nextId: 1, pumping: false,
    add(fn, ms, args) {
      const id = this.nextId++;
      this.queue.set(id, { due: clock.now + Math.max(0, Number(ms) || 0), fn, args });
      this.pump();
      return id;
    },
    clear(id) { this.queue.delete(id); },
    pump() {
      if (this.pumping) return;
      this.pumping = true;
      setImmediate(() => {
        this.pumping = false;
        if (!this.queue.size) return;
        const [id, next] = [...this.queue].reduce((a, b) => (b[1].due < a[1].due ? b : a));
        this.queue.delete(id);
        clock.now = Math.max(clock.now, next.due);
        next.fn(...next.args);
        this.pump();
      });
    },
  };
  const storage = new Map();
  const tabStorage = new Map(); // sessionStorage: what this tab keeps (e.g. emailClashSeen)
  const tokens = new Map(); // access token -> expiry (ms); what our API accepts
  const requests = []; // "POST refresh", "GET /api/me access-1", ...
  const w = { clock, timers, storage, tabStorage, tokens, requests, refresh, deactivated: false, issued: 0, rotatedOut: new Set(),
    refreshedOk: [], // the refresh token of each refresh that succeeded, in order
    babies: [{ id: "b1", name: "Synthetic", has_access: true, role: "parent" }] }; // u1's, as /api/me lists them
  /** Waits until every timer has fired (e.g. supabase-js has given up its retries) and nothing
   * else has run for a few turns (e.g. a request started without being awaited has finished). */
  w.idle = async () => {
    for (let quiet = 0; quiet < 5; quiet = timers.queue.size || timers.pumping ? 0 : quiet + 1) {
      await new Promise((r) => setImmediate(r));
    }
  };
  /** The requests sent since `mark` (an index into `requests`). */
  w.since = (mark) => requests.slice(mark);

  const issue = () => {
    w.issued += 1;
    const access = `access-${w.issued}`;
    tokens.set(access, clock.now + HOUR);
    return { access_token: access, refresh_token: `refresh-${w.issued}`, token_type: "bearer", expires_in: 3600,
      expires_at: Math.floor((clock.now + HOUR) / 1000), user: { id: "00000000-0000-0000-0000-000000000031", email: "synthetic.parent@example.com" } };
  };
  const json = (status, body) => new Response(body === null ? null : JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

  async function fakeFetch(input, init = {}) {
    const url = String(input?.url ?? input);
    const method = init.method || "GET";
    if (url.startsWith(`${SB_URL}/auth/v1/token?grant_type=refresh_token`)) {
      requests.push("POST refresh");
      const kind = w.refresh;
      if (kind === "network") throw new TypeError("Failed to fetch");
      if (kind === "500" || kind === "503") return json(Number(kind), { message: "upstream error" });
      if (kind === "429") return json(429, { code: "over_request_rate_limit", message: "Request rate limit reached" });
      if (kind === "not_found") return json(400, { code: "refresh_token_not_found", message: "Invalid Refresh Token: Refresh Token Not Found" });
      if (kind === "invalid_grant") return json(400, { error: "invalid_grant", error_description: "Invalid Refresh Token: Already Used" });
      w.refreshedOk.push(JSON.parse(init.body).refresh_token);
      return json(200, issue());
    }
    if (url.startsWith(`${SB_URL}/auth/v1/logout`)) { requests.push("POST logout"); return json(204, null); }
    if (url.startsWith("/api/")) {
      const auth = new Headers(init.headers).get("Authorization") || "";
      const access = auth.replace(/^Bearer /, "");
      requests.push(`${method} ${url} ${access || "-"}`);
      const ok = tokens.has(access) && tokens.get(access) > clock.now && !w.rotatedOut.has(access) && !w.deactivated;
      if (!ok) return json(401, { detail: "Not authenticated" });
      if (url === "/api/me") return json(200, { id: "u1", account_type: "parent", babies: w.babies });
      return json(200, { is_sleeping: false });
    }
    throw new Error(`unexpected fetch ${url}`);
  }

  const ctx = {
    // supabase-js logs each failed refresh; the test checks the outcome instead.
    console: { ...console, warn() {}, error() {}, debug() {} }, URL, Response, Headers, Request, AbortController, TextEncoder, TextDecoder, atob, btoa,
    crypto: globalThis.crypto, structuredClone, queueMicrotask, Date: FakeDate,
    // Virtual timers (see `timers` below): supabase-js's retry back-off (up to ~25 s), the
    // sign-in time limit and the 60 s "don't retry yet" pause take no real time, in due order.
    setTimeout: (fn, ms = 0, ...a) => timers.add(fn, ms, a),
    clearTimeout: (id) => timers.clear(id), setInterval: () => 0, clearInterval: () => {},
    localStorage: { getItem: (k) => (storage.has(k) ? storage.get(k) : null), setItem: (k, v) => storage.set(k, String(v)), removeItem: (k) => storage.delete(k) },
    sessionStorage: { getItem: (k) => (tabStorage.has(k) ? tabStorage.get(k) : null), setItem: (k, v) => tabStorage.set(k, String(v)), removeItem: (k) => tabStorage.delete(k) },
    document: { visibilityState: "visible" },
    location: { href: "https://app.test/", hash: "", search: "", origin: "https://app.test", pathname: "/" },
    addEventListener() {}, removeEventListener() {}, WebSocket: class {},
    fetch: fakeFetch,
  };
  ctx.window = ctx;
  vm.createContext(ctx);
  vm.runInContext(SUPABASE_JS, ctx);
  vm.runInContext(CODE, ctx);

  // The session saved by an earlier visit: access-0 expired an hour ago, or still good.
  const expiresAt = session === "expired" ? clock.now - HOUR : clock.now + HOUR;
  if (session !== "none") {
    tokens.set("access-0", expiresAt);
    storage.set(STORAGE_KEY, JSON.stringify({ access_token: "access-0", refresh_token: "refresh-0", token_type: "bearer",
      expires_in: 3600, expires_at: Math.floor(expiresAt / 1000), user: { id: "00000000-0000-0000-0000-000000000031" } }));
  }
  const app = ctx.app;
  w.app = app;
  w.saved = () => JSON.parse(storage.get(STORAGE_KEY) || "null");
  /** What connect() does once /api/config answered. */
  w.connect = async () => {
    w.lastConnect = clock.now;
    app.state.sb = app.newSupabaseClient({ supabase_url: SB_URL, supabase_publishable_key: "sb_publishable_test" });
    app.state.sb.auth.onAuthStateChange(app.onAuthChange);
    await app.route();
  };
  return w;
}

test("expired access token + valid refresh token: refreshed, the app opens, still signed in", async () => {
  const w = world({ refresh: "ok", session: "expired" });
  await w.connect();
  assert.equal(w.app.screens.at(-1), "main", w.app.screens.join(" | "));
  assert.ok(!w.app.screens.some((s) => s.startsWith("auth")), w.app.screens.join(" | "));
  assert.equal(w.saved().refresh_token, "refresh-1", "the new session is saved");
  const me = w.requests.filter((r) => r.startsWith("GET /api/me"));
  assert.deepEqual(me, ["GET /api/me access-1"], "the API is only called with the refreshed token");
  assert.ok(w.requests.indexOf("POST refresh") < w.requests.indexOf(me[0]));
});

for (const kind of ["network", "500", "503", "429"]) {
  test(`refresh fails (${kind}): "can't reach the server", session kept, opens once it works`, async () => {
    const w = world({ refresh: kind, session: "expired" });
    await w.connect();
    assert.deepEqual([...w.app.screens], ["offline"], "not the log-in screen");
    assert.equal(w.saved()?.refresh_token, "refresh-0", "the saved session is kept");
    assert.ok(!w.requests.includes("POST logout"));
    assert.ok(!w.requests.some((r) => r.startsWith("GET /api/me")), "no API call with the expired token");

    // The phone is back online. supabase-js waits 60 s before retrying the same refresh token;
    // the retry screen's timer reaches that soon (3, 6, 12, 24, 30 s...).
    w.refresh = "ok";
    w.clock.now += 61 * 1000;
    await w.app.route();
    assert.equal(w.app.screens.at(-1), "main", w.app.screens.join(" | "));
    assert.equal(w.saved().refresh_token, "refresh-1");
  });
}

for (const kind of ["not_found", "invalid_grant"]) {
  test(`Supabase refuses the refresh token (${kind}): signed out, "Please log in again"`, async () => {
    const w = world({ refresh: kind, session: "expired" });
    await w.connect();
    assert.equal(w.saved(), null, "the session is removed");
    assert.ok(w.app.screens.includes("auth: auth.err.loginAgain"), w.app.screens.join(" | "));
    assert.ok(!w.app.screens.includes("offline") && !w.app.screens.includes("main"), w.app.screens.join(" | "));
  });
}

test("API 401 for a token the server no longer takes: refreshed and resent, still signed in", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  assert.equal(w.app.screens.at(-1), "main");
  w.rotatedOut.add("access-0"); // e.g. Supabase rotated its signing key
  const body = await w.app.api("/api/babies/b1/sleep/status");
  assert.deepEqual(body, { is_sleeping: false });
  assert.deepEqual(w.requests.slice(-3), ["GET /api/babies/b1/sleep/status access-0", "POST refresh", "GET /api/babies/b1/sleep/status access-1"]);
  assert.equal(w.saved().refresh_token, "refresh-1");
});

for (const kind of ["network", "503"]) {
  test(`API 401, then the refresh fails (${kind}): a temporary error, still signed in`, async () => {
    const w = world({ refresh: "ok", session: "valid" });
    await w.connect();
    w.rotatedOut.add("access-0");
    w.refresh = kind;
    await assert.rejects(w.app.api("/api/babies/b1/sleep/status"), (e) => {
      assert.ok(w.app.isTemporary(e), `temporary, got status ${e.status}`);
      assert.equal(e.message, kind === "network" ? "common.err.network" : "common.err.server");
      return true;
    });
    assert.equal(w.saved()?.refresh_token, "refresh-0", "the saved session is kept");
    assert.ok(!w.requests.includes("POST logout"));
    assert.ok(!w.app.screens.some((s) => s.startsWith("auth")), w.app.screens.join(" | "));
  });
}

test("API 401 even for the brand-new token after a refresh: signed out, \"Please log in again\"", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  w.deactivated = true; // the server refuses this account whatever the token
  await assert.rejects(w.app.api("/api/babies/b1/sleep/status"), (e) => e.status === 401 && e.message === "auth.err.loginAgain");
  assert.deepEqual(w.requests.slice(-3, -1), ["POST refresh", "GET /api/babies/b1/sleep/status access-1"], "one refresh, one resend");
  assert.equal(w.saved(), null, "the session is removed");
  assert.equal(w.app.screens.at(-1), "auth: auth.err.loginAgain");
});

test("Log out: the log-in screen, without \"Please log in again\"", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  await w.app.logOut(); // what the Log out button runs
  assert.equal(w.saved(), null);
  assert.equal(w.app.screens.at(-1), "auth");
  assert.equal(w.app.state.loggingOut, false);
});

test("Log out while offline, hours after the token expired: still logs out", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  w.clock.now += 9 * HOUR; // the access token expired long ago
  w.refresh = "network"; // and the phone is offline: no refresh, no logout call possible
  await w.app.logOut();
  assert.equal(w.saved(), null, "the session saved on the phone is removed");
  assert.equal(w.app.screens.at(-1), "auth", w.app.screens.join(" | "));
  assert.ok(!w.app.screens.includes("auth: auth.err.loginAgain"), "no \"Please log in again\" after Log out");
  assert.equal(w.app.state.loggingOut, false);
});

/** Waiting taps and not-saved lists of u1 (signed in) and u2 (another parent on this phone). */
function tapsOnThePhone(w) {
  w.app.tapQueue.add({ userId: "u1", babyId: "b1", isSleeping: false, at: "2026-12-06T01:00:00.000Z" });
  w.app.tapQueue.add({ userId: "u2", babyId: "b1", isSleeping: false, at: "2026-12-06T01:05:00.000Z" });
  w.app.tapQueue.add({ userId: "u1", babyId: "b1", isSleeping: true, at: "2026-12-06T02:00:00.000Z" });
  w.app.droppedTaps.add({ userId: "u1", babyId: "b1", isSleeping: true, at: "2026-12-05T23:00:00.000Z" }, "refused");
  w.app.droppedTaps.add({ userId: "u2", babyId: "b1", isSleeping: true, at: "2026-12-05T22:00:00.000Z" }, "refused");
}
const u2Only = (raw) => JSON.stringify(JSON.parse(raw).filter((x) => x.userId === "u2"));

test("Log out offline with 2 taps waiting: they're deleted, the other parent's stay, log-in without \"Please log in again\"", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  tapsOnThePhone(w);
  const u2 = { q: u2Only(w.storage.get("tapQueue")), d: u2Only(w.storage.get("droppedTaps")) };
  w.clock.now += 9 * HOUR;
  w.refresh = "network";
  await w.app.logOut(); // what "Log out anyway" runs
  assert.equal(w.saved(), null);
  assert.equal(w.app.screens.at(-1), "auth", w.app.screens.join(" | "));
  assert.ok(!w.app.screens.includes("auth: auth.err.loginAgain"));
  assert.deepEqual([...w.app.tapQueue.all().map((i) => i.userId)], ["u2"]);
  assert.deepEqual([...w.app.droppedTaps.all().map((x) => x.userId)], ["u2"]);
  assert.equal(w.storage.get("tapQueue"), u2.q, "u2's waiting tap, byte for byte");
  assert.equal(w.storage.get("droppedTaps"), u2.d, "u2's not-saved list, byte for byte");
});

/** u1's other items on the phone (#363): the invite they opened, the last baby chosen, and for
 *  their baby b1 the last sleep tags and the hidden invite card; the same two for b9, a baby u1
 *  doesn't belong to (another person's); a "Not now" to "Tell us about {baby}", which lasts
 *  until 07:00 also after Log out (#455); and the phone's settings, which are nobody's. */
const PERSONAL = { pendingInvite: "tok-opened-by-u1", babyId: "b1", "sleepTags:b1": '{"where":"crib","how":null}', "inviteCardDismissed:b1": "1" };
const NOT_U1 = { "sleepTags:b9": '{"where":null,"how":"breast"}', "inviteCardDismissed:b9": "1", "detailsLater:b1": "2026-12-10",
  lang: "he", nightMode: "always", trendsDays: "14", dashCenter: "median", installHintDismissed: "1" };
function personalOnThePhone(w) {
  for (const [k, v] of Object.entries({ ...PERSONAL, ...NOT_U1 })) w.storage.set(k, v);
}
const stored = (w, keys) => Object.fromEntries(Object.keys(keys).map((k) => [k, w.storage.get(k) ?? null]));

test("Log out offline: the invite opened, the last baby and u1's babies' items go; another baby's and the settings stay", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  personalOnThePhone(w);
  w.clock.now += 9 * HOUR;
  w.refresh = "network"; // offline: Log out must still clear them (#28)
  await w.app.logOut();
  assert.equal(w.saved(), null);
  assert.equal(w.app.screens.at(-1), "auth", w.app.screens.join(" | "));
  assert.deepEqual(stored(w, PERSONAL), Object.fromEntries(Object.keys(PERSONAL).map((k) => [k, null])));
  assert.deepEqual(stored(w, NOT_U1), NOT_U1, "byte for byte");
});

test("Log out online clears them too, before the log-in screen looks for an opened invite", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  personalOnThePhone(w);
  await w.app.logOut();
  assert.equal(w.app.screens.at(-1), "auth");
  assert.equal(w.storage.get("pendingInvite"), undefined);
  assert.deepEqual(stored(w, NOT_U1), NOT_U1);
});

test("Log out removes the items of a baby whose access has ended, and keeps another family's", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  // /api/me lists every membership, an ended one too (has_access false): its keys are u1's.
  w.babies = [{ id: "b1", name: "Synthetic", has_access: true, role: "parent" },
    { id: "b3", name: "Synthetic Ended", has_access: false, role: "consultant" }];
  await w.connect();
  const ended = { "sleepTags:b3": '{"where":"crib","how":null}', "inviteCardDismissed:b3": "1" };
  const others = { "sleepTags:b2": '{"where":null,"how":"rocking"}', "inviteCardDismissed:b2": "1" };
  for (const [k, v] of Object.entries({ ...ended, ...others })) w.storage.set(k, v);
  await w.app.logOut();
  assert.equal(w.app.screens.at(-1), "auth");
  assert.deepEqual(stored(w, ended), { "sleepTags:b3": null, "inviteCardDismissed:b3": null });
  assert.deepEqual(stored(w, others), others, "b2 isn't u1's baby: byte for byte");
});

test("Log out removes this tab's emailClashSeen (it holds the person's new email)", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  w.tabStorage.set("emailClashSeen", "synthetic.new@example.com");
  await w.app.logOut();
  assert.equal(w.app.screens.at(-1), "auth");
  assert.equal(w.tabStorage.has("emailClashSeen"), false);
});

test("a forced sign-out keeps the invite opened, the last baby and the babies' items", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  personalOnThePhone(w);
  w.deactivated = true;
  await assert.rejects(w.app.api("/api/babies/b1/sleep/status"), (e) => e.status === 401);
  assert.equal(w.app.screens.at(-1), "auth: auth.err.loginAgain");
  assert.deepEqual(stored(w, { ...PERSONAL, ...NOT_U1 }), { ...PERSONAL, ...NOT_U1 });
});

test("a forced sign-out (a 401 even for the new token) keeps the waiting taps and the not-saved list", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  tapsOnThePhone(w);
  const before = { q: w.storage.get("tapQueue"), d: w.storage.get("droppedTaps") };
  w.app.views["logout-dialog"].open = true; // the "Log out?" question was open meanwhile
  w.deactivated = true;
  await assert.rejects(w.app.api("/api/babies/b1/sleep/status"), (e) => e.status === 401);
  assert.equal(w.app.screens.at(-1), "auth: auth.err.loginAgain");
  assert.equal(w.app.views["logout-dialog"].open, false, "the question doesn't stay over the log-in screen (QA on #361)");
  assert.equal(w.storage.get("tapQueue"), before.q, "kept, to sync after signing in again");
  assert.equal(w.storage.get("droppedTaps"), before.d);
});

test("a forced sign-out (refresh token refused on the way back to the app) keeps the waiting taps", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  tapsOnThePhone(w);
  const before = { q: w.storage.get("tapQueue"), d: w.storage.get("droppedTaps") };
  w.clock.now += 9 * HOUR;
  w.refresh = "not_found";
  await w.app.onResume(); await w.idle();
  assert.ok(w.app.screens.includes("auth: auth.err.loginAgain"), w.app.screens.join(" | "));
  assert.equal(w.storage.get("tapQueue"), before.q);
  assert.equal(w.storage.get("droppedTaps"), before.d);
});

test("a refresh supabase-js threw away (session changed meanwhile) is temporary, never a sign-out", () => {
  const w = world({ session: "none" });
  const e = w.app.refreshFailure({ name: "AuthRefreshDiscardedError", status: 409 });
  assert.ok(w.app.isTemporary(e));
  assert.equal(w.app.refreshFailure({ name: "AuthApiError", status: 400 }), null);
});

test("back to the app after hours: the session is refreshed before the API is called", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  assert.equal(w.app.screens.at(-1), "main");
  w.clock.now += 9 * HOUR; // the phone slept; timers didn't run, access-0 expired long ago
  const before = w.requests.length;
  await w.app.onResume();
  await new Promise((r) => setTimeout(r, 0)); // refreshStatus() runs without being awaited
  await new Promise((r) => setTimeout(r, 0));
  assert.deepEqual(w.requests.slice(before), ["POST refresh", "GET /api/babies/b1/sleep/status access-1"],
    "refresh first, then the API with the new token (never a 401 round trip)");
  assert.equal(w.app.screens.at(-1), "status shown");
});

test("back to the app after hours while offline: still signed in, the usual error", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  w.clock.now += 9 * HOUR;
  w.refresh = "network";
  await w.app.onResume();
  await new Promise((r) => setTimeout(r, 0));
  await new Promise((r) => setTimeout(r, 0));
  assert.equal(w.app.screens.at(-1), "toast: common.err.network", w.app.screens.join(" | "));
  assert.equal(w.saved()?.refresh_token, "refresh-0", "the saved session is kept");
  assert.ok(!w.app.screens.some((s) => s.startsWith("auth")));
});

test("back to the app on the \"can't reach the server\" screen: tries again at once", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  w.app.views["view-offline"].hidden = false;
  w.app.offline.retry = async () => { w.app.screens.push("retry"); };
  await w.app.onResume();
  assert.equal(w.app.screens.at(-1), "retry");
});

test("back to the app on that screen before the sign-in settings loaded: tries again at once", async () => {
  const w = world({ session: "valid" });
  assert.equal(w.app.state.sb, null); // /api/config failed: no Supabase client yet
  w.app.views["view-offline"].hidden = false;
  w.app.offline.retry = async () => { w.app.screens.push("retry"); };
  await w.app.onResume();
  assert.equal(w.app.screens.at(-1), "retry");
});

// ---------------- #114: retrying within supabase-js's 60 s "failed refresh" cache ----------------

/** Opens the app while refreshing fails (`kind`), and waits until supabase-js has given up its
 * own retries: from then on it answers refreshes of this refresh token from its cached failure. */
async function offlineAfterFailedRefresh(kind) {
  const w = world({ refresh: kind, session: "expired" });
  await w.connect();
  assert.deepEqual([...w.app.screens], ["offline"]);
  await w.idle();
  w.lastFailure = w.clock.now;
  return w;
}

test("first open while refreshing fails: \"can't reach the server\" after 10 s, not ~25 s", async () => {
  const w = world({ refresh: "network", session: "expired" });
  const start = w.clock.now;
  await w.connect();
  assert.deepEqual([...w.app.screens], ["offline"]);
  assert.ok(w.clock.now - start <= 10 * 1000, `the offline screen came after ${(w.clock.now - start) / 1000} s`);
  assert.equal(w.saved()?.refresh_token, "refresh-0", "the saved session is kept");
});

test("Try again while supabase-js is still retrying: joins that refresh, opens once it works", async () => {
  const w = world({ refresh: "network", session: "expired" });
  await w.connect(); // the offline screen after 10 s; supabase-js keeps retrying until ~25 s
  w.refresh = "ok";
  const mark = w.requests.length;
  await w.app.retryOffline();
  await w.idle(); // anything still running has finished: a second refresh would show now
  assert.equal(w.app.screens.at(-1), "main", w.app.screens.join(" | "));
  assert.deepEqual(w.since(mark).filter((r) => r === "POST refresh"), ["POST refresh"], "one refresh, not a second one alongside");
  assert.deepEqual(w.refreshedOk, ["refresh-0"]);
  assert.equal(w.saved().refresh_token, "refresh-1");
});

test("Try again on the offline screen while supabase-js is still retrying: the refresh that works opens the app once", async () => {
  // As above, with the offline screen showing, so the TOKEN_REFRESHED retry (#143) runs too.
  // It goes through retryOffline(), which waits for the "Try again" already running: one
  // GET /api/me and one main screen, not two (review on #143).
  const w = world({ refresh: "network", session: "expired" });
  await w.connect();
  w.app.views["view-offline"].hidden = false;
  w.refresh = "ok";
  const mark = w.requests.length;
  await w.app.retryOffline();
  await w.idle();
  assert.equal(w.app.screens.filter((s) => s === "main").length, 1, w.app.screens.join(" | "));
  assert.equal(w.since(mark).filter((r) => r.startsWith("GET /api/me")).length, 1, w.since(mark).join(" | "));
  assert.deepEqual(w.refreshedOk, ["refresh-0"]);
});

test("a refresh that works after the offline screen showed opens the app at once, without a tap", async () => {
  const w = world({ refresh: "network", session: "expired" });
  await w.connect(); // the offline screen after 10 s; supabase-js keeps retrying until ~25 s
  w.app.views["view-offline"].hidden = false;
  w.refresh = "ok"; // supabase-js's next try (at ~12.6 s) works
  await w.idle();
  assert.equal(w.app.screens.at(-1), "main", w.app.screens.join(" | "));
  assert.ok(w.clock.now - w.lastConnect < 15 * 1000, `opened after ${(w.clock.now - w.lastConnect) / 1000} s`);
  assert.deepEqual(w.refreshedOk, ["refresh-0"]);
});

// Clearing supabase-js's cached failure must never start a second refresh while one is running:
// Supabase may treat a refresh token sent twice as reuse and end the session. After start-up,
// supabase-js lets every caller join the running refresh (its `refreshingDeferred`); this checks
// that forgetFailedRefresh() (on `online`, on resume, before a retry) keeps it that way.
test("a refresh running after start-up: `online` and a request join it, each refresh token is used once", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  w.clock.now += 9 * HOUR; // back to the app hours later, offline: supabase-js retries for ~25 s
  w.refresh = "network";
  const resumed = w.app.onResume(); // not awaited: its refresh is still running below
  while (!w.requests.includes("POST refresh")) await new Promise((r) => setImmediate(r));
  w.refresh = "ok"; // the network is back while that refresh is between two tries
  const online = w.app.onOnline();
  const body = await w.app.api("/api/babies/b1/sleep/status"); // e.g. the big button
  await Promise.all([resumed, online]);
  await w.idle();
  assert.deepEqual(body, { is_sleeping: false });
  assert.deepEqual(w.refreshedOk, ["refresh-0"], "refresh-0 was sent with success once, never twice");
  assert.equal(w.saved().refresh_token, "refresh-1");
});

for (const kind of ["network", "503"]) {
  test(`refresh failed (${kind}), network back: "Try again" within 60 s sends a refresh and opens the app`, async () => {
    const w = await offlineAfterFailedRefresh(kind);
    w.refresh = "ok";
    w.clock.now += 5 * 1000;
    const mark = w.requests.length;
    await w.app.retryOffline(); // the button (the automatic retries run the same function)
    assert.ok(w.clock.now - w.lastFailure < 60 * 1000, "still inside supabase-js's 60 s cache");
    assert.equal(w.since(mark)[0], "POST refresh", "a refresh is sent, not answered from the cache");
    assert.equal(w.app.screens.at(-1), "main", w.app.screens.join(" | "));
    assert.equal(w.saved().refresh_token, "refresh-1");
  });
}

test("refresh failed, network back: the `online` event within 60 s sends a refresh and opens the app", async () => {
  const w = await offlineAfterFailedRefresh("network");
  w.app.views["view-offline"].hidden = false;
  w.refresh = "ok";
  const mark = w.requests.length;
  await w.app.onOnline();
  assert.equal(w.since(mark)[0], "POST refresh");
  assert.equal(w.app.screens.at(-1), "main", w.app.screens.join(" | "));
});

test("refresh failed, network back: coming back to the app within 60 s sends a refresh and opens it", async () => {
  const w = await offlineAfterFailedRefresh("network");
  w.app.views["view-offline"].hidden = false;
  w.refresh = "ok";
  const mark = w.requests.length;
  await w.app.onResume();
  assert.equal(w.since(mark)[0], "POST refresh");
  assert.equal(w.app.screens.at(-1), "main", w.app.screens.join(" | "));
});

/** On the main screen: back to the app hours later while offline, so the refresh failed. */
async function mainAfterFailedResume() {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  w.clock.now += 9 * HOUR;
  w.refresh = "network";
  await w.app.onResume();
  await w.idle();
  assert.equal(w.app.screens.at(-1), "toast: common.err.network", w.app.screens.join(" | "));
  w.refresh = "ok";
  w.clock.now += 5 * 1000;
  return w;
}

test("main screen, refresh failed on the way back to the app: the next return within 60 s refreshes", async () => {
  const w = await mainAfterFailedResume();
  const mark = w.requests.length;
  await w.app.onResume();
  await w.idle();
  assert.deepEqual(w.since(mark), ["POST refresh", "GET /api/babies/b1/sleep/status access-1"]);
  assert.equal(w.app.screens.at(-1), "status shown");
});

test("main screen, refresh failed: after the `online` event the next request refreshes first", async () => {
  const w = await mainAfterFailedResume();
  const mark = w.requests.length;
  await w.app.onOnline(); // not on the offline screen: nothing is sent yet
  assert.deepEqual(w.since(mark), []);
  const body = await w.app.api("/api/babies/b1/sleep/status"); // e.g. the big button
  assert.deepEqual(body, { is_sleeping: false });
  assert.deepEqual(w.since(mark), ["POST refresh", "GET /api/babies/b1/sleep/status access-1"]);
});

for (const kind of ["not_found", "invalid_grant"]) {
  test(`refresh failed, then Supabase refuses the refresh token (${kind}): "Try again" leads to log-in`, async () => {
    const w = await offlineAfterFailedRefresh("network");
    w.refresh = kind; // e.g. the parent logged out everywhere from another phone meanwhile
    const mark = w.requests.length;
    await w.app.retryOffline();
    assert.equal(w.since(mark)[0], "POST refresh");
    assert.equal(w.saved(), null, "the session is removed");
    const after = w.app.screens.slice(w.app.screens.lastIndexOf("offline") + 1);
    assert.ok(after.includes("auth: auth.err.loginAgain"), w.app.screens.join(" | "));
    assert.ok(after.every((v) => v.startsWith("auth")), w.app.screens.join(" | "));
  });
}

test("refresh failed and still failing: \"Try again\" keeps the session and the offline screen", async () => {
  const w = await offlineAfterFailedRefresh("network");
  const mark = w.requests.length;
  await w.app.retryOffline();
  await w.idle();
  assert.equal(w.since(mark)[0], "POST refresh", "it really tried");
  assert.equal(w.app.screens.at(-1), "offline");
  assert.equal(w.saved()?.refresh_token, "refresh-0", "never signed out for a temporary failure");
  assert.ok(!w.requests.includes("POST logout"));
});

test("back to the app on the main screen: the unread-comments badge is refreshed too (#20)", async () => {
  const w = world({ refresh: "ok", session: "valid" });
  await w.connect();
  assert.equal(w.app.screens.at(-1), "main");
  const before = w.app.state.unreadRefreshes || 0;
  await w.app.onResume();
  assert.equal(w.app.state.unreadRefreshes, before + 1);
});
