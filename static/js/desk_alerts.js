// Desk pop-ups and sounds (decision 0053).
//
// The desk lists refresh every 4 seconds. After each refresh this compares the
// rows with the ones already seen and announces what is new at this branch:
//   green: someone checked themselves in (gone after 5 seconds; three or more at
//          once become one pop-up), with a short "yes" sound;
//   red:   someone was refused at the door (stays until closed, offers Renew),
//          with a short "no" sound.
// Nothing is stored: the rows are already on the page. There is no mute button;
// the device's own volume is the control. Browsers only allow sound after the
// first tap on the page, which happens with the first scan or search.
(function () {
  "use strict";
  var seen = null;
  var box = null;
  var audio = null;

  function unlock() {
    if (audio) return;
    var Ctx = window.AudioContext || window.webkitAudioContext;
    if (!Ctx) return;
    try { audio = new Ctx(); } catch (e) { audio = null; }
  }
  document.addEventListener("pointerdown", unlock, { once: true });
  document.addEventListener("keydown", unlock, { once: true });

  function tone(freq, start, length) {
    var osc = audio.createOscillator();
    var gain = audio.createGain();
    osc.type = "sine";
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, audio.currentTime + start);
    gain.gain.exponentialRampToValueAtTime(0.25, audio.currentTime + start + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, audio.currentTime + start + length);
    osc.connect(gain).connect(audio.destination);
    osc.start(audio.currentTime + start);
    osc.stop(audio.currentTime + start + length + 0.02);
  }

  function sound(kind) {
    if (!audio) return;
    if (audio.state === "suspended") audio.resume();
    if (kind === "yes") { tone(660, 0, 0.12); tone(880, 0.13, 0.16); }
    else { tone(330, 0, 0.18); tone(220, 0.2, 0.28); }
  }

  function container() {
    if (!box) {
      box = document.createElement("div");
      box.className = "desk-toasts";
      box.setAttribute("aria-live", "polite");
      document.body.appendChild(box);
    }
    return box;
  }

  function text(tag, cls, value) {
    var el = document.createElement(tag);
    if (cls) el.className = cls;
    el.textContent = value;
    return el;
  }

  function green(message) {
    var t = document.createElement("div");
    t.className = "toast toast-yes";
    t.appendChild(text("strong", "", message));
    container().appendChild(t);
    setTimeout(function () { t.remove(); }, 5000);
  }

  function red(row) {
    var t = document.createElement("div");
    t.className = "toast toast-no";
    t.setAttribute("role", "alert");
    t.appendChild(text("strong", "", row.dataset.name + " was refused"));
    t.appendChild(text("span", "", row.dataset.detail || ""));
    var actions = document.createElement("div");
    actions.className = "toast-actions";
    if (row.dataset.renew) {
      var renew = text("a", "btn btn-small btn-primary", "Renew now");
      renew.href = row.dataset.renew;
      actions.appendChild(renew);
    }
    var close = text("button", "btn btn-small", "Close");
    close.type = "button";
    close.addEventListener("click", function () { t.remove(); });
    actions.appendChild(close);
    t.appendChild(actions);
    container().appendChild(t);
  }

  function check() {
    var rows = Array.prototype.slice.call(document.querySelectorAll("#desk-lists [data-alert]"));
    if (seen === null) {
      // The first look only learns what is already there: no pop-ups for it.
      seen = new Set(rows.map(function (r) { return r.dataset.key; }));
      return;
    }
    var fresh = rows.filter(function (r) { return !seen.has(r.dataset.key); });
    fresh.forEach(function (r) { seen.add(r.dataset.key); });
    var arrived = fresh.filter(function (r) { return r.dataset.alert === "yes"; });
    var refused = fresh.filter(function (r) { return r.dataset.alert === "no"; });
    if (arrived.length >= 3) {
      green(arrived.length + " people checked themselves in");
    } else {
      arrived.forEach(function (r) { green(r.dataset.name + " checked in"); });
    }
    refused.forEach(red);
    if (refused.length) sound("no");
    else if (arrived.length) sound("yes");
  }

  document.addEventListener("DOMContentLoaded", check);
  document.addEventListener("htmx:afterSettle", check);
})();
