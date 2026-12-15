/* FD-Manager Video Capture — content script.
   Finds <video>/<audio> elements and adds a floating "İndir" button
   (top-right of the player) that sends the media URL to FD-Manager. */
(function () {
  "use strict";

  var BTN_CLASS = "fdm-capture-btn";
  var scanTimer = null;

  function pickUrl(media) {
    var src = media.currentSrc || media.getAttribute("src") || "";
    if (/^https?:\/\//i.test(src)) return src;
    var source = media.querySelector('source[src^="http"]');
    if (source) return source.src;
    // blob:/MSE streams cannot be downloaded directly — send the page URL,
    // FD-Manager extracts the real media from the page.
    return location.href;
  }

  function sendToApp(media, btn) {
    var payload = {
      type: "fdm-download",
      url: pickUrl(media),
      pageUrl: location.href,
      title: document.title,
      kind: media.tagName.toLowerCase(),
    };
    function handleReply(resp) {
      var label = "⬇ İndir";
      if (resp && resp.ok) {
        label = "✓ FD-Manager'a gönderildi";
      } else if (resp && resp.error) {
        label = "⚠ " + String(resp.error).slice(0, 60);
      }
      btn.textContent = label;
      btn.disabled = true;
      setTimeout(function () {
        btn.textContent = "⬇ İndir";
        btn.disabled = false;
      }, 2500);
    }
    var runtime = window.browser || window.chrome;
    var maybePromise = runtime.sendMessage(payload, handleReply);
    if (maybePromise && typeof maybePromise.then === "function") {
      maybePromise.then(handleReply, function () {});
    }
  }

  function attachButton(media) {
    if (media.dataset.fdmAttached === "1") return;
    var parent = media.parentElement;
    if (!parent) return;
    media.dataset.fdmAttached = "1";

    var btn = document.createElement("button");
    btn.className = BTN_CLASS;
    btn.type = "button";
    btn.textContent = "⬇ İndir";
    btn.title = "FD-Manager ile indir";
    btn.style.cssText = [
      "position:absolute",
      "top:10px",
      "right:10px",
      "z-index:2147483647",
      "background:#2ecc71",
      "color:#fff",
      "border:none",
      "border-radius:8px",
      "padding:8px 14px",
      "font:600 13px/1.2 'Segoe UI',Arial,sans-serif",
      "cursor:pointer",
      "box-shadow:0 2px 8px rgba(0,0,0,.45)",
      "opacity:0.92",
    ].join(";");
    btn.addEventListener("mouseenter", function () { btn.style.opacity = "1"; });
    btn.addEventListener("mouseleave", function () { btn.style.opacity = "0.92"; });
    btn.addEventListener("click", function (ev) {
      ev.preventDefault();
      ev.stopPropagation();
      sendToApp(media, btn);
    });

    if (window.getComputedStyle(parent).position === "static") {
      parent.style.position = "relative";
    }
    parent.appendChild(btn);
  }

  function scan() {
    document.querySelectorAll("video, audio").forEach(attachButton);
  }

  function scheduleScan() {
    if (scanTimer) return;
    scanTimer = setTimeout(function () {
      scanTimer = null;
      scan();
    }, 300);
  }

  scan();
  new MutationObserver(scheduleScan).observe(document.documentElement, {
    childList: true,
    subtree: true,
  });
})();
