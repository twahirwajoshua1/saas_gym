/*
  The joining page: why join and the prices first, then two short steps.

  "Become a member" opens step 1 (what would you like). Tapping a price opens
  step 2 straight away, with that choice already ticked and shown at the top.
  One step shows at a time, with a bar that fills up. Each step checks its own
  boxes before moving on. Without this script every step is simply shown.
*/
(function () {
  var form = document.getElementById("join-form");
  if (!form) return;
  var steps = Array.prototype.slice.call(form.querySelectorAll(".j-step"));
  var offer = document.getElementById("offer");
  var dock = document.getElementById("j-dock");
  var cover = document.querySelector(".j-cover .j-cta");
  var bar = document.getElementById("j-bar");
  var nameEl = document.getElementById("j-step-name");
  var countEl = document.getElementById("j-step-count");
  var note = document.getElementById("j-choice-note");
  var current = 0;
  document.body.classList.add("j-js");

  function show(i) {
    current = i;
    steps.forEach(function (s, n) { s.hidden = n !== i; });
    bar.style.width = Math.round(((i + 1) / steps.length) * 100) + "%";
    nameEl.textContent = steps[i].getAttribute("data-name");
    countEl.textContent = countEl.textContent.replace(/\d+(\D+)\d+/, (i + 1) + "$1" + steps.length);
    if (i === 1) describeChoice();
    window.scrollTo({ top: form.offsetTop - 12, behavior: "smooth" });
  }

  function describeChoice() {
    var radio = form.querySelector('input[name="package"]:checked');
    if (!radio) { note.hidden = true; return; }
    var label = radio.closest("label");
    var small = label.querySelector("small");
    note.querySelector("span").textContent = "\u2713 " + label.querySelector("strong").textContent +
      (small ? " \u00b7 " + small.textContent : "") + " \u00b7 " + (label.querySelector(".j-now") || label.querySelector("b")).textContent;
    note.hidden = false;
  }

  function open(pick) {
    var picked = false;
    if (pick) {
      var radio = form.querySelector('input[name="package"][value="' + pick + '"]');
      if (radio) { radio.checked = true; picked = true; }
    }
    form.classList.add("is-open");
    offer.hidden = true;
    dock.hidden = true;
    if (cover) cover.hidden = true;
    show(picked ? 1 : 0);
  }

  function stepOk(step) {
    var fine = true;
    step.querySelectorAll("input[required], select[required]").forEach(function (el) {
      if (fine && !el.checkValidity()) { el.reportValidity(); fine = false; }
    });
    if (!fine) return false;
    var radios = step.querySelectorAll('input[name="package"]');
    if (radios.length && !step.querySelector('input[name="package"]:checked')) {
      var first = radios[0].closest("label");
      radios[0].focus();
      first.classList.add("j-shake");
      setTimeout(function () { first.classList.remove("j-shake"); }, 500);
      return false;
    }
    return true;
  }

  form.querySelectorAll("[data-next]").forEach(function (b) {
    b.addEventListener("click", function () { if (stepOk(steps[current])) show(current + 1); });
  });
  form.querySelectorAll("[data-back]").forEach(function (b) {
    b.addEventListener("click", function () { show(Math.max(0, current - 1)); });
  });
  form.addEventListener("submit", function (e) {
    if (!stepOk(steps[current])) e.preventDefault();
    else if (!form.querySelector('input[name="agrees"]').checked) {
      e.preventDefault();
      form.querySelector(".j-agree").classList.add("j-shake");
    }
  });
  document.getElementById("j-open").addEventListener("click", function () { open(""); });
  if (cover) cover.addEventListener("click", function (e) { e.preventDefault(); open(""); });
  document.querySelectorAll("[data-pick]").forEach(function (b) {
    b.addEventListener("click", function () { open(b.getAttribute("data-pick")); });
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

  // Coming back with something wrong: open at the first step with a mistake.
  if (form.getAttribute("data-open")) {
    open("");
    var wrong = steps.findIndex(function (s) { return s.querySelector(".j-error"); });
    show(wrong < 0 ? steps.length - 1 : wrong);
  } else if (form.getAttribute("data-picked")) {
    open(form.getAttribute("data-picked"));
  } else {
    steps.forEach(function (s) { s.hidden = true; });
  }
})();
