// The shop at the desk (decision 0068): tap a product to add one, − and + to
// change, and the bar at the bottom shows the total. Without this script the
// number boxes still work on their own.
(function () {
  var form = document.getElementById("shop-form");
  document.querySelectorAll(".shop-autosend").forEach(function (input) {
    input.addEventListener("change", function () { input.form.submit(); });
  });
  if (!form) return;
  form.classList.add("is-live");
  var items = form.querySelector(".shop-items");
  var sum = form.querySelector(".shop-sum");
  var sell = form.querySelector(".shop-sell");
  var startText = items.textContent;
  var money = new Intl.NumberFormat("en-US");

  function qty(tile) { return parseInt(tile.querySelector(".shop-qty").value || "0", 10) || 0; }
  function set(tile, n) {
    n = Math.max(0, Math.min(999, n));
    tile.querySelector(".shop-qty").value = n ? n : "";
    tile.querySelector(".shop-count").textContent = n ? n : "";
    tile.classList.toggle("is-picked", n > 0);
    total();
  }
  function total() {
    var count = 0, francs = 0;
    form.querySelectorAll(".shop-tile").forEach(function (tile) {
      var n = qty(tile);
      count += n;
      francs += n * parseInt(tile.dataset.price, 10);
    });
    form.classList.toggle("has-items", count > 0);
    sell.disabled = count === 0;
    items.textContent = count ? count + (count === 1 ? " item" : " items") : startText;
    sum.textContent = count ? money.format(francs) + " RWF" : "";
  }
  form.querySelectorAll(".shop-tile").forEach(function (tile) {
    tile.querySelector(".shop-pick").addEventListener("click", function () { set(tile, qty(tile) + 1); });
    tile.querySelector(".shop-plus").addEventListener("click", function () { set(tile, qty(tile) + 1); });
    tile.querySelector(".shop-minus").addEventListener("click", function () { set(tile, qty(tile) - 1); });
    tile.querySelector(".shop-qty").addEventListener("input", function () { set(tile, qty(tile)); });
  });
  form.addEventListener("submit", function () { sell.disabled = true; });
  total();
})();
