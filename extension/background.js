/* FD-Manager Video Capture — background service worker.
   Fast path: if the FD-Manager app is already running, post the capture
   directly to its localhost listener. Fallback: launch the app through
   the native messaging host (src/browser/host.py). */
/* App-running check: cached ping to the localhost listener. The content
   script asks before showing any button/banner, so nothing is injected
   while FD-Manager is closed. */
var appStatusCache = { at: 0, ok: false };
function pingApp() {
  var now = Date.now();
  var ttl = appStatusCache.ok ? 10000 : 3000;
  if (now - appStatusCache.at < ttl) return Promise.resolve(appStatusCache.ok);
  return fetch("http://127.0.0.1:49621/ping")
    .then(function (r) { return r.json(); })
    .then(function (resp) {
      appStatusCache = { at: Date.now(), ok: !!(resp && resp.ok) };
      return appStatusCache.ok;
    })
    .catch(function () {
      appStatusCache = { at: Date.now(), ok: false };
      return false;
    });
}

chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (!msg) return;
  if (msg.type === "fdm-app-status") {
    pingApp().then(function (ok) { sendResponse({ ok: ok }); });
    return true;
  }
  if (msg.type !== "fdm-download") return;

  fetch("http://127.0.0.1:49621/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(msg),
  })
    .then(function (r) {
      return r.json();
    })
    .then(function (resp) {
      if (resp && resp.ok) {
        sendResponse(resp);
      } else {
        sendResponse({
          ok: false,
          error: (resp && resp.error) || "FD-Manager cevap vermedi",
        });
      }
    })
    .catch(function () {
      chrome.runtime.sendNativeMessage(
        "com.fdmanager.host",
        msg,
        function (resp) {
          if (chrome.runtime.lastError) {
            sendResponse({ ok: false, error: chrome.runtime.lastError.message });
          } else {
            sendResponse(resp || { ok: true });
          }
        }
      );
    });
  return true; // keep the message channel open for the async reply
});

/* HLS/DASH sniffing: watch network requests for .m3u8/.mpd playlists and
   offer them in the page via the content script banner. */
var seenStreams = {};
function streamKind(url) {
  try {
    var path = new URL(url).pathname.toLowerCase();
    if (path.endsWith(".m3u8")) return "hls";
    if (path.endsWith(".mpd")) return "dash";
  } catch (e) { /* ignore malformed URLs */ }
  return null;
}
if (chrome.webRequest && chrome.webRequest.onCompleted) {
  chrome.webRequest.onCompleted.addListener(function (details) {
    if (!details || details.tabId < 0) return;
    var kind = streamKind(details.url);
    if (!kind) return;
    var key = details.tabId + "|" + details.url;
    if (seenStreams[key]) return;
    if (Object.keys(seenStreams).length > 200) seenStreams = {};
    seenStreams[key] = true;
    pingApp().then(function (running) {
      if (!running) {
        delete seenStreams[key]; // allow re-detection after the app opens
        return;
      }
      chrome.tabs.sendMessage(
        details.tabId,
        { type: "fdm-stream-detected", url: details.url, kind: kind },
        function () { void chrome.runtime.lastError; }
      );
    });
  }, { urls: ["<all_urls>"] });
}
