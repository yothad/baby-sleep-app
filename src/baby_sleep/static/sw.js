// Minimal service worker: caches the app shell so it opens instantly / offline.
// API calls always go to the network (sleep data must be live).
const CACHE = "sleep-log-v45";
const SHELL = ["/", "/index.html", "/styles.css", "/app.js", "/i18n.js", "/locales/en.json", "/locales/he.json", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png", "/vendor/supabase-2.117.3.js"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

// How long a page waits for the server before the saved copy is used (#137). On the Render free
// plan an idle server sleeps and takes up to about a minute to answer; without this the phone
// showed nothing (not even the loading screen) for all that time. A server that is awake answers
// well within this, so new versions still show up at once.
const SHELL_WAIT_MS = 3000;
const TIMED_OUT = Symbol("timed out");

// Pages that opened from the saved copy (by client id). The choice is made once per page load,
// on the page itself, and its files follow it:
//   - the page came from the saved copy: so do its files, at once. No 3 s wait per file (they load
//     one after another: index.html, app.js, i18n.js, the translations), and never a new app.js
//     in an old page after a deploy (a missing element would stop the app on the logo);
//   - the page came from the server: its files wait for the server too, as before, falling back
//     to the saved copy only when there's no connection.
// Kept in memory only: if the browser stops this worker in between, a file that's still asked
// for waits for the server, as before. It's a few ids per opening, gone at the worker's restart.
const pagesFromCache = new Set();

/** The current version's saved copy of `request` (never an older version's cache). Pages are
 *  matched without their query, so an invite link (/?invite=…) finds the saved "/". */
async function savedCopy(request, isPage) {
  const cache = await caches.open(CACHE);
  return cache.match(request, isPage ? { ignoreSearch: true } : undefined);
}

/** Asks the server and saves a good answer (2xx, our own origin) for next time; an error page
 *  (a 502 while the server restarts) is passed on but never replaces a good copy. Pages are saved
 *  without their query, so invite links don't add cache entries. */
function fromServer(request, isPage) {
  return fetch(request).then((res) => {
    if (res.ok && res.type === "basic") {
      const copy = res.clone();
      const key = isPage ? new URL(request.url).pathname : request;
      caches.open(CACHE).then((c) => c.put(key, copy));
    }
    return res;
  });
}

/** A page (navigation): the server's answer if it comes within SHELL_WAIT_MS, else the saved copy
 *  (also when there's no connection). With nothing saved yet (first visit), wait for the server.
 *  The late answer is still saved. Returns the answer and whether it is the saved copy. */
async function openPage(request) {
  const network = fromServer(request, true);
  network.catch(() => {}); // a late failure, after the saved copy was used: nothing to do
  let timer;
  const timeout = new Promise((resolve) => { timer = setTimeout(() => resolve(TIMED_OUT), SHELL_WAIT_MS); });
  let first;
  try { first = await Promise.race([network, timeout]); }
  catch { return { res: (await savedCopy(request, true)) ?? Response.error(), saved: true }; }
  finally { clearTimeout(timer); }
  if (first !== TIMED_OUT) return { res: first, saved: false };
  const saved = await savedCopy(request, true);
  return saved ? { res: saved, saved: true } : { res: await network, saved: false };
}

/** One of a page's files: see pagesFromCache above. */
async function openFile(request, clientId) {
  if (pagesFromCache.has(clientId)) {
    const saved = await savedCopy(request, false);
    if (saved) {
      fromServer(request, false).catch(() => {}); // update the saved copy for next time
      return saved;
    }
  }
  try { return await fromServer(request, false); }
  catch { return (await savedCopy(request, false)) ?? Response.error(); }
}

async function respond(e) {
  if (e.request.mode !== "navigate") return openFile(e.request, e.clientId);
  const { res, saved } = await openPage(e.request);
  if (saved && e.resultingClientId) pagesFromCache.add(e.resultingClientId);
  return res;
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  e.respondWith(respond(e));
});
