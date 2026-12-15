/* FD-Manager Video Capture — Firefox background script.
   Fast path: post directly to the running app's localhost listener.
   Fallback: launch the app through the native messaging host. */
browser.runtime.onMessage.addListener(function (msg) {
  if (!msg || msg.type !== "fdm-download") return undefined;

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
