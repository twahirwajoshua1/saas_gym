/*
  Number boxes (data-number) take digits only: letters are dropped as they
  are typed or pasted, and Arabic-Indic digits become 0-9. Spaces and commas
  are kept so "30 000" and "30,000" still read well. The server checks again.
*/
(function () {
  var ARABIC = "٠١٢٣٤٥٦٧٨٩", PERSIAN = "۰۱۲۳۴۵۶۷۸۹";
  function clean(text) {
    return text.replace(/[٠-٩۰-۹]/g, function (d) {
      var i = ARABIC.indexOf(d); return String(i >= 0 ? i : PERSIAN.indexOf(d));
    }).replace(/[^0-9, ]/g, "");
  }
  document.addEventListener("input", function (event) {
    var box = event.target;
    if (!box.matches || !box.matches("input[data-number]")) return;
    var cleaned = clean(box.value);
    box.classList.toggle("is-wrong", cleaned !== box.value);
    if (cleaned !== box.value) {
      box.value = cleaned;
      setTimeout(function () { box.classList.remove("is-wrong"); }, 700);
    }
  });
})();
