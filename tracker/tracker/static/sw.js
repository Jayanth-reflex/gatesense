// Keeps the page itself for weak signal. Train data is never kept, so an old forecast cannot look current.
const WAIT_MS = 5000; // then show the kept page
self.addEventListener("install", (e) => {
  e.waitUntil(caches.open("page-2").then((cache) => cache.addAll(["./", "style.css", "text.js", "app.js"]))
    .catch(() => {})); // full storage must not keep an older version of this file in charge
});
self.addEventListener("activate", (e) => e.waitUntil(caches.delete("page"))); // the name used before
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin || url.pathname.includes("/api/")) return;
  // Shared links add a query. They are all the same page.
  const key = url.pathname.endsWith("/") ? "./" : e.request;
  e.respondWith(caches.open("page-2").then(async (cache) => {
    let saving;
    const live = fetch(e.request).then((r) => {
      if (r.ok) saving = cache.put(key, r.clone()).catch(() => {}); // full storage must not lose the answer
      return r;
    });
    e.waitUntil(live.then(() => saving).catch(() => {}));
    const kept = await cache.match(key);
    if (!kept) return live;
    return Promise.race([live.catch(() => kept), new Promise((done) => setTimeout(done, WAIT_MS, kept))]);
  }));
});
self.addEventListener("push", (e) => {
  const { title, body } = e.data.json();
  e.waitUntil(self.registration.showNotification(title, { body, icon: "icon.svg", tag: "gate" }));
});
self.addEventListener("notificationclick", (e) => {
  e.notification.close();
  e.waitUntil(self.clients.openWindow("./"));
});
