/* FD-Manager Video Capture — background service worker.
   Forwards capture requests from the content script to the FD-Manager
   native messaging host (see src/browser/host.py), which launches or
   notifies the running app. */
chrome.runtime.onMessage.addListener(function (msg, sender, sendResponse) {
  if (!msg || msg.type !== "fdm-download") return;

  chrome.runtime.sendNativeMessage("com.fdmanager.host", msg, function (resp) {
    if (chrome.runtime.lastError) {
      sendResponse({
        ok: false,
        error: "FD-Manager bulunamadı. Uygulamayı açıp tekrar deneyin.",
      });
    } else {
      sendResponse(resp || { ok: true });
    }
  });
  return true; // keep the message channel open for the async reply
});
