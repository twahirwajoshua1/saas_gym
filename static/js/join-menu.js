/*
 * The joining page's price menu (decision 0057): tabs by length, and a search
 * that looks through every tab. Without this script every tab is shown, one
 * under the other, and each price still opens the form (join.js).
 *
 * Search runs on every key press and shows only what starts with the letters
 * typed: "s" shows everything starting with s, "sw" narrows to swimming. It
 * ignores case and accents and knows other words for the same thing (pool,
 * piscine, koga -> swimming; the server writes them into each row). Only when
 * nothing starts with what was typed does it forgive one wrong letter, so
 * "masage" still finds the massages.
 */
(function () {
  "use strict";
  var menu = document.querySelector(".jm");
  if (!menu) return;
  var tabs = Array.prototype.slice.call(menu.querySelectorAll(".jm-tab"));
  var panels = Array.prototype.slice.call(menu.querySelectorAll(".jm-panel"));
  var rows = Array.prototype.slice.call(menu.querySelectorAll(".jm-row"));
  var box = menu.querySelector(".jm-search");
  var input = menu.querySelector(".jm-q");
  var none = menu.querySelector(".jm-none");
  var findButton = menu.querySelector("[data-find]");
  menu.classList.add("is-tabbed");
  findButton.hidden = false;

  function show(key, focus) {
    tabs.forEach(function (tab) {
      var on = tab.getAttribute("data-tab") === key;
      tab.setAttribute("aria-selected", on ? "true" : "false");
      tab.tabIndex = on ? 0 : -1;
      if (on && focus) tab.focus();
      if (on) tab.scrollIntoView({ block: "nearest", inline: "nearest" });
    });
    panels.forEach(function (panel) { panel.hidden = panel.getAttribute("data-panel") !== key; });
  }
  tabs.forEach(function (tab, i) {
    tab.addEventListener("click", function () { show(tab.getAttribute("data-tab")); });
    tab.addEventListener("keydown", function (e) {
      var step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      if (!step) return;
      var next = tabs[(i + step + tabs.length) % tabs.length];
      show(next.getAttribute("data-tab"), true);
    });
  });
  // One line of tabs that scrolls sideways. The arrows show only when there is
  // more on that side; on opening, the row slides a little and back, once a
  // visit, so people see that it moves.
  var strip = menu.querySelector(".jm-tabs");
  var left = menu.querySelector(".jm-arrow-l");
  var right = menu.querySelector(".jm-arrow-r");
  function arrows() {
    var more = strip.scrollWidth - strip.clientWidth;
    left.hidden = strip.scrollLeft <= 4;
    right.hidden = strip.scrollLeft >= more - 4;
  }
  [left, right].forEach(function (arrow) {
    arrow.addEventListener("click", function () {
      strip.scrollBy({ left: Number(arrow.getAttribute("data-scroll")) * strip.clientWidth * 0.6, behavior: "smooth" });
    });
  });
  strip.addEventListener("scroll", arrows, { passive: true });
  window.addEventListener("resize", arrows);
  function nudge() {
    if (strip.scrollWidth - strip.clientWidth < 8 || strip.scrollLeft > 4) return;
    try { if (sessionStorage.getItem("jm-nudged")) return; sessionStorage.setItem("jm-nudged", "1"); } catch (e) { /* private mode */ }
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    setTimeout(function () {
      strip.scrollTo({ left: 72, behavior: "smooth" });
      setTimeout(function () { strip.scrollTo({ left: 0, behavior: "smooth" }); }, 650);
    }, 700);
  }

  var start = menu.getAttribute("data-start") || (tabs[0] && tabs[0].getAttribute("data-tab"));
  if (start) show(start);
  strip.scrollLeft = 0;
  arrows();
  nudge();

  function plain(text) {
    return (text || "").toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "");
  }
  function nearly(a, b) { // true when a and b differ by at most one letter
    if (Math.abs(a.length - b.length) > 1) return false;
    var i = 0, j = 0, edits = 0;
    while (i < a.length && j < b.length) {
      if (a[i] === b[j]) { i++; j++; continue; }
      if (++edits > 1) return false;
      if (a.length > b.length) i++; else if (b.length > a.length) j++; else { i++; j++; }
    }
    return edits + (a.length - i) + (b.length - j) <= 1;
  }
  // A row matches when every word typed is the start of one of its words
  // ("sw" -> swimming, "ma" -> massage), checked on every key press.
  // Names count from the first letter; other words for them (pool, spa) from
  // the third, so "s" does not bring up the gym because of "strength".
  function wordsOf(row, query) {
    var text = row.getAttribute("data-name") || "";
    if (plain(query).replace(/\s/g, "").length >= 3) text += " " + (row.getAttribute("data-words") || "");
    return text;
  }
  function startsWith(words, query) {
    var have = plain(words).split(/[^a-z0-9]+/);
    return plain(query).split(/\s+/).filter(Boolean).every(function (q) {
      return have.some(function (w) { return w.indexOf(q) === 0; });
    });
  }
  // Only when nothing starts with what was typed: forgive one wrong letter
  // in a word of four letters or more ("masage", "swiming").
  function nearlyStartsWith(words, query) {
    var have = plain(words).split(/[^a-z0-9]+/);
    return plain(query).split(/\s+/).filter(Boolean).every(function (q) {
      return q.length >= 4 && have.some(function (w) {
        return nearly(w.slice(0, q.length), q) || nearly(w.slice(0, q.length + 1), q) || nearly(w.slice(0, q.length - 1), q);
      });
    });
  }
  function search() {
    var q = input.value.trim();
    menu.classList.toggle("is-searching", q.length > 0);
    if (!q) {
      rows.forEach(function (row) { row.hidden = false; });
      Array.prototype.forEach.call(menu.querySelectorAll(".jm-section"), function (section) { section.hidden = false; });
      none.hidden = true;
      var current = menu.querySelector('.jm-tab[aria-selected="true"]');
      show(current ? current.getAttribute("data-tab") : start);
      return;
    }
    var test = rows.some(function (row) { return startsWith(wordsOf(row, q), q); }) ? startsWith : nearlyStartsWith;
    var found = 0;
    rows.forEach(function (row) {
      var hit = test(wordsOf(row, q), q);
      row.hidden = !hit;
      if (hit) found++;
    });
    panels.forEach(function (panel) {
      panel.hidden = !panel.querySelector(".jm-row:not([hidden])");
      Array.prototype.forEach.call(panel.querySelectorAll(".jm-section"), function (section) {
        section.hidden = !section.querySelector(".jm-row:not([hidden])");
      });
    });
    none.hidden = found > 0;
  }
  findButton.addEventListener("click", function () {
    box.hidden = false;
    findButton.hidden = true;
    input.focus();
  });
  menu.querySelector("[data-clear]").addEventListener("click", function () {
    input.value = "";
    search();
    box.hidden = true;
    findButton.hidden = false;
  });
  input.addEventListener("input", search);
})();
