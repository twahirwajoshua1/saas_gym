// While a mobile money prompt waits on the member's phone, ask every few seconds
// whether it was paid, for up to three minutes. Decision 0062.
(function () {
  var tries = 0;
  function look() {
    var box = document.getElementById("pay-status");
    if (!box || box.dataset.done || tries++ > 45) return;
    fetch(box.dataset.url, { credentials: "same-origin" })
      .then(function (r) { return r.text(); })
      .then(function (html) {
        var holder = document.createElement("div");
        holder.innerHTML = html.trim();
        var fresh = holder.firstElementChild;
        if (fresh) {
          box.replaceWith(fresh);
          if (fresh.dataset.done && fresh.querySelector("a")) setTimeout(function () { location.reload(); }, 1500);
        }
        setTimeout(look, 4000);
      })
      .catch(function () { setTimeout(look, 6000); });
  }
  setTimeout(look, 4000);
})();
