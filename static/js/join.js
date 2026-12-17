/*
  The joining page: why join and the prices first, then one short sign-up form.

  Tapping a price (or "Become a member") opens the form straight away: name and
  phone first. A tapped price is already chosen and shown at the top; with no
  price tapped, the form lists what the gym sells near the bottom. The form
  checks its own boxes before it is sent. Without this script everything is
  simply shown.
*/
(function () {
  var form = document.getElementById("join-form");
  if (!form) return;
  var offer = document.getElementById("offer");
  var dock = document.getElementById("j-dock");
  var cover = document.querySelector(".j-cover .j-cta");
  var note = document.getElementById("j-choice-note");
  var chooser = document.getElementById("j-chooser");
  document.body.classList.add("j-js");

  function radios(name) {
    return Array.prototype.slice.call(form.querySelectorAll('input[name="' + name + '"]'));
  }

  // A package, a day pass and "decide at reception" are one choice: ticking one unticks the others.
  var GROUPS = ["package", "service", "later"];
  GROUPS.forEach(function (name) {
    radios(name).forEach(function (r) {
      r.addEventListener("change", function () {
        GROUPS.filter(function (g) { return g !== name; }).forEach(function (g) {
          radios(g).forEach(function (o) { o.checked = false; });
        });
      });
    });
  });

  function checkedChoice() {
    return form.querySelector('input[name="package"]:checked, input[name="service"]:checked, input[name="later"]:checked');
  }

  function describeChoice() {
    var radio = checkedChoice();
    if (!radio) { note.hidden = true; if (chooser) chooser.hidden = false; return; }
    var label = radio.closest("label");
    var small = label.querySelector("small");
    note.querySelector("span").textContent = "\u2713 " + label.querySelector("strong").textContent +
      (small ? " \u00b7 " + small.textContent : "") + " \u00b7 " +
      (label.querySelector(".j-now") || label.querySelector("b")).textContent;
    note.hidden = false;
    if (chooser) chooser.hidden = true;
  }

  function open(kind, value) {
    if (value) {
      GROUPS.filter(function (g) { return g !== kind; }).forEach(function (g) {
        radios(g).forEach(function (r) { r.checked = false; });
      });
      radios(kind).forEach(function (r) { r.checked = r.value === value; });
    }
    form.classList.add("is-open");
    form.hidden = false;
    offer.hidden = true;
    dock.hidden = true;
    if (cover) cover.hidden = true;
    describeChoice();
    window.scrollTo({ top: form.offsetTop - 12, behavior: "smooth" });
  }

  function close() {
    // "Change": back to the prices, keeping what was typed.
    form.classList.remove("is-open");
    form.hidden = true;
    offer.hidden = false;
    dock.hidden = false;
    if (cover) cover.hidden = false;
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  form.addEventListener("submit", function (e) {
    var fine = true;
    form.querySelectorAll("input[required], select[required]").forEach(function (el) {
      if (fine && !el.checkValidity()) { el.reportValidity(); fine = false; }
    });
    if (fine && !checkedChoice()) {
      fine = false;
      var first = (chooser || form).querySelector(".j-radio");
      if (first) {
        first.scrollIntoView({ block: "center", behavior: "smooth" });
        first.classList.add("j-shake");
        setTimeout(function () { first.classList.remove("j-shake"); }, 500);
      }
    }
    if (fine && !form.querySelector('input[name="agrees"]').checked) {
      fine = false;
      form.querySelector(".j-agree").classList.add("j-shake");
    }
    if (!fine) e.preventDefault();
  });

  form.querySelectorAll("[data-back]").forEach(function (b) { b.addEventListener("click", close); });
  document.getElementById("j-open").addEventListener("click", function () { open("", ""); });
  if (cover) cover.addEventListener("click", function (e) { e.preventDefault(); open("", ""); });
  document.querySelectorAll("[data-pick]").forEach(function (b) {
    b.addEventListener("click", function () { open("package", b.getAttribute("data-pick")); });
  });
  document.querySelectorAll("[data-pick-service]").forEach(function (b) {
    b.addEventListener("click", function () { open("service", b.getAttribute("data-pick-service")); });
  });

  // The bottom button only shows once the cover's own button has scrolled away.
  if (cover && "IntersectionObserver" in window) {
    new IntersectionObserver(function (seen) {
      dock.classList.toggle("is-away", seen[0].isIntersecting);
    }).observe(cover);
  }

  ["id_full_name", "id_phone"].forEach(function (id) {
    var el = document.getElementById(id);
    if (el) el.required = true;
  });

  // Coming back with something wrong, or with a price in the address: open the form.
  var picked = form.getAttribute("data-picked");
  if (form.getAttribute("data-open")) {
    open("", "");
  } else if (picked) {
    open("package", picked);
  } else if (form.getAttribute("data-picked-service")) {
    open("service", form.getAttribute("data-picked-service"));
  } else {
    form.hidden = true;
  }
})();
