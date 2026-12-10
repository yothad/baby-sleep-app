// The service worker while the server wakes up (#137), run in node with fakes.
//
// The app's own files used to be fetched "network first" with no time limit: with a sleeping
// free-plan server the phone showed nothing for up to a minute. Now the decision is made once
// per page load, on the page itself (the navigation request):
//   - the server answers within SHELL_WAIT_MS: the page and all its files come from the server,
//     as before (falling back to the saved copy only when there's no connection);
//   - the server is slower: the page comes from the saved copy, and so do all its files, at once
//     (no 3 s wait per file, and never old HTML with new JS). The server's late answers still
//     update the saved copy for next time.
// Only good answers (2xx, same origin) are saved. /api/ and non-GET requests are left alone.
// The trends screen's chart library (#33) has a cache of its own, kept across versions.
// Run by tests/test_loading_notice.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SW_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "sw.js"), "utf8");
const ORIGIN = "https://sleep.example";
/** A cache key: the URL's path and query, whether given a request or a string. */
const keyOf = (req) => { const u = new URL(typeof req === "string" ? req : req.url, ORIGIN); return u.pathname + u.search; };

/** A fake answer from the server; `ok`/`type` like a real Response. */
function answer(body, { status = 200, type = "basic" } = {}) {
  const res = { body, status, ok: status >= 200 && status < 300, type, clone() { return answer(body, { status, type }); } };
  return res;
}

/** sw.js in a sandbox: fake caches (per name), a fetch whose answers the test releases one URL
 *  at a time, fake timers, and a way to send fetch events to the worker's listener. */
function sandbox({ saved = {} } = {}) {
  const cacheStore = new Map(); // name -> Map(key -> answer)
  const cacheNamed = (name) => {
    if (!cacheStore.has(name)) cacheStore.set(name, new Map());
    const m = cacheStore.get(name);
    return {
      put: async (req, res) => { m.set(keyOf(req), res); },
      match: async (req, opts = {}) => {
        if (!opts.ignoreSearch) return m.get(keyOf(req));
        const want = keyOf(req).split("?")[0];
        for (const [k, v] of m) if (k.split("?")[0] === want) return v;
        return undefined;
      },
    };
  };
  const pending = new Map(); // key -> [{ resolve, reject }]
  const fetched = [];
  const timers = [];
  const listeners = {};
  const ctx = {
    URL, Symbol,
    self: { addEventListener: (type, fn) => { listeners[type] = fn; }, skipWaiting() {}, clients: { claim() {} } },
    caches: {
      open: async (name) => cacheNamed(name),
      match: async () => { throw new Error("read the current version's cache, not every cache"); },
      keys: async () => [...cacheStore.keys()],
      delete: async (name) => cacheStore.delete(name),
    },
    fetch: (req) => new Promise((resolve, reject) => {
      const k = keyOf(req);
      fetched.push(k);
      if (!pending.has(k)) pending.set(k, []);
      pending.get(k).push({ resolve, reject });
    }),
    setTimeout: (fn, ms) => { timers.push({ fn, ms, cleared: false }); return timers.length; },
    clearTimeout: (id) => { if (id && timers[id - 1]) timers[id - 1].cleared = true; },
    Response: { error: () => "network error" },
  };
  vm.createContext(ctx);
  vm.runInContext(SW_JS, ctx);
  const cacheName = vm.runInContext("CACHE", ctx);
  for (const [k, v] of Object.entries(saved)) cacheNamed(cacheName).put(k, v);

  /** Sends a fetch event; returns the promise given to respondWith, or null when not called. */
  const kept = []; // promises given to e.waitUntil (the worker is kept alive until they settle)
  const send = (url, { mode = "no-cors", method = "GET", clientId = "", resultingClientId = "" } = {}) => {
    let given = null;
    listeners.fetch({
      request: { url: ORIGIN + url, method, mode },
      clientId, resultingClientId,
      respondWith: (p) => { given = Promise.resolve(p); },
      waitUntil: (p) => { kept.push(p); },
    });
    return given;
  };
  /** The server answers the oldest open request for `url`. */
  const reply = (url, res) => { pending.get(keyOf(url)).shift().resolve(res); };
  const fail = (url) => { pending.get(keyOf(url)).shift().reject(new TypeError("Failed to fetch")); };
  /** The 3 s timers run out. */
  const timeOut = () => { for (const x of timers) if (!x.cleared) { x.cleared = true; x.fn(); } };
  const settle = async () => { for (let i = 0; i < 5; i++) await new Promise((r) => setImmediate(r)); };
  const savedNow = (url) => cacheStore.get(cacheName)?.get(keyOf(url));
  return { ctx, send, reply, fail, timeOut, settle, savedNow, fetched, timers, cacheStore, cacheName, kept, listeners };
}

const OLD = { "/": answer("old page"), "/app.js": answer("old app.js"), "/i18n.js": answer("old i18n.js") };
const PAGE = { mode: "navigate", resultingClientId: "page-1" };
const FROM_PAGE = { clientId: "page-1" };

test("the wait before the saved copy is a few seconds", () => {
  const ms = vm.runInContext("SHELL_WAIT_MS", sandbox().ctx);
  assert.ok(ms >= 2000 && ms <= 5000, `SHELL_WAIT_MS is ${ms}`);
});

test("/api/ requests and non-GET requests are left to the network", () => {
  const s = sandbox({ saved: OLD });
  assert.equal(s.send("/api/me", FROM_PAGE), null);
  assert.equal(s.send("/api/babies/x/sleeps", { method: "POST", ...FROM_PAGE }), null);
  assert.equal(s.send("/app.js", { method: "POST", ...FROM_PAGE }), null);
});

test("a quick server: its own answer is used (the very same object) and saved", async () => {
  const s = sandbox({ saved: OLD });
  const res = s.send("/", PAGE);
  const fresh = answer("new page");
  s.reply("/", fresh);
  assert.equal(await res, fresh);
  await s.settle();
  assert.equal(s.savedNow("/").body, "new page");
  assert.ok(s.timers.every((x) => x.cleared), "the 3 s timer is cleared once the server answered");
});

test("a page from the server: its files wait for the server too (no old file in a new page)", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  s.reply("/", answer("new page"));
  await page;
  const js = s.send("/app.js", FROM_PAGE);
  await s.settle();
  s.timeOut(); // no timer should decide anything for this file
  await s.settle();
  const fresh = answer("new app.js");
  s.reply("/app.js", fresh);
  assert.equal(await js, fresh);
});

test("a page from the server, then no connection for a file: the saved copy, as before", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  s.reply("/", answer("new page"));
  await page;
  const js = s.send("/app.js", FROM_PAGE);
  s.fail("/app.js");
  assert.equal((await js).body, "old app.js");
});

test("a slow server: the saved page, and all its files from the saved copy at once", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  await s.settle();
  s.timeOut();
  assert.equal((await page).body, "old page");
  // The files come one after another (app.js imports i18n.js): none of them waits.
  const timersBefore = s.timers.length;
  assert.equal((await s.send("/app.js", FROM_PAGE)).body, "old app.js");
  assert.equal((await s.send("/i18n.js", FROM_PAGE)).body, "old i18n.js");
  assert.equal(s.timers.length, timersBefore, "no 3 s wait for the page's files");
  // Even when the server is awake by now: never a new file in the old page.
  assert.ok(s.fetched.includes("/app.js"), "the file is still fetched, to update the saved copy");
  s.reply("/app.js", answer("new app.js"));
  s.reply("/", answer("new page"));
  await s.settle();
  assert.equal(s.savedNow("/app.js").body, "new app.js", "late answers are saved for next time");
  assert.equal(s.savedNow("/").body, "new page");
});

test("a slow server and nothing saved (first visit): wait for the server", async () => {
  const s = sandbox();
  const page = s.send("/", PAGE);
  await s.settle();
  s.timeOut();
  await s.settle();
  const fresh = answer("new page");
  s.reply("/", fresh);
  assert.equal(await page, fresh);
});

test("no connection: the saved copy, as before; nothing saved: a network error", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  s.fail("/");
  assert.equal((await page).body, "old page");
  const other = s.send("/icons/icon-512.png", FROM_PAGE);
  await s.settle(); // the saved copy is looked up first
  s.fail("/icons/icon-512.png");
  assert.equal(await other, "network error");
});

test("an error answer is passed on but never saved over a good copy", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  const bad = answer("502 Bad Gateway", { status: 502 });
  s.reply("/", bad);
  assert.equal(await page, bad);
  await s.settle();
  assert.equal(s.savedNow("/").body, "old page");
});

test("a late error answer (after the saved copy was used) doesn't replace it either", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  await s.settle();
  s.timeOut();
  await page;
  s.reply("/", answer("500", { status: 500 }));
  const js = s.send("/app.js", FROM_PAGE);
  await js;
  s.reply("/app.js", answer("opaque", { type: "opaque" }));
  await s.settle();
  assert.equal(s.savedNow("/").body, "old page");
  assert.equal(s.savedNow("/app.js").body, "old app.js");
});

test("an invite link opens the saved page, and adds no cache entry", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/?invite=abc123", PAGE);
  await s.settle();
  s.timeOut();
  assert.equal((await page).body, "old page");
  s.reply("/?invite=abc123", answer("new page"));
  await s.settle();
  assert.equal(s.savedNow("/").body, "new page");
  assert.equal(s.savedNow("/?invite=abc123"), undefined);
});

test("only the current version's cache is read", async () => {
  const s = sandbox({ saved: OLD });
  // caches.match() (every cache) throws in this sandbox; caches.open(CACHE).match() is used.
  const page = s.send("/", PAGE);
  s.fail("/");
  assert.equal((await page).body, "old page");
});

test("a page without an id (Safari before iOS 16): wait for the server, as before", async () => {
  // Its files can't be told to follow the saved page, so a saved page could get a new app.js.
  const s = sandbox({ saved: OLD });
  const page = s.send("/", { mode: "navigate", resultingClientId: "" });
  await s.settle();
  s.timeOut();
  await s.settle();
  const fresh = answer("new page");
  s.reply("/", fresh);
  assert.equal(await page, fresh);
});

test("a page without an id and no connection: the saved copy, as before", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", { mode: "navigate", resultingClientId: "" });
  s.fail("/");
  assert.equal((await page).body, "old page");
});

test("another tab's files don't follow a page that opened from the saved copy", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  await s.settle();
  s.timeOut();
  await page;
  const js = s.send("/app.js", { clientId: "page-2" });
  await s.settle();
  const fresh = answer("new app.js");
  s.reply("/app.js", fresh);
  assert.equal(await js, fresh);
});

test("the worker is kept alive until a late answer is saved", async () => {
  const s = sandbox({ saved: OLD });
  const page = s.send("/", PAGE);
  await s.settle();
  s.timeOut();
  await page;
  assert.equal(s.kept.length, 1, "the fetch event keeps the worker alive (e.waitUntil)");
  let done = false;
  s.kept[0].then(() => { done = true; });
  await s.settle();
  assert.equal(done, false, "not before the late answer has arrived");
  s.reply("/", answer("new page"));
  await s.settle();
  assert.equal(done, true);
  assert.equal(s.savedNow("/").body, "new page");
});

// ---- the trends screen's chart library (#33): its own cache, kept across app versions ----
const PLOTLY = "/vendor/plotly-basic-4.3.1.min.js";

test("the chart library is saved on first use and then read from its own cache", async () => {
  const s = sandbox({ saved: OLD });
  const vendorCache = vm.runInContext("VENDOR_CACHE", s.ctx);
  assert.notEqual(vendorCache, s.cacheName);
  const first = s.send(PLOTLY, FROM_PAGE);
  await s.settle();
  const lib = answer("plotly");
  s.reply(PLOTLY, lib);
  assert.equal(await first, lib);
  await Promise.all(s.kept);
  assert.equal(s.cacheStore.get(vendorCache).get(PLOTLY).body, "plotly");
  assert.equal(s.savedNow(PLOTLY), undefined, "not in the app version's cache");
  // Next time: the saved copy, without asking the server (offline works).
  const fetchedBefore = s.fetched.length;
  assert.equal((await s.send(PLOTLY, FROM_PAGE)).body, "plotly");
  assert.equal(s.fetched.length, fetchedBefore);
});

test("an error answer for the chart library is passed on but never saved", async () => {
  const s = sandbox();
  const res = s.send(PLOTLY, FROM_PAGE);
  await s.settle();
  s.reply(PLOTLY, answer("bad gateway", { status: 502 }));
  assert.equal((await res).status, 502);
  await Promise.all(s.kept);
  const vendorCache = vm.runInContext("VENDOR_CACHE", s.ctx);
  assert.equal(s.cacheStore.get(vendorCache)?.get(PLOTLY), undefined);
});

test("a new app version keeps the chart library's cache and drops old app caches", async () => {
  const s = sandbox({ saved: OLD });
  const vendorCache = vm.runInContext("VENDOR_CACHE", s.ctx);
  await s.ctx.caches.open("sleep-log-v1");
  await s.ctx.caches.open(vendorCache);
  await s.ctx.caches.open("sleep-log-vendor-plotly-0.0.1");
  const kept = [];
  s.listeners.activate({ waitUntil: (p) => kept.push(p) });
  await Promise.all(kept);
  const names = [...s.cacheStore.keys()].sort();
  assert.deepEqual(names, [s.cacheName, vendorCache].sort());
});
