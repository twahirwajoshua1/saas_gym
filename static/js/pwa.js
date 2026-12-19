// Installable web app: registers the service worker, sets the icon badge, and
// turns notifications on or off. Nothing here runs unless the phone supports it.
(function () {
  "use strict";
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(function () {});
  }
  var body = document.body;
  var count = parseInt(body.getAttribute("data-unread") || "", 10);
  if (!isNaN(count) && navigator.setAppBadge) {
    (count > 0 ? navigator.setAppBadge(count) : navigator.clearAppBadge()).catch(function () {});
  }

  var box = document.getElementById("push-box");
  if (!box || !("serviceWorker" in navigator) || !("PushManager" in window)) return;
  var key = box.getAttribute("data-key");
  if (!key) return; // push is not set up on this server: the button stays hidden
  var on = document.getElementById("push-on");
  var off = document.getElementById("push-off");
  var note = document.getElementById("push-note");
  box.hidden = false;

  function cookie(name) {
    var m = document.cookie.match("(?:^|; )" + name + "=([^;]*)");
    return m ? decodeURIComponent(m[1]) : "";
  }
  function bytes(text) {
    var pad = "=".repeat((4 - (text.length % 4)) % 4);
    var raw = atob((text + pad).replace(/-/g, "+").replace(/_/g, "/"));
    return Uint8Array.from(raw, function (c) { return c.charCodeAt(0); });
  }
  function post(url, data) {
    return fetch(url, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": cookie("csrftoken") },
      body: JSON.stringify(data),
    });
  }
  function show(subscribed) { on.hidden = subscribed; off.hidden = !subscribed; }

  navigator.serviceWorker.ready.then(function (reg) {
    reg.pushManager.getSubscription().then(function (sub) { show(!!sub); });
    on.addEventListener("click", function () {
      Notification.requestPermission().then(function (answer) {
        if (answer !== "granted") { note.textContent = box.getAttribute("data-denied"); return; }
        reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(key) })
          .then(function (sub) {
            var j = sub.toJSON();
            return post(box.getAttribute("data-subscribe"), { endpoint: j.endpoint, keys: j.keys });
          })
          .then(function (r) { if (r.ok) { show(true); note.textContent = ""; } else { note.textContent = box.getAttribute("data-failed"); } })
          .catch(function () { note.textContent = box.getAttribute("data-failed"); });
      });
    });
    off.addEventListener("click", function () {
      reg.pushManager.getSubscription().then(function (sub) {
        if (!sub) { show(false); return; }
        var endpoint = sub.endpoint;
        sub.unsubscribe().then(function () {
          return post(box.getAttribute("data-unsubscribe"), { endpoint: endpoint });
        }).then(function () { show(false); });
      });
    });
  });
})();
