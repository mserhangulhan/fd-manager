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
