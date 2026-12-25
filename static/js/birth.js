/*
  Shows the parent's tick only when the date of birth makes the person younger
  than 18. Works for the day / month / year boxes on the phone sign-ups
  (decision 0059) and for the date box at reception. Without this script the tick on the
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

  // The phone sign-ups: day and year typed, month picked (decision 0059).
  var block = document.querySelector("[data-birth-block]");
  if (block) {
    wire(block, function () {
      var d = block.querySelector('[name="dob_day"]').value;
      var m = block.querySelector('[name="dob_month"]').value;
      var y = block.querySelector('[name="dob_year"]').value;
      if (!d || !m || y.length !== 4) return null;
      return new Date(+y, +m - 1, +d);
    });
    block.addEventListener("input", function () { block.dispatchEvent(new Event("change")); });
  }

  var box = document.querySelector("[data-birth]");
  if (box) {
    var holder = box.closest("form");
    wire(holder, function () {
      return box.value ? new Date(box.value + "T00:00:00") : null;
    });
  }
})();
