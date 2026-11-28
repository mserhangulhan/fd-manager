"""
Native Messaging Host - Bridges browser extensions with FDM.
Implements Chrome/Firefox native messaging protocol (stdin/stdout with 4-byte length prefix).
"""
import sys
import json
import struct
import asyncio
import logging
import socket
import threading
import time
from typing import Optional, Dict, Any

# ---------------------------------------------------------------------------
# Logging: write to stderr only (stdout is the native-messaging channel)
# ---------------------------------------------------------------------------
logging.basicConfig(
    stream=sys.stderr,
    level=logging.DEBUG,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("fdm.native_host")

FDM_TCP_HOST = "127.0.0.1"
FDM_TCP_PORT = 19283
VERSION      = "1.0.0"


# ===========================================================================
# Low-level stdio protocol
# ===========================================================================

def read_message() -> Dict[str, Any]:
    """
    Read one native-messaging message from stdin.
    Format: 4-byte little-endian uint32 length prefix, then UTF-8 JSON payload.
    Returns the decoded dict (or raises EOFError on EOF).
    """
    raw_len = sys.stdin.buffer.read(4)
    if len(raw_len) < 4:
        raise EOFError("stdin closed")
    msg_len = struct.unpack("<I", raw_len)[0]
    if msg_len == 0:
        return {}
    raw_msg = sys.stdin.buffer.read(msg_len)
    if len(raw_msg) < msg_len:
        raise EOFError("incomplete message")
    return json.loads(raw_msg.decode("utf-8"))


def send_message(msg: Dict[str, Any]) -> None:
    """
    Write one native-messaging message to stdout.
    Format: 4-byte little-endian uint32 length prefix, then UTF-8 JSON payload.
    """
    encoded = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    sys.stdout.buffer.write(struct.pack("<I", len(encoded)))
    sys.stdout.buffer.write(encoded)
    sys.stdout.buffer.flush()


# ===========================================================================
# FDM TCP client
# ===========================================================================

class FDMClient:
    """
    Thin TCP client that forwards commands to a running FDM instance
    listening on localhost:19283.
    """

    TIMEOUT = 5.0

    def __init__(self, host: str = FDM_TCP_HOST, port: int = FDM_TCP_PORT):
        self.host = host
        self.port = port

    def send_command(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        """Send *cmd* dict to FDM and return the response dict."""
        try:
            with socket.create_connection((self.host, self.port),
                                          timeout=self.TIMEOUT) as sock:
                payload = json.dumps(cmd).encode("utf-8")
                # Simple framing: 4-byte length + payload
                sock.sendall(struct.pack("<I", len(payload)) + payload)
                raw_len = self._recv_exact(sock, 4)
                resp_len = struct.unpack("<I", raw_len)[0]
                raw_resp = self._recv_exact(sock, resp_len)
                return json.loads(raw_resp.decode("utf-8"))
        except ConnectionRefusedError:
            return {"error": "FDM not running", "fdm_running": False}
        except socket.timeout:
            return {"error": "FDM connection timed out", "fdm_running": False}
        except Exception as exc:
            return {"error": str(exc), "fdm_running": False}

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("FDM closed connection early")
            buf += chunk
        return buf

    def is_running(self) -> bool:
        resp = self.send_command({"command": "ping"})
        return resp.get("status") == "ok"


_fdm_client = FDMClient()


def connect_to_fdm() -> FDMClient:
    """Return (and lazily initialise) the global FDMClient."""
    return _fdm_client


# ===========================================================================
# Message dispatcher
# ===========================================================================

def handle_message(msg: Dict[str, Any]) -> Dict[str, Any]:
    """
    Dispatch an incoming browser-extension command.

    Supported commands
    ------------------
    ping              -> {"status": "ok", "version": VERSION}
    get_status        -> {"active": int, "queued": int, "fdm_running": bool}
    download_url      -> forward to FDM via TCP
    download_video    -> forward to FDM via TCP (opens video dialog)
    """
    command = msg.get("command", "")
    log.debug("Received command: %s", command)

    if command == "ping":
        return {"status": "ok", "version": VERSION}

    if command == "get_status":
        client = connect_to_fdm()
        resp   = client.send_command({"command": "get_status"})
        if "error" in resp:
            return {
                "fdm_running": False,
                "active":      0,
                "queued":      0,
                "error":       resp["error"],
            }
        return {
            "fdm_running": True,
            "active":      resp.get("active",  0),
            "queued":      resp.get("queued",  0),
            "completed":   resp.get("completed", 0),
        }

    if command == "download_url":
        url      = msg.get("url", "")
        filename = msg.get("filename", "")
        referrer = msg.get("referrer", "")
        cookies  = msg.get("cookies", "")

        if not url:
            return {"error": "No URL provided"}

        client = connect_to_fdm()
        resp   = client.send_command({
            "command":  "add_download",
            "url":      url,
            "filename": filename,
            "referrer": referrer,
            "cookies":  cookies,
        })
        if "error" in resp:
            return {"status": "queued_locally",
                    "message": "FDM not running; will start when FDM launches.",
                    "url": url}
        return {"status": "added", "task_id": resp.get("task_id")}

    if command == "download_video":
        url    = msg.get("url", "")
        if not url:
            return {"error": "No URL provided"}

        client = connect_to_fdm()
        resp   = client.send_command({
            "command": "open_video_dialog",
            "url":     url,
        })
        if "error" in resp:
            return {"status": "error", "message": resp["error"]}
        return {"status": "dialog_opened"}

    return {"error": f"Unknown command: {command!r}"}


# ===========================================================================
# Main loop (runs as the native messaging host process)
# ===========================================================================

def main() -> None:
    """
    Entry point when run as a native messaging host.
    Reads messages from stdin, processes them, writes responses to stdout.
    Exits cleanly when stdin is closed.
    """
    log.info("FDM native messaging host started (version %s)", VERSION)
    while True:
        try:
            msg = read_message()
        except EOFError:
            log.info("stdin closed, exiting.")
            break
        except Exception as exc:
            log.error("Error reading message: %s", exc)
            break

        try:
            response = handle_message(msg)
        except Exception as exc:
            log.exception("Unhandled error in handle_message")
            response = {"error": str(exc)}

        try:
            send_message(response)
        except Exception as exc:
            log.error("Error sending response: %s", exc)
            break

    log.info("FDM native messaging host exiting.")


# ===========================================================================
# NativeMessagingServer  – runs INSIDE the main FDM application
# ===========================================================================

class NativeMessagingServer:
    """
    TCP server that listens on localhost:19283 for connections from the
    native messaging host process and dispatches commands to the FDM core.
    """

    def __init__(self, config, host: str = FDM_TCP_HOST,
                 port: int = FDM_TCP_PORT):
        self.config  = config
        self.host    = host
        self.port    = port
        self._server: Optional[socket.socket] = None
        self._thread: Optional[threading.Thread] = None
        self._running = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        self._running = True
        self._server  = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._server.bind((self.host, self.port))
            self._server.listen(5)
            self._server.settimeout(1.0)
            log.info("NativeMessagingServer listening on %s:%d",
                     self.host, self.port)
        except OSError as exc:
            log.error("Cannot bind %s:%d – %s", self.host, self.port, exc)
            return

        self._thread = threading.Thread(target=self._accept_loop,
                                        daemon=True, name="fdm-nm-server")
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._server:
            try:
                self._server.close()
            except Exception:
                pass
        if self._thread:
            self._thread.join(timeout=3)

    # ------------------------------------------------------------------
    # Accept loop
    # ------------------------------------------------------------------

    def _accept_loop(self) -> None:
        while self._running:
            try:
                conn, addr = self._server.accept()
                t = threading.Thread(target=self._handle_connection,
                                     args=(conn, addr),
                                     daemon=True)
                t.start()
            except socket.timeout:
                continue
            except OSError:
                break

    def _handle_connection(self, conn: socket.socket, addr) -> None:
        log.debug("New connection from %s", addr)
        try:
            with conn:
                conn.settimeout(10.0)
                # Read peek / initial bytes to detect HTTP request (from browser extension fetch) vs binary TCP framing
                peek_data = conn.recv(4096)
                if not peek_data:
                    return

                # Check if it's an HTTP request (GET / POST / OPTIONS)
                if peek_data.startswith((b"GET ", b"POST ", b"OPTIONS ", b"HEAD ")):
                    self._handle_http_request(conn, peek_data)
                    return

                # Otherwise handle framed binary protocol
                raw_len = peek_data[:4]
                msg_len = struct.unpack("<I", raw_len)[0]
                raw_data = peek_data[4:4 + msg_len]
                while len(raw_data) < msg_len:
                    chunk = conn.recv(msg_len - len(raw_data))
                    if not chunk:
                        break
                    raw_data += chunk
                cmd = json.loads(raw_data.decode("utf-8"))
                log.debug("Server received binary cmd: %s", cmd)

                response = self._dispatch(cmd)

                # Send framed response
                payload = json.dumps(response).encode("utf-8")
                conn.sendall(struct.pack("<I", len(payload)) + payload)
        except Exception as exc:
            log.error("Error handling connection from %s: %s", addr, exc)

    def _handle_http_request(self, conn: socket.socket, initial_data: bytes) -> None:
        """Handle browser extension HTTP fetch requests with CORS support."""
        try:
            # Parse HTTP method and headers
            header_end = initial_data.find(b"\r\n\r\n")
            if header_end == -1:
                return
            header_text = initial_data[:header_end].decode("utf-8", errors="ignore")
            lines = header_text.split("\r\n")
            request_line = lines[0]
            method = request_line.split(" ")[0].upper()

            cors_headers = (
                b"Access-Control-Allow-Origin: *\r\n"
                b"Access-Control-Allow-Methods: GET, POST, OPTIONS\r\n"
                b"Access-Control-Allow-Headers: Content-Type\r\n"
            )

            if method == "OPTIONS":
                response = b"HTTP/1.1 200 OK\r\n" + cors_headers + b"Content-Length: 0\r\n\r\n"
                conn.sendall(response)
                return

            body = initial_data[header_end + 4:]
            cmd = {}
            if body:
                try:
                    cmd = json.loads(body.decode("utf-8", errors="ignore"))
                except Exception:
                    cmd = {}

            # Fallback query parsing if GET
            if method == "GET" and "?" in request_line:
                import urllib.parse
                qs = request_line.split(" ")[1].split("?", 1)[1]
                params = urllib.parse.parse_qs(qs)
                cmd = {k: v[0] for k, v in params.items()}

            resp_data = self._dispatch(cmd)
            resp_bytes = json.dumps(resp_data).encode("utf-8")
            response = (
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: application/json; charset=utf-8\r\n"
                + cors_headers +
                f"Content-Length: {len(resp_bytes)}\r\n\r\n".encode("ascii")
                + resp_bytes
            )
            conn.sendall(response)
        except Exception as exc:
            log.error("Error handling HTTP request: %s", exc)

    @staticmethod
    def _recv_exact(sock: socket.socket, n: int) -> bytes:
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError("connection closed")
            buf += chunk
        return buf

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------

    def _dispatch(self, cmd: Dict[str, Any]) -> Dict[str, Any]:
        command = cmd.get("command", "")

        if command == "ping":
            return {"status": "ok", "version": VERSION}

        if command == "get_status":
            queue = getattr(self.config, "download_queue", None)
            if queue is None:
                return {"active": 0, "queued": 0, "completed": 0}
            tasks = queue.get_all_tasks()
            active    = sum(1 for t in tasks
                            if getattr(t, "status", "") == "downloading")
            queued    = sum(1 for t in tasks
                            if getattr(t, "status", "") == "queued")
            completed = sum(1 for t in tasks
                            if getattr(t, "status", "") == "complete")
            return {"active": active, "queued": queued,
                    "completed": completed}

        if command == "add_download":
            queue = getattr(self.config, "download_queue", None)
            if queue is None:
                return {"error": "Download queue not available"}
            try:
                from pathlib import Path
                url      = cmd.get("url", "")
                filename = cmd.get("filename") or \
                           url.rstrip("/").split("/")[-1] or "download"
                save_dir = getattr(self.config, "default_download_dir",
                                   Path.home() / "Downloads")
                task_id  = queue.add_task(
                    url=url,
                    save_path=str(Path(save_dir) / filename),
                    filename=filename,
                    referrer=cmd.get("referrer") or None,
                )
                return {"status": "added", "task_id": str(task_id)}
            except Exception as exc:
                return {"error": str(exc)}

        if command == "open_video_dialog" or command == "download_video":
            # Schedule toast popup or video download dialog on the main tkinter thread
            url = cmd.get("url", "")
            main_win = getattr(self.config, "main_window", None)
            if main_win and url:
                try:
                    # Trigger the toast popup for instant download choices
                    main_win.after(0, lambda u=url: main_win._show_clipboard_popup(u))
                    return {"status": "popup_triggered", "url": url}
                except Exception as exc:
                    return {"error": str(exc)}
            return {"error": "Main window not available"}

        return {"error": f"Unknown command: {command!r}"}


def _open_video_dialog(parent, config, url: str) -> None:
    try:
        from src.ui.video_download_dialog import VideoDownloadDialog
    except ImportError:
        from ui.video_download_dialog import VideoDownloadDialog
    dlg = VideoDownloadDialog(parent, config, url=url)
    dlg.grab_set()


# ===========================================================================
# Script entry point
# ===========================================================================

if __name__ == "__main__":
    main()
