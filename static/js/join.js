/*
  The sign-up page: what the gym offers first, then three short steps.

  Join (or tapping a price, ticket or package) opens the steps, with that
  choice already ticked. One step shows at a time, with a bar that fills up,
  so it feels short. Each step checks its own boxes before moving on. Without
  this script every step is simply shown, one under the other.
*/
(function () {
  var form = document.getElementById("join-form");
  if (!form) return;
  var steps = Array.prototype.slice.call(form.querySelectorAll(".j-step"));
  var offer = document.getElementById("offer");
  var dock = document.getElementById("j-dock");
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
    countEl.textContent = countEl.textContent.replace(/\d+ of \d+/, (i + 1) + " of " + steps.length);
    window.scrollTo({ top: form.offsetTop - 12, behavior: "smooth" });
  }

  function open(pick) {
    if (pick) {
      var radio = form.querySelector('input[name="package"][value="' + pick + '"]');
      if (radio) {
        radio.checked = true;
        var label = radio.closest("label");
        note.textContent = "\u2713 " + label.querySelector("strong").textContent + " \u00b7 " + label.querySelector("b").textContent;
        note.hidden = false;
      }
    }
    form.classList.add("is-open");
    offer.hidden = true;
    dock.hidden = true;
    show(0);
  }

  function stepOk(step) {
    var fine = true;
    step.querySelectorAll("input[required], select[required]").forEach(function (el) {
      if (fine && !el.checkValidity()) { el.reportValidity(); fine = false; }
    });
    if (!fine) return false;
    var radios = step.querySelectorAll('input[type="radio"]');
    if (radios.length && !step.querySelector('input[type="radio"]:checked')) {
      radios[0].focus();
      radios[0].closest("label").classList.add("j-shake");
      setTimeout(function () { radios[0].closest("label").classList.remove("j-shake"); }, 500);
      return false;
    }
    return true;
  }

  form.querySelectorAll("[data-next]").forEach(function (b) {
    b.addEventListener("click", function () {
      if (!stepOk(steps[current])) return;
      // Chosen on step 2 when it was already picked on the front page: skip ahead.
      var next = current + 1;
      if (next === 1 && form.querySelector('input[name="package"]:checked') && !note.hidden) next = 2;
      show(next);
    });
  });
  form.querySelectorAll("[data-back]").forEach(function (b) {
    b.addEventListener("click", function () { show(current - 1); });
  });
  form.addEventListener("submit", function (e) {
    if (!stepOk(steps[current])) e.preventDefault();
    else if (!form.querySelector('input[name="agrees"]').checked) {
      e.preventDefault();
      form.querySelector(".j-agree").classList.add("j-shake");
    }
  });
  document.getElementById("j-open").addEventListener("click", function () { open(""); });
  document.querySelectorAll("[data-pick]").forEach(function (b) {
    b.addEventListener("click", function () { open(b.getAttribute("data-pick")); });
  });

  // Required boxes on step 1 are marked for the browser's own check.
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
