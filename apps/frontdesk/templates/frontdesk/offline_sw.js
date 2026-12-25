{% load assets %}// Keeps the offline desk on the computer (decision 0072). Network first; when
// the internet is down, the copy saved last time is used.
const CACHE = "gymos-offline-v1";
const KEEP = ["{% url 'frontdesk:offline' %}", "{% asset 'css/app.css' %}", "{% asset 'js/offline-desk.js' %}"];
self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(KEEP)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (event) => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  event.respondWith(
    fetch(event.request)
      .then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(event.request, copy));
        }
        return response;
      })
      .catch(() => caches.match(event.request, { ignoreSearch: true }))
  );
});
