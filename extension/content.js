/* FD-Manager Video Capture — content script.
   Finds <video>/<audio> elements and adds a floating "İndir" button
   (top-right of the player) that sends the media URL to FD-Manager. */
(function () {
  "use strict";

  var BTN_CLASS = "fdm-capture-btn";
  var runtimeApi = window.browser || window.chrome;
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

  function sendPayload(payload, btn) {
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
    var maybePromise = runtimeApi.sendMessage(payload, handleReply);
    if (maybePromise && typeof maybePromise.then === "function") {
      maybePromise.then(handleReply, function () {});
    }
  }

  function sendToApp(media, btn) {
    sendPayload(
      {
        type: "fdm-download",
        url: pickUrl(media),
        pageUrl: location.href,
        title: document.title,
        kind: media.tagName.toLowerCase(),
      },
      btn
    );
  }

  /* Only show UI while FD-Manager is running: ask the background script
     (cached ping) before attaching buttons. Negative answers are cached
     briefly so the button appears soon after the app is opened. */
  var appRunningCache = null;
  function checkAppRunning(cb) {
    var now = Date.now();
    if (appRunningCache) {
      var ttl = appRunningCache.ok ? 10000 : 3000;
      if (now - appRunningCache.at < ttl) {
        cb(appRunningCache.ok);
        return;
      }
    }
    var replied = false;
    function done(ok) {
      if (replied) return;
      replied = true;
      appRunningCache = { ok: ok, at: Date.now() };
      cb(ok);
    }
    try {
      var maybePromise = runtimeApi.sendMessage(
        { type: "fdm-app-status" },
        function (resp) { done(!!(resp && resp.ok)); }
      );
      if (maybePromise && typeof maybePromise.then === "function") {
        maybePromise.then(
          function (resp) { done(!!(resp && resp.ok)); },
          function () { done(false); }
        );
      }
    } catch (e) {
      done(false);
      return;
    }
    setTimeout(function () { done(false); }, 1200);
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

  var streamBanner = null;
  var seenStreamUrls = {};

  function showStreamBanner(msg) {
    if (!msg || !msg.url || seenStreamUrls[msg.url]) return;
    seenStreamUrls[msg.url] = true;
    if (streamBanner) streamBanner.remove();

    var bar = document.createElement("div");
    bar.id = "fdm-stream-banner";
    bar.style.cssText = [
      "position:fixed",
      "bottom:16px",
      "right:16px",
      "z-index:2147483647",
      "display:flex",
      "align-items:center",
      "gap:8px",
      "background:#1f2937",
      "color:#fff",
      "border-radius:10px",
      "padding:10px 12px",
      "font:600 13px/1.2 'Segoe UI',Arial,sans-serif",
      "box-shadow:0 4px 16px rgba(0,0,0,.5)",
    ].join(";");

    var label = document.createElement("span");
    label.textContent =
      "🎬 " + (msg.kind === "dash" ? "DASH (.mpd)" : "HLS (.m3u8)") + " akışı yakalandı";

    var btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = "⬇ İndir";
    btn.style.cssText = [
      "background:#2ecc71",
      "color:#fff",
      "border:none",
      "border-radius:8px",
      "padding:7px 12px",
      "font:600 13px/1.2 'Segoe UI',Arial,sans-serif",
      "cursor:pointer",
    ].join(";");
    btn.addEventListener("click", function () {
      sendPayload(
        {
          type: "fdm-download",
          url: msg.url,
          pageUrl: location.href,
          title: document.title,
          kind: msg.kind,
        },
        btn
      );
    });

    var closeBtn = document.createElement("button");
    closeBtn.type = "button";
    closeBtn.textContent = "✕";
    closeBtn.style.cssText = [
      "background:transparent",
      "color:#fff",
      "border:none",
      "font:600 13px/1.2 'Segoe UI',Arial,sans-serif",
      "cursor:pointer",
      "padding:4px",
    ].join(";");
    closeBtn.addEventListener("click", function () { bar.remove(); });

    bar.appendChild(label);
    bar.appendChild(btn);
    bar.appendChild(closeBtn);
    document.documentElement.appendChild(bar);
    streamBanner = bar;
  }

  if (runtimeApi && runtimeApi.onMessage) {
    runtimeApi.onMessage.addListener(function (msg) {
      if (msg && msg.type === "fdm-stream-detected") {
        checkAppRunning(function (running) {
          if (running) showStreamBanner(msg);
        });
      }
    });
  }

  function scan() {
    if (!document.querySelector("video, audio")) return;
    checkAppRunning(function (running) {
      if (!running) return;
      document.querySelectorAll("video, audio").forEach(attachButton);
    });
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
