// The desk without internet (decision 0072). Keeps the member list in this
// browser, lets reception let people in and note cash, and sends everything
// when the internet comes back. Nothing here is secret: names, the last four
// digits of phones and end dates.
(function () {
  var root = document.getElementById("offline");
  var W = window.OFFLINE_WORDS;
  var LIST = "gymos-offline-list", QUEUE = "gymos-offline-queue";
  var find = document.getElementById("find"), results = document.getElementById("results");
  var note = document.getElementById("note"), net = document.getElementById("net");
  var queueBox = document.getElementById("queue-box"), queueList = document.getElementById("queue");

  function load(key, fallback) { try { return JSON.parse(localStorage.getItem(key)) || fallback; } catch (e) { return fallback; } }
  function save(key, value) { try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) {} }
  function uuid() { return (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random()).toString(); }
  function today() { return new Date().toISOString().slice(0, 10); }
  function day(iso) { return new Date(iso + "T12:00:00").toLocaleDateString([], { day: "numeric", month: "short" }); }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register(root.dataset.worker, { scope: root.dataset.scope }).catch(function () {});
  }

  function showNet() {
    net.textContent = navigator.onLine ? W.online : W.offline;
    net.className = "badge " + (navigator.onLine ? "badge-on" : "badge-warn");
  }

  function refreshList() {
    fetch(root.dataset.list, { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : Promise.reject(); })
      .then(function (data) { save(LIST, data); showList(); })
      .catch(showList);
  }

  function showList() {
    var data = load(LIST, null);
    if (!data) { note.textContent = W.noList; return; }
    note.textContent = W.listAt + " " + new Date(data.made).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) + " · " + data.members.length + " " + W.members;
    search();
  }

  function search() {
    var data = load(LIST, { members: [] }), q = find.value.trim().toLowerCase();
    results.innerHTML = "";
    if (q.length < 2) return;
    data.members.filter(function (m) {
      return m.name.toLowerCase().indexOf(q) !== -1 || m.phone.indexOf(q) !== -1;
    }).slice(0, 20).forEach(function (m) {
      var row = document.getElementById("t-row").content.cloneNode(true);
      var valid = m.until >= today() && m.from <= today();
      row.querySelector(".n").textContent = m.name;
      row.querySelector(".d").textContent = "…" + m.phone + " · " + m.package + " · " + (valid ? W.valid + " " + day(m.until) : W.ended + " " + day(m.until));
      if (!valid) row.querySelector("li").classList.add("is-refused");
      row.querySelector(".in").addEventListener("click", function () { add({ kind: "in", member: m.id, name: m.name }); });
      row.querySelector(".cash").addEventListener("click", function () {
        var amount = parseInt(prompt(W.amount) || "", 10);
        if (!amount) return;
        add({ kind: "cash", member: m.id, name: m.name, amount: amount, note: prompt(W.what) || "" });
      });
      results.appendChild(row);
    });
  }

  function add(item) {
    item.at = new Date().toISOString();
    item.key = uuid();
    var queue = load(QUEUE, []);
    queue.push(item);
    save(QUEUE, queue);
    showQueue();
    find.value = "";
    results.innerHTML = "";
    find.focus();
    send();
  }

  function showQueue() {
    var queue = load(QUEUE, []);
    queueBox.hidden = queue.length === 0;
    queueList.innerHTML = "";
    queue.forEach(function (item) {
      var li = document.createElement("li");
      li.textContent = new Date(item.at).toLocaleTimeString().slice(0, 5) + " · " + item.name + " · " +
        (item.kind === "in" ? W.queuedIn : W.queuedCash + " " + item.amount + " RWF");
      queueList.appendChild(li);
    });
  }

  function send() {
    var queue = load(QUEUE, []);
    if (!queue.length || !navigator.onLine) return;
    fetch(root.dataset.sync, {
      method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": root.dataset.csrf },
      body: JSON.stringify({ items: queue })
    }).then(function (r) { return r.ok ? r.json() : Promise.reject(); })
      .then(function (result) {
        var left = load(QUEUE, []).filter(function (item) { return queue.indexOf(item) === -1 && !queue.some(function (s) { return s.key === item.key; }); });
        save(QUEUE, left);
        showQueue();
        note.textContent = W.sent + ": " + result.checked_in + " + " + result.cash +
          (result.refused.length ? " · " + W.refused + ": " + result.refused.join(", ") : "");
      }).catch(function () {});
  }

  find.addEventListener("input", search);
  document.getElementById("send").addEventListener("click", send);
  window.addEventListener("online", function () { showNet(); send(); refreshList(); });
  window.addEventListener("offline", showNet);
  showNet();
  showQueue();
  refreshList();
  send();
})();
