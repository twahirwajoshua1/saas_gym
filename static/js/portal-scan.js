/* The member's own camera: reads the gym's check-in code and opens it. */
(function () {
  var start = document.getElementById("scan-start");
  var video = document.getElementById("scan-video");
  var msg = document.getElementById("scan-msg");
  if (!start || !video) return;
  var PATH = /\/in\/[0-9a-f-]{36}\/[0-9a-f]{20}\/?$/;
  var stream = null, reader = null;
  var canvas = document.createElement("canvas");
  var ctx = canvas.getContext("2d", { willReadFrequently: true });

  function viaJsQR() {
    var w = Math.min(video.videoWidth, 640), h = Math.round(video.videoHeight * w / video.videoWidth);
    if (!w || !h) return Promise.resolve("");
    canvas.width = w; canvas.height = h; ctx.drawImage(video, 0, 0, w, h);
    var code = window.jsQR(ctx.getImageData(0, 0, w, h).data, w, h, { inversionAttempts: "dontInvert" });
    return Promise.resolve(code ? code.data : "");
  }
  function loadJsQR() {
    if (window.jsQR) return Promise.resolve(viaJsQR);
    return new Promise(function (ok, bad) {
      var s = document.createElement("script"); s.src = start.getAttribute("data-jsqr");
      s.onload = function () { ok(viaJsQR); }; s.onerror = bad; document.head.appendChild(s);
    });
  }
  function chooseReader() {
    if ("BarcodeDetector" in window) {
      return BarcodeDetector.getSupportedFormats().then(function (f) {
        if (f.indexOf("qr_code") === -1) throw new Error("no QR");
        var d = new BarcodeDetector({ formats: ["qr_code"] });
        return function () { return d.detect(video).then(function (c) { return c.length ? c[0].rawValue : ""; }); };
      }).catch(loadJsQR);
    }
    return loadJsQR();
  }
  function stop() { if (stream) stream.getTracks().forEach(function (t) { t.stop(); }); stream = null; }
  function loop() {
    if (!stream) return;
    reader().then(function (text) {
      var m = text && text.match(PATH);
      if (m) { stop(); window.location.href = m[0]; return; }
      setTimeout(loop, 250);
    }).catch(function () { setTimeout(loop, 400); });
  }
  start.addEventListener("click", function () {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { msg.textContent = "Your browser cannot open the camera here. Use your phone's camera app."; return; }
    navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false }).then(function (s) {
      stream = s; video.srcObject = s; video.hidden = false; start.hidden = true; return video.play();
    }).then(chooseReader).then(function (r) { reader = r; loop(); })
      .catch(function () { msg.textContent = "The camera could not be opened. Allow camera access, or use your phone's camera app."; });
  });
})();
