"""
Chrome native messaging host for FD-Manager.

Chrome launches this (the FD-Manager executable with --native-host) and
communicates over stdio using 4-byte little-endian length-prefixed JSON.
Nothing may be printed to stdout except framed messages.

Flow: read capture payload -> POST to the running app's localhost
listener; if the app is not running, launch it with --browser-url.
"""
import json
import logging
import os
import struct
import subprocess
import sys
import urllib.request
from pathlib import Path

from src.browser.listener import HOST, PORT

logger = logging.getLogger("fdm.browser.host")


def encode_message(obj: dict) -> bytes:
    payload = json.dumps(obj).encode("utf-8")
    return struct.pack("<I", len(payload)) + payload


def send_message(obj: dict) -> None:
    os.write(1, encode_message(obj))


def _read_exact(fd: int, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = os.read(fd, n - len(data))
        if not chunk:
            raise EOFError("native host stdin closed")
        data += chunk
    return data


def read_message(fd: int = 0) -> dict:
    (length,) = struct.unpack("<I", _read_exact(fd, 4))
    return json.loads(_read_exact(fd, length).decode("utf-8"))


def _post(payload: dict, timeout: float = 2.0) -> bool:
    req = urllib.request.Request(
        f"http://{HOST}:{PORT}/download",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _spawn_app(url: str) -> bool:
    if os.environ.get("FDM_NO_SPAWN"):
        return False
    if getattr(sys, "frozen", False):
        cmd = [sys.executable, "--browser-url", url]
    else:
        main_py = Path(__file__).resolve().parent.parent.parent / "main.py"
        cmd = [sys.executable, str(main_py), "--browser-url", url]
    try:
        subprocess.Popen(cmd, close_fds=True)
        return True
    except Exception:
        logger.exception("Failed to launch FD-Manager")
        return False


def process(payload: dict) -> dict:
    """Handle one capture payload and return the reply for Chrome."""
    url = str(payload.get("url") or payload.get("pageUrl") or "")
    if not url.startswith(("http://", "https://")):
        return {"ok": False, "error": "invalid url"}
    if _post(payload):
        return {"ok": True, "forwarded": True}
    if _spawn_app(url):
        return {"ok": True, "launched": True}
    return {"ok": False, "error": "FD-Manager is not running"}


def run() -> int:
    # Log to a file only: stdout is the protocol channel.
    try:
        log_dir = Path(os.environ.get("LOCALAPPDATA", ".")) / "FDManager"
        log_dir.mkdir(parents=True, exist_ok=True)
        logging.basicConfig(
            filename=str(log_dir / "native_host.log"),
            level=logging.INFO,
            format="%(asctime)s %(levelname)s %(message)s",
        )
    except Exception:
        pass

    while True:
        try:
            payload = read_message(0)
        except EOFError:
            break
        except Exception:
            logger.exception("Failed to read native message")
            break
        try:
            send_message(process(payload))
        except Exception:
            logger.exception("Failed to handle native message")
            try:
                send_message({"ok": False, "error": "internal error"})
            except Exception:
                break
    return 0


if __name__ == "__main__":
    sys.exit(run())
