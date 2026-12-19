/*
  Shows the parent's tick only when the date of birth that was chosen makes the
  person younger than 18. Works for the three lists on the phone sign-ups and
  for the single date box at reception. Without this script the tick on the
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

  var lists = document.querySelector("[data-birth-block]");
  if (lists) {
    wire(lists, function () {
      var d = lists.querySelector('[name="dob_day"]').value;
      var m = lists.querySelector('[name="dob_month"]').value;
      var y = lists.querySelector('[name="dob_year"]').value;
      if (!d || !m || !y) return null;
      return new Date(+y, +m - 1, +d);
    });
  }

  var box = document.querySelector("[data-birth]");
  if (box) {
    var holder = box.closest("form");
    wire(holder, function () {
      return box.value ? new Date(box.value + "T00:00:00") : null;
    });
  }
})();
