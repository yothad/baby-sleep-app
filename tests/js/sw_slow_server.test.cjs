// The service worker while the server wakes up (#137), run in node with fakes.
//
// The app's own files (index.html, app.js, the translations...) were always fetched "network
// first": with a sleeping free-plan server that meant waiting up to a minute before even the
// loading screen could show. Now a file the phone has saved is used after SHELL_WAIT_MS, and the
// server's answer still updates the saved copy when it arrives. It checks:
//   - a quick answer from the server is used (and saved), as before;
//   - a slow answer: the saved copy is used, and the late answer is still saved for next time;
//   - a slow answer with nothing saved (first visit): wait for the server;
//   - no answer at all (offline): the saved copy, as before.
// Run by tests/test_loading_notice.py (skipped where node is missing): node --test <this file>

"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SW_JS = fs.readFileSync(path.join(__dirname, "..", "..", "src", "baby_sleep", "static", "sw.js"), "utf8");

/** sw.js in a sandbox: a fake cache, a fetch whose answer the test releases, fake timers. */
function sandbox({ saved = null } = {}) {
  const store = new Map(saved ? [["/app.js", saved]] : []);
  const timers = [];
  let answer;
  const ctx = {
    URL,
    self: { addEventListener() {}, skipWaiting() {}, clients: { claim() {} } },
    caches: {
      open: async () => ({ put: async (req, res) => { store.set(req, res); } }),
      match: async (req) => store.get(req),
    },
    fetch: () => new Promise((resolve, reject) => { answer = { resolve, reject }; }),
    setTimeout: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearTimeout: () => {},
    Response: { error: () => "network error" },
  };
  vm.createContext(ctx);
  vm.runInContext(SW_JS, ctx);
  const fire = () => { for (const x of timers.splice(0)) x.fn(); };
  const fakeResponse = (body) => ({ body, clone() { return fakeResponse(body); } });
  const settle = () => new Promise((r) => setImmediate(r));
  return { ctx, store, timers, fire, answer: () => answer, fakeResponse, settle };
}

test("the wait before the saved copy is a few seconds", () => {
  const s = sandbox();
  const ms = vm.runInContext("SHELL_WAIT_MS", s.ctx);
  assert.ok(ms >= 2000 && ms <= 5000, `SHELL_WAIT_MS is ${ms}`);
});

test("a quick answer from the server is used and saved", async () => {
  const s = sandbox({ saved: { body: "old" } });
  const res = s.ctx.networkFirst("/app.js");
  s.answer().resolve(s.fakeResponse("new"));
  assert.equal((await res).body, "new");
  await s.settle();
  assert.equal(s.store.get("/app.js").body, "new");
});

test("a slow server: the saved copy opens the app, the late answer is saved", async () => {
  const s = sandbox({ saved: { body: "old" } });
  const res = s.ctx.networkFirst("/app.js");
  await s.settle();
  s.fire();
  assert.equal((await res).body, "old");
  s.answer().resolve(s.fakeResponse("new"));
  await s.settle();
  assert.equal(s.store.get("/app.js").body, "new");
});

test("a slow server and nothing saved: wait for the server", async () => {
  const s = sandbox();
  const res = s.ctx.networkFirst("/app.js");
  await s.settle();
  s.fire();
  await s.settle();
  s.answer().resolve(s.fakeResponse("new"));
  assert.equal((await res).body, "new");
});

test("no connection: the saved copy, as before", async () => {
  const s = sandbox({ saved: { body: "old" } });
  const res = s.ctx.networkFirst("/app.js");
  s.answer().reject(new TypeError("Failed to fetch"));
  assert.equal((await res).body, "old");
});

test("no connection and nothing saved: a network error, as before", async () => {
  const s = sandbox();
  const res = s.ctx.networkFirst("/app.js");
  s.answer().reject(new TypeError("Failed to fetch"));
  assert.equal(await res, "network error");
});
