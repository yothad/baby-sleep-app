// Minimal service worker: caches the app shell so it opens instantly / offline.
// API calls always go to the network (sleep data must be live).
const CACHE = "sleep-log-v23";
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

self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.pathname.startsWith("/api/")) return;
  // Network first, fall back to cache — new versions show up as soon as you're online.
  e.respondWith(
    fetch(e.request)
      .then((res) => {
        const copy = res.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy));
        return res;
      })
      .catch(() => caches.match(e.request)),
  );
});
