/* FD-Manager Video Capture — background service worker.
   Fast path: if the FD-Manager app is already running, post the capture
   directly to its localhost listener. Fallback: launch the app through
   the native messaging host (src/browser/host.py). */
chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (!msg || msg.type !== "fdm-download") return;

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
    chrome.tabs.sendMessage(
      details.tabId,
      { type: "fdm-stream-detected", url: details.url, kind: kind },
      function () { void chrome.runtime.lastError; }
    );
  }, { urls: ["<all_urls>"] });
}
