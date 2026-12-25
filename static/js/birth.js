/*
  Shows the parent's tick only when the date of birth makes the person younger
  than 18. Works for the typed box on the phone sign-ups (decision 0058) and
  for the date box at reception. Without this script the tick on the
  phone pages stays hidden until the page is sent and shown again.
*/
(function () {
  function isUnder18(born) {
    var now = new Date();
    var age = now.getFullYear() - born.getFullYear();
    var m = now.getMonth() - born.getMonth();
    if (m < 0 || (m === 0 && now.getDate() < born.getDate())) age -= 1;
    return age < 18;
  }

  function wire(root, read) {
    var tick = root.querySelector("[data-parent-tick]");
    if (!tick) return;
    function update() {
      var born = read();
      tick.hidden = !(born && isUnder18(born));
    }
    root.addEventListener("change", update);
    update();
  }

  // The phone sign-ups: one box for eight numbers. Slashes appear as you type,
  // and the date is read back in words so 08/14 and 14/08 are easy to tell apart.
  var MONTHS = ["January", "February", "March", "April", "May", "June", "July",
    "August", "September", "October", "November", "December"];
  var block = document.querySelector("[data-birth-block]");
  var typed = block && block.querySelector('[name="dob"]');
  if (typed) {
    var said = block.querySelector(".j-dob-said");
    var read = function () {
      var digits = typed.value.replace(/\D/g, "");
      if (digits.length !== 8) return null;
      var d = +digits.slice(0, 2), m = +digits.slice(2, 4), y = +digits.slice(4);
      var born = new Date(y, m - 1, d);
      if (born.getDate() !== d || born.getMonth() !== m - 1 || born > new Date()) return false;
      return born;
    };
    var shape = function () {
      var digits = typed.value.replace(/\D/g, "").slice(0, 8);
      var parts = [digits.slice(0, 2), digits.slice(2, 4), digits.slice(4)].filter(Boolean);
      typed.value = parts.join(" / ");
      var born = read();
      said.classList.toggle("is-bad", born === false);
      said.textContent = born ? "✓ " + born.getDate() + " " + MONTHS[born.getMonth()] + " " + born.getFullYear()
        : born === false ? "That date does not exist." : "";
    };
    typed.addEventListener("input", shape);
    shape();
    wire(block, function () { return read() || null; });
    typed.addEventListener("input", function () { block.dispatchEvent(new Event("change")); });
  }

  var box = document.querySelector("[data-birth]");
  if (box) {
    var holder = box.closest("form");
    wire(holder, function () {
      return box.value ? new Date(box.value + "T00:00:00") : null;
    });
  }
})();
