"""
src/network/traffic_monitor.py
==============================
Network traffic monitor for the Free Download Manager.

Responsibilities
----------------
* Poll the system clipboard every 500 ms and detect URLs that look like
  downloadable files.
* Accept URLs pushed from a browser extension via submit_url().
* Fire registered callbacks whenever a new download URL is detected.
* De-duplicate URLs within the same session.
* Support an exclusion list of glob patterns that silence matching URLs.

Dependencies
------------
* pyperclip  (clipboard access)
* Standard library only beyond that.
"""

from __future__ import annotations

import fnmatch
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Callable
from urllib.parse import urlparse

try:
    import pyperclip  # type: ignore
    _PYPERCLIP_AVAILABLE = True
except ImportError:  # pragma: no cover
    _PYPERCLIP_AVAILABLE = False

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: File extensions considered downloadable (lower-case, without leading dot).
DOWNLOADABLE_EXTENSIONS: frozenset[str] = frozenset(
    {
        "zip", "exe", "mp4", "mp3", "pdf", "rar", "7z",
        "mkv", "avi", "mov", "flv", "webm", "iso", "dmg",
        "deb", "apk", "epub", "doc", "docx", "xls", "xlsx",
    }
)

#: Clipboard polling interval in seconds.
_POLL_INTERVAL: float = 0.5

#: Simple URL pattern – we validate further after matching.
_URL_RE = re.compile(
    r"https?://[^\s\"'<>()[\]{}|\\^`\x00-\x1f]+",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DetectedDownload:
    """Represents a URL that has been identified as a downloadable resource.

    Attributes
    ----------
    url:
        The raw URL as extracted from the clipboard or submitted via the
        browser extension.
    source:
        Human-readable string describing where the URL came from, e.g.
        ``"clipboard"`` or ``"browser_extension"``.
    detected_at:
        Unix timestamp (float) of the moment the URL was first detected.
    extension:
        Lower-case file extension extracted from the URL path (without the
        leading dot), or an empty string when none could be determined.
    """

    url: str
    source: str
    detected_at: float
    extension: str = ""


# ---------------------------------------------------------------------------
# Main class
# ---------------------------------------------------------------------------

class TrafficMonitor:
    """Monitors clipboard and browser-extension submissions for downloadable URLs.

    Usage
    -----
    ::

        monitor = TrafficMonitor()
        monitor.on_download_detected(lambda d: print(d))
        monitor.start()

        # Later …
        monitor.stop()

    The clipboard daemon thread is started as a **daemon** thread so that it
    will not prevent the process from exiting when the main thread finishes.
    """

    def __init__(
        self,
        exclusion_patterns: list[str] | None = None,
        poll_interval: float = _POLL_INTERVAL,
    ) -> None:
        """
        Parameters
        ----------
        exclusion_patterns:
            Optional list of glob patterns (as accepted by :func:`fnmatch.fnmatch`)
            against which each URL is matched.  Matching URLs are silently
            ignored.  Example: ``["*tracker.example.com*", "*.css"]``.
        poll_interval:
            Clipboard polling interval in seconds.  Defaults to 0.5 s.
        """
        self._exclusion_patterns: list[str] = exclusion_patterns or []
        self._poll_interval: float = poll_interval

        # Callbacks registered via on_download_detected()
        self._callbacks: list[Callable[[DetectedDownload], None]] = []

        # URLs seen in this session (de-duplication)
        self._seen_urls: set[str] = set()
        self._seen_lock = threading.Lock()

        # Clipboard daemon state
        self._last_clipboard: str = ""
        self._running = False
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def on_download_detected(
        self, callback: Callable[[DetectedDownload], None]
    ) -> None:
        """Register a callback to be invoked when a new download is detected.

        The callback receives a single :class:`DetectedDownload` argument and
        is called from the clipboard-polling thread (or the calling thread when
        :meth:`submit_url` is used directly).  It should therefore be
        thread-safe and return quickly.

        Parameters
        ----------
        callback:
            A callable that accepts a :class:`DetectedDownload` instance.
        """
        self._callbacks.append(callback)
        logger.debug("Registered download-detected callback: %s", callback)

    def submit_url(self, url: str, source: str = "browser_extension") -> bool:
        """Manually submit a URL for processing (e.g. from a browser extension).

        Parameters
        ----------
        url:
            The URL to evaluate.
        source:
            Label describing the submission origin.  Defaults to
            ``"browser_extension"``.

        Returns
        -------
        bool
            ``True`` if the URL was accepted and callbacks were fired;
            ``False`` if the URL was rejected (not downloadable, excluded, or
            already seen this session).
        """
        logger.debug("submit_url called: url=%r source=%r", url, source)
        return self._process_url(url.strip(), source)

    def start(self) -> None:
        """Start the clipboard polling daemon thread.

        Calling this more than once without an intervening :meth:`stop` is a
        no-op.
        """
        if self._running:
            logger.warning("TrafficMonitor is already running.")
            return

        if not _PYPERCLIP_AVAILABLE:
            logger.error(
                "pyperclip is not installed; clipboard monitoring is disabled. "
                "Install it with: pip install pyperclip"
            )
            return

        self._running = True
        self._thread = threading.Thread(
            target=self._clipboard_loop,
            name="fdm-clipboard-monitor",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "Clipboard monitor started (poll_interval=%.3f s).", self._poll_interval
        )

    def stop(self) -> None:
        """Stop the clipboard polling daemon thread gracefully."""
        if not self._running:
            return
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=self._poll_interval * 3)
            self._thread = None
        logger.info("Clipboard monitor stopped.")

    def reset_session(self) -> None:
        """Clear the set of seen URLs so that previously detected URLs can be
        detected again.  Useful when the user starts a new download session."""
        with self._seen_lock:
            self._seen_urls.clear()
        logger.debug("Session URL history cleared.")

    def add_exclusion_pattern(self, pattern: str) -> None:
        """Add a glob exclusion pattern at runtime.

        Parameters
        ----------
        pattern:
            A glob pattern as accepted by :func:`fnmatch.fnmatch`.
        """
        self._exclusion_patterns.append(pattern)
        logger.debug("Added exclusion pattern: %r", pattern)

    @property
    def is_running(self) -> bool:
        """``True`` if the clipboard daemon thread is active."""
        return self._running

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _clipboard_loop(self) -> None:
        """Main loop executed in the daemon thread."""
        logger.debug("Clipboard polling loop started.")
        while self._running:
            try:
                text: str = pyperclip.paste() or ""
                if text != self._last_clipboard:
                    self._last_clipboard = text
                    self._scan_text(text, source="clipboard")
            except Exception:  # noqa: BLE001
                # pyperclip can raise on some platforms when the clipboard is
                # unavailable; log but keep looping.
                logger.exception("Error reading clipboard.")
            time.sleep(self._poll_interval)
        logger.debug("Clipboard polling loop exited.")

    def _scan_text(self, text: str, source: str) -> None:
        """Extract all URLs from *text* and process each one."""
        for match in _URL_RE.finditer(text):
            self._process_url(match.group(0), source)

    def _process_url(self, url: str, source: str) -> bool:
        """Evaluate a single URL and fire callbacks if it qualifies.

        Parameters
        ----------
        url:
            The URL candidate string.
        source:
            Label used in the resulting :class:`DetectedDownload`.

        Returns
        -------
        bool
            ``True`` when the URL was accepted and callbacks were fired.
        """
        if not url:
            return False

        # Basic URL validation
        try:
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"}:
                return False
            if not parsed.netloc:
                return False
        except Exception:  # noqa: BLE001
            logger.debug("Could not parse URL %r – skipped.", url)
            return False

        # Extension whitelist check
        extension = self._extract_extension(parsed.path)
        if extension not in DOWNLOADABLE_EXTENSIONS:
            logger.debug("URL %r has non-downloadable extension %r – skipped.", url, extension)
            return False

        # Exclusion list check
        if self._is_excluded(url):
            logger.debug("URL %r matched an exclusion pattern – skipped.", url)
            return False

        # De-duplication
        with self._seen_lock:
            if url in self._seen_urls:
                logger.debug("URL %r already seen this session – skipped.", url)
                return False
            self._seen_urls.add(url)

        detected = DetectedDownload(
            url=url,
            source=source,
            detected_at=time.time(),
            extension=extension,
        )
        logger.info(
            "Download detected: url=%r extension=%r source=%r",
            url, extension, source,
        )
        self._fire_callbacks(detected)
        return True

    def _extract_extension(self, path: str) -> str:
        """Return the lower-case extension (without dot) from a URL path, or
        an empty string if none can be determined."""
        # Strip query string fragments already removed by urlparse; take the
        # last path segment.
        last_segment = path.rstrip("/").rsplit("/", 1)[-1]
        if "." in last_segment:
            ext = last_segment.rsplit(".", 1)[-1].lower()
            # Guard against very long or obviously invalid extensions
            if 1 <= len(ext) <= 10 and ext.isalnum():
                return ext
        return ""

    def _is_excluded(self, url: str) -> bool:
        """Return ``True`` if *url* matches any exclusion pattern."""
        for pattern in self._exclusion_patterns:
            if fnmatch.fnmatch(url, pattern):
                return True
        return False

    def _fire_callbacks(self, download: DetectedDownload) -> None:
        """Invoke all registered callbacks with *download*."""
        for cb in self._callbacks:
            try:
                cb(download)
            except Exception:  # noqa: BLE001
                logger.exception("Exception in download-detected callback %s.", cb)
