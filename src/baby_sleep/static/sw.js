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

// How long one of the app's own files waits for the server before the saved copy is used
// (#137). On the Render free plan an idle server sleeps and takes up to about a minute to answer;
// without this the phone showed nothing (not even the loading screen) for all that time. A
// server that is awake answers well within this, so new versions still show up at once.
const SHELL_WAIT_MS = 3000;
const TIMED_OUT = Symbol("timed out");

/** Network first, falling back to the saved copy: when there's no connection (as before), and
 *  when the server takes longer than SHELL_WAIT_MS. Every answer that arrives, also a late one,
 *  is saved for next time. With nothing saved yet (first visit), wait for the server. */
async function networkFirst(request) {
  const network = fetch(request).then((res) => {
    const copy = res.clone();
    caches.open(CACHE).then((c) => c.put(request, copy));
    return res;
  });
  network.catch(() => {}); // a late failure, after the saved copy was used: nothing to do
  const timeout = new Promise((resolve) => setTimeout(() => resolve(TIMED_OUT), SHELL_WAIT_MS));
  let first;
  try { first = await Promise.race([network, timeout]); }
  catch { return (await caches.match(request)) ?? Response.error(); }
  if (first !== TIMED_OUT) return first;
  return (await caches.match(request)) ?? network;
}

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  e.respondWith(networkFirst(e.request));
});
