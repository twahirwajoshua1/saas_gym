/* Gym Business OS service worker. Version: 1.
   - keeps the member card (and the files it needs) so the card opens without internet
   - shows notifications pushed by the server, and sets the icon badge */
const CARD = /^\/card\/[^/]+\/$/;
const PAGES = "gymos-card-v1";
const FILES = "gymos-files-v1";

self.addEventListener("install", (event) => { self.skipWaiting(); });
self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name !== PAGES && name !== FILES) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;

  // The member card: the network first, the last copy when there is no internet.
  if (request.mode === "navigate" && CARD.test(url.pathname)) {
    event.respondWith((async () => {
      try {
        const fresh = await fetch(request);
        if (fresh.ok) (await caches.open(PAGES)).put(request, fresh.clone());
        return fresh;
      } catch (e) {
        const kept = await caches.match(request, { cacheName: PAGES });
        if (kept) return kept;
        throw e;
      }
    })());
    return;
  }

  // Style sheets, scripts and pictures: the kept copy at once, refreshed in the background.
  if (url.pathname.startsWith("/static/")) {
    event.respondWith((async () => {
      const cache = await caches.open(FILES);
      const kept = await cache.match(request);
      const refresh = fetch(request).then((r) => { if (r.ok) cache.put(request, r.clone()); return r; });
      return kept || refresh;
    })());
  }
});

self.addEventListener("push", (event) => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = {}; }
  const title = data.title || "Community";
  const body = data.body || "New activity in Community";
  event.waitUntil((async () => {
    if (self.navigator && self.navigator.setAppBadge && typeof data.count === "number") {
      try { await self.navigator.setAppBadge(data.count); } catch (e) {}
    }
    await self.registration.showNotification(title, {
      body: body,
      icon: "/static/img/portal-icon-192.png",
      badge: "/static/img/portal-icon-192.png",
      data: { url: data.url || "/" },
    });
  })());
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = (event.notification.data && event.notification.data.url) || "/";
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of open) {
      if (client.url.endsWith(target) && "focus" in client) return client.focus();
    }
    return self.clients.openWindow(target);
  })());
});
