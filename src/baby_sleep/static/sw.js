// Minimal service worker: caches the app shell so it opens instantly / offline.
// API calls always go to the network (sleep data must be live).
// Bump on EVERY change to a file in SHELL (or anything else under static/): a page that opens
// from the saved copy takes all its files from it (#137), which is only safe because each version
// saves a full, matching set at install and the old set is deleted at activate.
const CACHE = "sleep-log-v107";
const SHELL = ["/", "/index.html", "/styles.css", "/app.js", "/i18n.js", "/trends.js", "/nightmode.js", "/summary.js", "/tapqueue.js", "/todaybars.js", "/shared.js", "/tuning.js", "/locales/en.json", "/locales/he.json", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png", "/vendor/supabase-2.117.3.js"];
// The trends screen's chart library (#33, about 1 MB) is not in SHELL: most visits never open
// that screen, and SHELL is downloaded again on every version. It is saved the first time the
// screen opens, in a cache of its own that a new version keeps, so it works offline from then
// on and is downloaded once per library version, not once per app version. The file name
// carries the version, so a saved copy never goes stale: a new library gets a new name (and
// a new VENDOR_CACHE name, which drops the old copy at activate).
const VENDOR_FILE = "/vendor/plotly-basic-4.3.1.min.js";
const VENDOR_CACHE = "sleep-log-vendor-plotly-4.3.1";

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE && k !== VENDOR_CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

// How long a page waits for the server before the saved copy is used (#137). On the Render free
// plan an idle server sleeps and takes up to about a minute to answer; without this the phone
// showed nothing (not even the loading screen) for all that time. A server that is awake answers
// well within this, so new versions still show up at once.
// Tunable, but kept here rather than in tuning.js: this worker is one plain script (#152).
const SHELL_WAIT_MS = 3000;
const TIMED_OUT = Symbol("timed out");

// Pages that opened from the saved copy (by client id). The choice is made once per page load,
// on the page itself, and its files follow it:
//   - the page came from the saved copy: so do its files, at once. No 3 s wait per file (they load
//     one after another: index.html, app.js, i18n.js, the translations), and never a new app.js
//     in an old page after a deploy (a missing element would stop the app on the logo);
//   - the page came from the server: its files wait for the server too, as before, falling back
//     to the saved copy only when there's no connection.
// The saved page is used for a slow server only when the browser gives the new page an id
// (resultingClientId; Safari has it from iOS 16): without one its files couldn't follow it, so
// such a page waits for the server, as before the change.
// Kept in memory only. If the browser stopped this worker between the page and its files, or a
// new worker took over in that moment, the remaining files would go to the server, and after a
// deploy that could put a new file in an old page. The window is milliseconds: fetch events keep
// the worker alive, and the app asks for no files later (the translations load at start, a
// language change reloads the page). Ids are added only on a saved-copy opening, and the set is
// gone whenever the browser restarts the worker, so it stays tiny.
const pagesFromCache = new Set();

/** The current version's saved copy of `request` (never an older version's cache). Pages are
 *  matched without their query, so an invite link (/?invite=…) finds the saved "/". */
async function savedCopy(request, isPage) {
  const cache = await caches.open(CACHE);
  return cache.match(request, isPage ? { ignoreSearch: true } : undefined);
}

/** Asks the server and saves a good answer (2xx, our own origin) for next time; an error page
 *  (a 502 while the server restarts) is passed on but never replaces a good copy. Pages are saved
 *  without their query, so invite links don't add cache entries. The saving is added to
 *  `background`, which the fetch event waits for (e.waitUntil), so a late answer is really saved
 *  even after the page was answered from the saved copy. */
function fromServer(request, isPage, background) {
  const answer = fetch(request);
  background.push(answer.then(async (res) => {
    if (!res.ok || res.type !== "basic") return;
    const copy = res.clone(); // at once, before the page starts reading the answer
    const key = isPage ? new URL(request.url).pathname : request;
    await (await caches.open(CACHE)).put(key, copy);
  }).catch(() => {})); // no answer, or saving failed: keep the saved copy
  return answer;
}

/** A page (navigation). With `savedWhenSlow`, the server's answer if it comes within
 *  SHELL_WAIT_MS, else the saved copy (with nothing saved yet, first visit: wait for the server).
 *  Without it, wait for the server, as before. Either way the saved copy when there's no
 *  connection, and the server's answer is saved, also a late one. Returns the answer and whether
 *  it is the saved copy. */
async function openPage(request, savedWhenSlow, background) {
  const network = fromServer(request, true, background);
  if (savedWhenSlow) {
    let timer;
    const timeout = new Promise((resolve) => { timer = setTimeout(() => resolve(TIMED_OUT), SHELL_WAIT_MS); });
    let first;
    try { first = await Promise.race([network, timeout]); }
    catch { return { res: (await savedCopy(request, true)) ?? Response.error(), saved: true }; }
    finally { clearTimeout(timer); }
    if (first !== TIMED_OUT) return { res: first, saved: false };
    const saved = await savedCopy(request, true);
    if (saved) return { res: saved, saved: true };
  }
  try { return { res: await network, saved: false }; }
  catch { return { res: (await savedCopy(request, true)) ?? Response.error(), saved: true }; }
}

/** One of a page's files: see pagesFromCache above. */
async function openFile(request, clientId, background) {
  if (pagesFromCache.has(clientId)) {
    const saved = await savedCopy(request, false);
    if (saved) {
      fromServer(request, false, background).catch(() => {}); // update the saved copy for next time
      return saved;
    }
  }
  try { return await fromServer(request, false, background); }
  catch { return (await savedCopy(request, false)) ?? Response.error(); }
}

/** The chart library: the saved copy if there is one (it never changes, see VENDOR_FILE),
 *  else the server's answer, saved for next time (in `background`, like fromServer). */
async function openVendor(request, background) {
  const cache = await caches.open(VENDOR_CACHE);
  const saved = await cache.match(request);
  if (saved) return saved;
  const res = await fetch(request);
  if (res.ok && res.type === "basic") background.push(cache.put(request, res.clone()).catch(() => {}));
  return res;
}

async function respond(e, background) {
  if (new URL(e.request.url).pathname === VENDOR_FILE) return openVendor(e.request, background);
  if (e.request.mode !== "navigate") return openFile(e.request, e.clientId, background);
  const { res, saved } = await openPage(e.request, Boolean(e.resultingClientId), background);
  if (saved && e.resultingClientId) pagesFromCache.add(e.resultingClientId);
  return res;
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  const background = []; // saves of the server's answers, see fromServer
  const answer = respond(e, background);
  e.respondWith(answer);
  // Keep the worker alive until they're done; every request to the server is started (and in
  // `background`) by the time `answer` settles.
  e.waitUntil(answer.then(() => Promise.all(background), () => {}));
});
