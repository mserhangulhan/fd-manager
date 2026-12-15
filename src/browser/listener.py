"""
Localhost listener that bridges the browser extension to the GUI.

The native messaging host (host.py) forwards captured media URLs here;
this server invokes a callback (in the GUI thread via Tk.after) so the
video download dialog opens with the URL pre-filled.
"""
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable, Optional

logger = logging.getLogger("fdm.browser.listener")

HOST = "127.0.0.1"
PORT = 49621


class BrowserListener:
    """Tiny HTTP server on 127.0.0.1 receiving capture requests."""

    def __init__(
        self,
        callback: Callable[[dict], None],
        host: str = HOST,
        port: int = PORT,
    ) -> None:
        self._callback = callback
        self._server = ThreadingHTTPServer((host, port), self._make_handler())
        self._thread: Optional[threading.Thread] = None

    @property
    def port(self) -> int:
        return self._server.server_address[1]

    def _make_handler(self):
        callback = self._callback

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # silence default logging
                pass

            def _respond(self, code: int, obj: dict) -> None:
                body = json.dumps(obj).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.end_headers()
                self.wfile.write(body)

            def do_OPTIONS(self):
                self.send_response(204)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):
                if self.path == "/ping":
                    self._respond(200, {"ok": True})
                else:
                    self._respond(404, {"ok": False, "error": "not found"})

            def do_POST(self):
                if self.path != "/download":
                    self._respond(404, {"ok": False, "error": "not found"})
                    return
                try:
                    length = int(self.headers.get("Content-Length") or 0)
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                except Exception:
                    self._respond(400, {"ok": False, "error": "invalid json"})
                    return
                url = str(payload.get("url") or "")
                if not url.startswith(("http://", "https://")):
                    self._respond(400, {"ok": False, "error": "invalid url"})
                    return
                try:
                    callback(payload)
                except Exception:
                    logger.exception("Browser capture callback failed")
                    self._respond(500, {"ok": False, "error": "internal error"})
                    return
                self._respond(200, {"ok": True})

        return Handler

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="fdm-browser-listener",
            daemon=True,
        )
        self._thread.start()
        logger.info("Browser listener started on %s:%s", HOST, self.port)

    def stop(self) -> None:
        if self._thread is None:
            return
        self._server.shutdown()
        self._server.server_close()
        self._thread = None
