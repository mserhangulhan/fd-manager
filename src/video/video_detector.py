"""
Video Detector - Detects and extracts video information from URLs.
Uses yt-dlp as backend for maximum site compatibility (1000+ sites).
"""

from __future__ import annotations

import asyncio
import functools
from dataclasses import dataclass, field
from typing import Any, Optional
import logging

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class VideoDetectionError(Exception):
    """Raised when video information cannot be extracted from a URL."""


class LiveStreamError(VideoDetectionError):
    """Raised when the URL points to an active live stream."""


class UnsupportedSiteError(VideoDetectionError):
    """Raised when yt-dlp does not support the given URL."""


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class VideoFormat:
    """Represents a single downloadable format for a video."""

    format_id: str
    ext: str
    resolution: str                     # e.g. "1920x1080", "audio only"
    width: Optional[int]
    height: Optional[int]
    fps: Optional[float]
    vcodec: Optional[str]
    acodec: Optional[str]
    filesize: Optional[int]             # bytes; may be None if unknown
    tbr: Optional[float]               # total bitrate  (kbps)
    abr: Optional[float]               # audio bitrate  (kbps)
    vbr: Optional[float]               # video bitrate  (kbps)
    is_audio_only: bool
    url: Optional[str]                  # direct stream URL (may be absent)

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @property
    def quality_label(self) -> str:
        """Human-readable quality label such as '1080p60' or '128kbps'."""
        if self.is_audio_only:
            abr = int(self.abr) if self.abr else "?"
            return f"{abr}kbps {self.acodec or ''}".strip()
        fps_str = f"{int(self.fps)}fps" if self.fps and self.fps > 30 else ""
        height = self.height or "?"
        return f"{height}p{fps_str}"

    @property
    def filesize_mb(self) -> Optional[float]:
        if self.filesize is None:
            return None
        return round(self.filesize / 1_048_576, 2)


@dataclass
class VideoInfo:
    """Aggregated information about a video or playlist."""

    id: str
    title: str
    url: str
    thumbnail: Optional[str]
    duration: Optional[int]            # seconds
    duration_str: Optional[str]        # "HH:MM:SS"
    description: Optional[str]
    uploader: Optional[str]
    upload_date: Optional[str]         # "YYYYMMDD"
    view_count: Optional[int]
    like_count: Optional[int]
    extractor: str
    formats: list[VideoFormat] = field(default_factory=list)
    is_playlist: bool = False
    playlist_entries: list[dict] = field(default_factory=list)
    webpage_url: Optional[str] = None


# ---------------------------------------------------------------------------
# VideoDetector
# ---------------------------------------------------------------------------

class VideoDetector:
    """
    Detects video metadata and available formats for a given URL.

    Uses yt-dlp under the hood; all blocking I/O is offloaded to a thread
    pool executor so the caller's event loop is never blocked.
    """

    def __init__(self, config: Optional[dict] = None) -> None:
        self._config: dict = config or {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    async def detect(self, url: str) -> VideoInfo:
        """
        Extract full video information for *url*.

        Parameters
        ----------
        url:
            Any URL that yt-dlp supports.

        Returns
        -------
        VideoInfo
            Populated info object including all available formats.

        Raises
        ------
        LiveStreamError
            If the URL is an active live stream.
        UnsupportedSiteError
            If yt-dlp cannot handle the URL.
        VideoDetectionError
            For any other extraction failure.
        """
        try:
            info = await self._run_in_executor(self._extract_info, url)
        except Exception as exc:
            self._rethrow(exc, url)

        if info.get("is_live"):
            raise LiveStreamError(
                f"'{url}' is an active live stream — live downloads are not supported."
            )

        return self._parse_info(info, url)

    async def get_formats(self, url: str) -> list[VideoFormat]:
        """
        Return all available formats sorted by quality (best first).

        Video-only formats precede audio-only formats; within each group
        formats are sorted by total bitrate descending.
        """
        info = await self.detect(url)
        return info.formats  # already sorted in _parse_info

    async def get_direct_url(self, url: str, format_id: str) -> str:
        """
        Extract the direct stream URL for a specific *format_id*.

        Parameters
        ----------
        url:
            Original webpage URL.
        format_id:
            The ``format_id`` as returned by :py:meth:`get_formats`.

        Returns
        -------
        str
            Direct, time-limited CDN / stream URL.
        """
        opts = self._ydl_opts()
        opts["format"] = format_id

        info = await self._run_in_executor(self._extract_info, url, opts)
        direct = info.get("url") or (
            info.get("requested_formats", [{}])[0].get("url")
        )
        if not direct:
            raise VideoDetectionError(
                f"Could not obtain a direct URL for format '{format_id}'."
            )
        return direct

    # ------------------------------------------------------------------ #
    # Utility helpers (sync, may be called from outside)                  #
    # ------------------------------------------------------------------ #

    def is_playlist(self, url: str) -> bool:
        """Return *True* if *url* looks like a playlist or channel."""
        lower = url.lower()
        playlist_hints = [
            "playlist?list=", "/playlist/", "/channel/", "/user/",
            "@", "/sets/", "/album/", "/collection/",
        ]
        return any(h in lower for h in playlist_hints)

    async def is_live(self, url: str) -> bool:
        """
        Return *True* when *url* refers to an active live stream.

        Raises :py:exc:`LiveStreamError` as a side effect so callers that
        only want to *detect* liveness can rely on the exception instead
        of the return value.
        """
        try:
            await self.detect(url)
            return False
        except LiveStreamError:
            return True

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _ydl_opts(self) -> dict:
        """Return the base yt-dlp option dictionary."""
        return {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "extract_flat": "in_playlist",   # shallow playlist extraction
            "ignoreerrors": False,
            "geo_bypass": True,
            "nocheckcertificate": False,
            "socket_timeout": self._config.get("socket_timeout", 30),
            "retries": self._config.get("retries", 3),
            "cookiefile": self._config.get("cookiefile"),           # optional
            "http_headers": self._config.get("http_headers", {}),
        }

    # ------------------------------------------------------------------ #

    def _extract_info(self, url: str, extra_opts: Optional[dict] = None) -> dict:
        """Synchronous yt-dlp extraction — always call via executor."""
        try:
            import yt_dlp  # type: ignore[import]
        except ImportError as exc:
            raise VideoDetectionError(
                "yt-dlp is not installed. Run: pip install yt-dlp"
            ) from exc

        opts = {**self._ydl_opts(), **(extra_opts or {})}

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)

        if info is None:
            raise VideoDetectionError(f"yt-dlp returned no information for '{url}'.")

        return info

    # ------------------------------------------------------------------ #

    async def _run_in_executor(self, func, *args) -> Any:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, functools.partial(func, *args))

    # ------------------------------------------------------------------ #

    @staticmethod
    def _parse_format(fmt: dict) -> VideoFormat:
        """Convert a raw yt-dlp format dict into a :py:class:`VideoFormat`."""
        width: Optional[int] = fmt.get("width")
        height: Optional[int] = fmt.get("height")
        vcodec: Optional[str] = fmt.get("vcodec")
        acodec: Optional[str] = fmt.get("acodec")

        # yt-dlp uses "none" strings to indicate absence
        if vcodec == "none":
            vcodec = None
        if acodec == "none":
            acodec = None

        is_audio_only = vcodec is None and acodec is not None

        if width and height:
            resolution = f"{width}x{height}"
        elif is_audio_only:
            resolution = "audio only"
        else:
            resolution = fmt.get("format_note") or "unknown"

        return VideoFormat(
            format_id=fmt.get("format_id", ""),
            ext=fmt.get("ext", ""),
            resolution=resolution,
            width=width,
            height=height,
            fps=fmt.get("fps"),
            vcodec=vcodec,
            acodec=acodec,
            filesize=fmt.get("filesize") or fmt.get("filesize_approx"),
            tbr=fmt.get("tbr"),
            abr=fmt.get("abr"),
            vbr=fmt.get("vbr"),
            is_audio_only=is_audio_only,
            url=fmt.get("url"),
        )

    # ------------------------------------------------------------------ #

    @staticmethod
    def _format_duration(seconds: Optional[int]) -> Optional[str]:
        if seconds is None:
            return None
        h, rem = divmod(int(seconds), 3600)
        m, s = divmod(rem, 60)
        if h:
            return f"{h:02d}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    # ------------------------------------------------------------------ #

    def _parse_info(self, info: dict, original_url: str) -> VideoInfo:
        """
        Convert a raw yt-dlp info dict into a :py:class:`VideoInfo`.

        Handles both single videos and playlists transparently.
        """
        is_playlist = info.get("_type") == "playlist" or bool(
            info.get("entries")
        )

        # --- formats --------------------------------------------------
        raw_formats: list[dict] = info.get("formats") or []
        formats: list[VideoFormat] = []

        for fmt in raw_formats:
            try:
                formats.append(self._parse_format(fmt))
            except Exception as exc:
                logger.debug("Could not parse format %s: %s", fmt.get("format_id"), exc)

        # Sort: video formats (by height desc, then tbr desc), then audio-only
        def sort_key(f: VideoFormat):
            is_audio = int(f.is_audio_only)   # 0 for video, 1 for audio-only
            height = -(f.height or 0)
            tbr = -(f.tbr or 0)
            return (is_audio, height, tbr)

        formats.sort(key=sort_key)

        # --- playlist entries -----------------------------------------
        playlist_entries: list[dict] = []
        if is_playlist:
            for entry in info.get("entries") or []:
                if entry:
                    playlist_entries.append(
                        {
                            "id": entry.get("id"),
                            "title": entry.get("title"),
                            "url": entry.get("url") or entry.get("webpage_url"),
                            "duration": entry.get("duration"),
                        }
                    )

        duration = info.get("duration")

        return VideoInfo(
            id=info.get("id", ""),
            title=info.get("title", "Untitled"),
            url=original_url,
            thumbnail=info.get("thumbnail"),
            duration=int(duration) if duration else None,
            duration_str=self._format_duration(duration),
            description=info.get("description"),
            uploader=info.get("uploader") or info.get("channel"),
            upload_date=info.get("upload_date"),
            view_count=info.get("view_count"),
            like_count=info.get("like_count"),
            extractor=info.get("extractor", ""),
            formats=formats,
            is_playlist=is_playlist,
            playlist_entries=playlist_entries,
            webpage_url=info.get("webpage_url") or original_url,
        )

    # ------------------------------------------------------------------ #

    @staticmethod
    def _rethrow(exc: Exception, url: str) -> None:
        """Translate yt-dlp errors into our custom exception hierarchy."""
        msg = str(exc)

        # Import lazily to avoid hard dependency at module level
        try:
            import yt_dlp.utils as ydl_utils  # type: ignore[import]
            if isinstance(exc, ydl_utils.DownloadError):
                inner = msg.lower()
                if "unsupported url" in inner or "no suitable" in inner:
                    raise UnsupportedSiteError(
                        f"The site for '{url}' is not supported by yt-dlp."
                    ) from exc
                if "is a live stream" in inner or "live" in inner:
                    raise LiveStreamError(
                        f"'{url}' is an active live stream."
                    ) from exc
                raise VideoDetectionError(f"yt-dlp error: {msg}") from exc
        except ImportError:
            pass

        raise VideoDetectionError(f"Detection failed for '{url}': {msg}") from exc
