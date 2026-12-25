// On the desk page, while online: keep the offline desk and today's member
// list ready on this computer, in case the internet goes down (decision 0072).
(function () {
  var el = document.getElementById("offline-warm");
  if (!el || !navigator.onLine) return;
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register(el.dataset.worker, { scope: el.dataset.scope }).catch(function () {});
  }
  fetch(el.dataset.list, { credentials: "same-origin" })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (data) { if (data) localStorage.setItem("gymos-offline-list", JSON.stringify(data)); })
    .catch(function () {});
})();
