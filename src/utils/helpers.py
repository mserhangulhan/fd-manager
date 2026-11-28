"""
src/utils/helpers.py
====================
General-purpose utility functions for the Free Download Manager.

Functions
---------
* format_size(bytes) -> str
* format_speed(bps) -> str
* format_time(seconds) -> str
* format_eta(seconds) -> str
* sanitize_filename(name) -> str
* get_unique_filename(path) -> Path
* detect_file_category(extension) -> str
* parse_content_disposition(header) -> Optional[str]
* is_downloadable_url(url) -> bool
* extract_domain(url) -> str
* calculate_checksum(filepath, algorithm) -> str
* human_readable_error(exc) -> str
* open_file_location(filepath) -> None
* get_system_proxy() -> Optional[dict]
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_WINDOWS_FORBIDDEN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_WINDOWS_RESERVED = frozenset(
    {
        "CON", "PRN", "AUX", "NUL",
        "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
        "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
    }
)

_CATEGORIES: dict[str, frozenset[str]] = {
    "compressed": frozenset(
        {"zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "dmg", "tgz", "tbz2"}
    ),
    "documents": frozenset(
        {
            "pdf", "epub", "mobi", "doc", "docx", "xls", "xlsx",
            "ppt", "pptx", "txt", "rtf", "odt", "ods", "odp", "csv",
        }
    ),
    "music": frozenset(
        {"mp3", "flac", "wav", "aac", "ogg", "wma", "m4a", "opus", "aiff"}
    ),
    "programs": frozenset(
        {"exe", "msi", "deb", "rpm", "apk", "appimage", "dmg", "pkg", "bat", "sh"}
    ),
    "video": frozenset(
        {"mp4", "mkv", "avi", "mov", "flv", "webm", "wmv", "m4v", "ts", "3gp"}
    ),
    "images": frozenset(
        {"jpg", "jpeg", "png", "gif", "webp", "svg", "bmp", "ico", "tiff", "psd"}
    ),
}

_DOWNLOADABLE_EXTENSIONS: frozenset[str] = frozenset(
    ext for exts in _CATEGORIES.values() for ext in exts
) | frozenset({"bin", "dat", "cue", "rom", "torrent"})


# ---------------------------------------------------------------------------
# Formatting functions
# ---------------------------------------------------------------------------

def format_size(bytes_: int) -> str:
    """Format a byte count into a human-readable string.

    Examples
    --------
    >>> format_size(0)
    '0 B'
    >>> format_size(1024)
    '1.00 KB'
    >>> format_size(1_610_612_736)
    '1.50 GB'

    Parameters
    ----------
    bytes_:
        Size in bytes.  Negative values are clamped to 0.

    Returns
    -------
    str
        Formatted string, e.g. ``"1.50 GB"``.
    """
    if bytes_ <= 0:
        return "0 B"

    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    value = float(bytes_)
    unit_idx = 0

    while value >= 1024.0 and unit_idx < len(units) - 1:
        value /= 1024.0
        unit_idx += 1

    if unit_idx == 0:
        return f"{int(value)} B"
    return f"{value:.2f} {units[unit_idx]}"


def format_speed(bps: float) -> str:
    """Format a transfer speed in bytes per second into a human-readable string.

    Examples
    --------
    >>> format_speed(0.0)
    '0 B/s'
    >>> format_speed(2_411_724.8)
    '2.30 MB/s'

    Parameters
    ----------
    bps:
        Speed in bytes per second.

    Returns
    -------
    str
        Formatted speed string, e.g. ``"2.30 MB/s"``.
    """
    if bps <= 0.0:
        return "0 B/s"

    units = ["B/s", "KB/s", "MB/s", "GB/s"]
    value = bps
    unit_idx = 0

    while value >= 1024.0 and unit_idx < len(units) - 1:
        value /= 1024.0
        unit_idx += 1

    if unit_idx == 0:
        return f"{int(value)} B/s"
    return f"{value:.2f} {units[unit_idx]}"


def format_time(seconds: int) -> str:
    """Format a duration in seconds into a human-readable time string.

    Examples
    --------
    >>> format_time(45)
    '45s'
    >>> format_time(3600 + 23 * 60 + 45)
    '1h 23m 45s'

    Parameters
    ----------
    seconds:
        Non-negative integer seconds.

    Returns
    -------
    str
        e.g. ``"1h 23m 45s"`` or ``"0s"``.
    """
    if seconds <= 0:
        return "0s"

    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)

    parts: list[str] = []
    if hours > 0:
        parts.append(f"{hours}h")
    if minutes > 0:
        parts.append(f"{minutes}m")
    if secs > 0 or not parts:
        parts.append(f"{secs}s")

    return " ".join(parts)


def format_eta(seconds: Optional[int]) -> str:
    """Format an estimated time of arrival (ETA) into a natural-language string.

    Examples
    --------
    >>> format_eta(None)
    '—'
    >>> format_eta(0)
    'complete'
    >>> format_eta(45)
    'about 45 seconds'
    >>> format_eta(300)
    'about 5 minutes'
    >>> format_eta(7200)
    'about 2 hours'

    Parameters
    ----------
    seconds:
        Seconds remaining, or ``None`` when unknown / infinite.

    Returns
    -------
    str
        Human-readable ETA string or ``"—"``.
    """
    if seconds is None:
        return "—"
    if seconds <= 0:
        return "complete"

    if seconds < 60:
        return f"about {seconds} second{'s' if seconds != 1 else ''}"

    minutes = round(seconds / 60)
    if minutes < 60:
        return f"about {minutes} minute{'s' if minutes != 1 else ''}"

    hours = round(seconds / 3600)
    if hours < 24:
        return f"about {hours} hour{'s' if hours != 1 else ''}"

    days = round(seconds / 86400)
    return f"about {days} day{'s' if days != 1 else ''}"


# ---------------------------------------------------------------------------
# Filesystem helpers
# ---------------------------------------------------------------------------

def sanitize_filename(name: str, fallback: str = "download") -> str:
    """Sanitize a filename for the Windows filesystem.

    Strips forbidden characters (``< > : " / \\ | ? *``), control characters,
    leading/trailing dots and spaces, and avoids Windows reserved device names.

    Parameters
    ----------
    name:
        Raw, untrusted filename.
    fallback:
        Name to use when *name* is empty after sanitization.

    Returns
    -------
    str
        Sanitized filename.
    """
    if not name:
        return fallback

    # Unquote URL encoding
    name = urllib.parse.unquote(name)

    # Replace forbidden characters with underscore
    name = _WINDOWS_FORBIDDEN_CHARS.sub("_", name)

    # Strip leading/trailing dots and spaces
    name = name.strip(". ")

    if not name:
        name = fallback

    # Avoid Windows reserved device names
    stem, ext = os.path.splitext(name)
    if stem.upper() in _WINDOWS_RESERVED:
        stem = f"_{stem}"
        name = stem + ext

    # Truncate to 255 chars preserving extension
    max_len = 255
    if len(name) > max_len:
        if ext:
            stem_limit = max_len - len(ext)
            stem = stem[:stem_limit]
            name = stem + ext
        else:
            name = name[:max_len]

    return name or fallback


def get_unique_filename(path: Path) -> Path:
    """Return a non-colliding path by appending ``(1)``, ``(2)`` … if *path* exists.

    Parameters
    ----------
    path:
        Target file path.

    Returns
    -------
    Path
        An unused file path in the same directory.
    """
    if not path.exists():
        return path

    stem = path.stem
    suffix = path.suffix
    directory = path.parent
    counter = 1

    while True:
        candidate = directory / f"{stem} ({counter}){suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def detect_file_category(extension: str) -> str:
    """Classify a file extension into a standard category.

    Categories: ``"compressed"``, ``"documents"``, ``"music"``,
    ``"programs"``, ``"video"``, ``"images"``, or ``"other"``.

    Parameters
    ----------
    extension:
        Extension with or without the leading dot, e.g. ``".zip"`` or ``"zip"``.

    Returns
    -------
    str
        Category name.
    """
    ext = extension.lstrip(".").lower()
    for category, extensions in _CATEGORIES.items():
        if ext in extensions:
            return category
    return "other"


def parse_content_disposition(header: str) -> Optional[str]:
    """Extract a filename from a ``Content-Disposition`` header string.

    Supports RFC 5987 / RFC 6266 ``filename*=UTF-8''...`` and plain ``filename=``.

    Parameters
    ----------
    header:
        Raw header value, e.g. ``attachment; filename="archive.zip"``.

    Returns
    -------
    Optional[str]
        Decoded filename, or ``None`` if not found.
    """
    if not header:
        return None

    # Try RFC 5987 filename*=charset'lang'encoded
    star_match = re.search(
        r"""filename\*\s*=\s*([^'"]+)'([^']*)'([^;\s]+)""",
        header,
        re.IGNORECASE,
    )
    if star_match:
        charset = star_match.group(1).strip()
        encoded = star_match.group(3).strip()
        try:
            return urllib.parse.unquote(encoded, encoding=charset or "utf-8")
        except (LookupError, UnicodeDecodeError):
            pass

    # Try standard filename="value" or filename=value
    plain_match = re.search(
        r"""filename\s*=\s*(?:"([^"]+)"|([^\s;]+))""",
        header,
        re.IGNORECASE,
    )
    if plain_match:
        return plain_match.group(1) or plain_match.group(2)

    return None


def is_downloadable_url(url: str) -> bool:
    """Return ``True`` if *url* points to a downloadable file by extension.

    Parameters
    ----------
    url:
        URL string.

    Returns
    -------
    bool
    """
    try:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https"):
            return False
        path = parsed.path.rstrip("/")
        last = path.rsplit("/", 1)[-1] if "/" in path else path
        if "." in last:
            ext = last.rsplit(".", 1)[-1].lower()
            return ext in _DOWNLOADABLE_EXTENSIONS
    except Exception:  # noqa: BLE001
        pass
    return False


def extract_domain(url: str) -> str:
    """Extract the hostname / domain from a URL.

    Parameters
    ----------
    url:
        URL string.

    Returns
    -------
    str
        Domain name, or an empty string on error.
    """
    try:
        parsed = urllib.parse.urlparse(url)
        return parsed.hostname or ""
    except Exception:  # noqa: BLE001
        return ""


def calculate_checksum(filepath: Path, algorithm: str = "sha256") -> str:
    """Calculate the cryptographic checksum of a file on disk (streamed).

    Parameters
    ----------
    filepath:
        Path to the file.
    algorithm:
        Hash algorithm name supported by :mod:`hashlib` (e.g. ``"md5"``,
        ``"sha1"``, ``"sha256"``, ``"sha512"``).  Defaults to ``"sha256"``.

    Returns
    -------
    str
        Hexadecimal hash digest string.

    Raises
    ------
    FileNotFoundError
        If *filepath* does not exist.
    ValueError
        If *algorithm* is unsupported.
    """
    h = hashlib.new(algorithm)
    chunk_size = 65_536  # 64 KiB

    with open(filepath, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)

    return h.hexdigest()


def human_readable_error(exc: Exception) -> str:
    """Translate common network / I/O exceptions into friendly error messages.

    Parameters
    ----------
    exc:
        The caught exception.

    Returns
    -------
    str
        User-friendly explanation.
    """
    import aiohttp

    if isinstance(exc, aiohttp.ClientResponseError):
        code = exc.status
        if code == 401:
            return "Authentication required (HTTP 401)."
        if code == 403:
            return "Access denied by server (HTTP 403)."
        if code == 404:
            return "File not found on server (HTTP 404)."
        if code == 416:
            return "Requested range not satisfiable (HTTP 416). File may have changed."
        if code >= 500:
            return f"Server error (HTTP {code}). Try again later."
        return f"HTTP error {code}: {exc.message}"

    if isinstance(exc, (aiohttp.ClientConnectionError, ConnectionRefusedError)):
        return "Could not connect to server. Check your internet connection."

    if isinstance(exc, (aiohttp.ServerTimeoutError, TimeoutError)):
        return "Connection timed out. Server is not responding."

    if isinstance(exc, PermissionError):
        return f"Permission denied writing to disk: {exc.filename or ''}"

    if isinstance(exc, OSError):
        if getattr(exc, "errno", None) == 28:  # ENOSPC
            return "Not enough free disk space."
        return f"Disk I/O error: {exc.strerror}"

    # Generic fallback
    msg = str(exc).strip()
    return msg if msg else type(exc).__name__


def open_file_location(filepath: Path) -> None:
    """Open the file's parent folder and highlight the file in Windows Explorer.

    On non-Windows platforms, opens the parent folder using the default file manager.

    Parameters
    ----------
    filepath:
        Path to the file on disk.
    """
    path_str = str(filepath.resolve())

    if sys.platform == "win32":
        try:
            # /select,<path> highlights the specific file in Explorer
            subprocess.run(["explorer", f"/select,{path_str}"], check=False)
            return
        except OSError as exc:
            logger.warning("Could not open Explorer with /select: %s", exc)

    # Fallback: open parent folder
    parent_str = str(filepath.parent.resolve())
    try:
        if sys.platform == "win32":
            os.startfile(parent_str)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", parent_str], check=False)
        else:
            subprocess.run(["xdg-open", parent_str], check=False)
    except OSError as exc:
        logger.error("Failed to open file location %s: %s", parent_str, exc)


def get_system_proxy() -> Optional[dict[str, str]]:
    """Detect system proxy settings from environment variables and Windows registry.

    Checks:
    1. Standard environment variables (``HTTP_PROXY``, ``HTTPS_PROXY``, ``ALL_PROXY``).
    2. Windows Internet Settings in registry (``HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Internet Settings``).

    Returns
    -------
    Optional[dict[str, str]]
        Dictionary with ``"http"`` and/or ``"https"`` keys mapped to proxy URLs,
        or ``None`` if no proxy is configured.
    """
    # 1. Environment variables
    http_env = os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy")
    https_env = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    all_env = os.environ.get("ALL_PROXY") or os.environ.get("all_proxy")

    proxies: dict[str, str] = {}
    if http_env:
        proxies["http"] = http_env
    if https_env:
        proxies["https"] = https_env
    elif all_env:
        proxies["https"] = all_env
    if all_env and "http" not in proxies:
        proxies["http"] = all_env

    if proxies:
        logger.debug("System proxy detected from environment: %s", proxies)
        return proxies

    # 2. Windows registry check
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore

            reg_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, reg_path) as key:
                proxy_enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
                if proxy_enable:
                    proxy_server, _ = winreg.QueryValueEx(key, "ProxyServer")
                    if proxy_server:
                        # Format can be "ip:port" or "http=ip:port;https=ip:port"
                        if "=" in proxy_server:
                            for part in proxy_server.split(";"):
                                proto, host = part.split("=", 1)
                                proto = proto.strip().lower()
                                if not host.startswith("http"):
                                    host = f"http://{host}"
                                proxies[proto] = host
                        else:
                            server = proxy_server
                            if not server.startswith("http"):
                                server = f"http://{server}"
                            proxies["http"] = server
                            proxies["https"] = server

                        logger.debug("System proxy detected from Windows registry: %s", proxies)
                        return proxies if proxies else None
        except OSError:
            logger.debug("Could not read Windows proxy settings from registry.")

    return None
