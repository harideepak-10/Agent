/* Keeps the app usable with a weak or no connection.
 * - The app itself (page, scripts, styles, images) is cached, so it opens offline.
 * - Data from the API is fetched fresh when online and saved; offline, the last saved copy is shown.
 * - Only GET requests are cached. Saving, approving or submitting always needs a connection.
 * The page registers this file as /sw.js?api=<API address>.
 */
const VERSION = "v1";
const SHELL = `shell-${VERSION}`;
const DATA = `data-${VERSION}`;
const API = new URL(self.location.href).searchParams.get("api") || "";
const SHELL_FILES = ["/", "/index.html", "/manifest.webmanifest", "/favicon.svg", "/icon-192.png"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(SHELL_FILES)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys()
    .then((keys) => Promise.all(keys.filter((k) => k !== SHELL && k !== DATA).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});

// Signing out clears saved data, so the next person on this phone doesn't see it.
self.addEventListener("message", (e) => {
  if (e.data === "clear-data") e.waitUntil(caches.delete(DATA));
});

const networkFirst = async (req, cacheName, fallbackUrl) => {
  const cache = await caches.open(cacheName);
  try {
    const res = await fetch(req);
    if (res.ok) cache.put(req, res.clone());
    return res;
  } catch (err) {
    const hit = (await cache.match(req)) || (fallbackUrl && (await caches.match(fallbackUrl)));
    if (hit) return hit;
    throw err;
  }
};

const cacheFirst = async (req) => {
  const hit = await caches.match(req);
  if (hit) return hit;
  const res = await fetch(req);
  if (res.ok) (await caches.open(SHELL)).put(req, res.clone());
  return res;
};

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);

  if (req.mode === "navigate" && url.origin === self.location.origin) {
    e.respondWith(networkFirst(req, SHELL, "/index.html"));
  } else if (url.origin === self.location.origin) {
    e.respondWith(cacheFirst(req));                                    // built files have unique names
  } else if (API && url.href.startsWith(API) && !url.pathname.startsWith("/auth/")) {
    e.respondWith(networkFirst(req, DATA));
  } else if (url.hostname.endsWith("fonts.googleapis.com") || url.hostname.endsWith("fonts.gstatic.com")) {
    e.respondWith(cacheFirst(req));
  }
});
