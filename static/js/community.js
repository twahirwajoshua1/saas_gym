/*
  Community pages.
  - Pictures: the phone shrinks a chosen picture (longest side 1280 px, JPEG,
    quality 0.8) before it is sent, so uploads stay small. The server shrinks
    and cleans it again; this only saves the phone's data.
  - "Use my location": asked only when tapped. The point is put into the
    address of this one search and nowhere else; nothing is stored.
*/
(function () {
  function shrink(input) {
    var file = input.files && input.files[0];
    if (!file || !/^image\//.test(file.type) || !window.DataTransfer) return;
    var img = new Image();
    img.onload = function () {
      var longest = 1280, scale = Math.min(1, longest / Math.max(img.width, img.height));
      var canvas = document.createElement("canvas");
      canvas.width = Math.round(img.width * scale);
      canvas.height = Math.round(img.height * scale);
      canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
      canvas.toBlob(function (blob) {
        if (!blob) return;
        var small = new File([blob], "picture.jpg", { type: "image/jpeg" });
        var list = new DataTransfer();
        list.items.add(small);
        input.files = list.files;
      }, "image/jpeg", 0.8);
      URL.revokeObjectURL(img.src);
    };
    img.src = URL.createObjectURL(file);
  }
  document.querySelectorAll("input[type=file][data-shrink]").forEach(function (input) {
    input.addEventListener("change", function () { shrink(input); });
  });

  var locate = document.getElementById("locate");
  if (locate && navigator.geolocation) {
    locate.hidden = false;
    locate.addEventListener("click", function () {
      navigator.geolocation.getCurrentPosition(function (pos) {
        document.getElementById("lat").value = pos.coords.latitude.toFixed(5);
        document.getElementById("lon").value = pos.coords.longitude.toFixed(5);
        document.getElementById("find-form").submit();
      });
    });
  }

  // A player that never appears: say so, and leave the "Open in ..." button.
  // Platforms that draw their own player put an iframe inside the box; if none
  // is there after a few seconds, the post could not be shown.
  var boxes = document.querySelectorAll(".c-embed[data-embed]");
  if (boxes.length) {
    setTimeout(function () {
      boxes.forEach(function (box) {
        var kind = box.getAttribute("data-embed");
        if (kind === "youtube" || kind === "facebook") return; // the iframe is always there
        if (!box.querySelector("iframe")) {
          var note = box.querySelector(".c-embed-fallback");
          if (note) note.hidden = false;
        }
      });
    }, 8000);
  }

  // Counting views: a post is "opened" when its player is tapped and "finished"
  // when YouTube says it played to the end. Only the fact is sent, once per post.
  function cookie(name) {
    var m = document.cookie.match("(?:^|; )" + name + "=([^;]*)");
    return m ? decodeURIComponent(m[1]) : "";
  }
  function tell(card, event) {
    var url = card.getAttribute("data-seen-url");
    if (!url || card.dataset["sent" + event]) return;
    card.dataset["sent" + event] = "1";
    var body = new URLSearchParams({ event: event });
    fetch(url, {
      method: "POST", body: body, credentials: "same-origin",
      headers: { "X-CSRFToken": cookie("csrftoken") },
    }).catch(function () {});
  }
  document.querySelectorAll(".c-post[data-seen-url]").forEach(function (card) {
    card.querySelectorAll(".c-embed").forEach(function (box) {
      box.addEventListener("click", function () { tell(card, "opened"); });
    });
  });
  var players = document.querySelectorAll('.c-embed[data-embed="youtube"] iframe');
  if (players.length) {
    window.onYouTubeIframeAPIReady = function () {
      players.forEach(function (frame) {
        var card = frame.closest(".c-post");
        new YT.Player(frame, { events: {
          onStateChange: function (e) {
            if (e.data === 1) tell(card, "opened");
            if (e.data === 0) tell(card, "finished");
          },
          onError: function () {
            var note = frame.closest(".c-embed").querySelector(".c-embed-fallback");
            if (note) note.hidden = false;
          },
        } });
      });
    };
    var api = document.createElement("script");
    api.src = "https://www.youtube.com/iframe_api";
    document.head.appendChild(api);
  }
})();
