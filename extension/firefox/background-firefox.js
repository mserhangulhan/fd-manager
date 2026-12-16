/* FD-Manager Video Capture — Firefox background script.
   Fast path: post directly to the running app's localhost listener.
   Fallback: launch the app through the native messaging host. */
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

browser.runtime.onMessage.addListener(function (msg) {
  if (!msg) return undefined;
  if (msg.type === "fdm-app-status") {
    return pingApp().then(function (ok) { return { ok: ok }; });
  }
  if (msg.type !== "fdm-download") return undefined;

  return fetch("http://127.0.0.1:49621/download", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(msg),
  })
    .then(function (r) {
      return r.json();
    })
    .then(function (resp) {
      if (resp && resp.ok) return resp;
      return {
        ok: false,
        error: (resp && resp.error) || "FD-Manager cevap vermedi",
      };
    })
    .catch(function () {
      return new Promise(function (resolve) {
        var port = browser.runtime.connectNative("com.fdmanager.host");
        port.onMessage.addListener(function (resp) {
          resolve(resp || { ok: true });
          port.disconnect();
        });
        port.onDisconnect.addListener(function () {
          var err = browser.runtime.lastError;
          resolve({
            ok: false,
            error: err ? err.message : "Native host bağlantısı koptu",
          });
        });
        port.postMessage(msg);
      });
    });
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
if (browser.webRequest && browser.webRequest.onCompleted) {
  browser.webRequest.onCompleted.addListener(function (details) {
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
      browser.tabs.sendMessage(details.tabId, {
        type: "fdm-stream-detected",
        url: details.url,
        kind: kind,
      }).catch(function () { /* tab has no content script */ });
    });
  }, { urls: ["<all_urls>"] });
}
