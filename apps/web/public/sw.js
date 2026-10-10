// GateSense service worker: offline caching + web push.
const CACHE = "gatesense-v2";
const STATIC_ASSETS = ["/", "/patterns", "/manifest.webmanifest", "/icons/icon.svg"];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((c) => c.addAll(STATIC_ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) => Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim()),
  );
});

// Network-first: fresh when online, last good copy when offline. Only successful
// responses are stored, so a 429/5xx can never replace good cached data.
async function networkFirst(request) {
  const cache = await caches.open(CACHE);
  try {
    const res = await fetch(request);
    if (res.ok) {
      cache.put(request, res.clone());
      return res;
    }
    return (res.status >= 500 && (await cache.match(request))) || res;
  } catch (err) {
    const cached = await cache.match(request);
    if (cached) return cached;
    throw err;
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request);
  if (cached) return cached;
  const res = await fetch(request);
  if (res.ok && res.type === "basic") cache.put(request, res.clone());
  return res;
}

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;
  const url = new URL(request.url);

  const isGateApi = /\/api\/v1\/gates\/[^/]+\/(status|closures|patterns)/.test(url.pathname);
  if (isGateApi) {
    event.respondWith(networkFirst(request));
    return;
  }
  if (url.origin !== self.location.origin) return;

  // Pages go network-first too: cache-first would pin returning users to the
  // app shell from their first visit.
  if (request.mode === "navigate") {
    event.respondWith(networkFirst(request));
    return;
  }

  // Cache-first only for files whose name carries a content hash (production
  // build output) and for icons. `next dev` serves chunks under stable names
  // like /_next/static/chunks/app/page.js; caching those would pin stale code.
  const hashed =
    url.pathname.startsWith("/_next/static/") &&
    /(^|[\/.-])[0-9a-f]{8,}\.[a-z0-9]+$/.test(url.pathname);
  if (hashed || url.pathname.startsWith("/icons/")) {
    event.respondWith(cacheFirst(request));
  }
});

self.addEventListener("push", (event) => {
  let payload = { title: "GateSense", body: "Gate status update", url: "/" };
  try {
    if (event.data) payload = { ...payload, ...event.data.json() };
  } catch {
    if (event.data) payload.body = event.data.text();
  }
  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      icon: "/icons/icon-192.png",
      badge: "/icons/icon-192.png",
      tag: "gatesense-gate",
      renotify: true,
      data: { url: payload.url || "/" },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = event.notification.data?.url || "/";
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if (client.url.includes(target) && "focus" in client) return client.focus();
      }
      return self.clients.openWindow(target);
    }),
  );
});
