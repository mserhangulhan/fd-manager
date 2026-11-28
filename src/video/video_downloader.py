"""
Video Downloader - Downloads videos from supported sites using yt-dlp.
Handles format selection, audio/video merging, subtitles, and metadata.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Data models
# ---------------------------------------------------------------------------

@dataclass
class VideoDownloadResult:
    """Describes the outcome of a completed video download."""

    output_path: Path
    title: str
    duration: Optional[int]            # seconds
    format_id: str
    resolution: str                    # e.g. "1920x1080" or "audio only"
    filesize: Optional[int]            # bytes


# ---------------------------------------------------------------------------
# Quality map
# ---------------------------------------------------------------------------

_QUALITY_FORMAT_MAP: dict[str, str] = {
    "best":       "bestvideo+bestaudio/best",
    "worst":      "worstvideo+worstaudio/worst",
    "4k":         "bestvideo[height<=2160]+bestaudio/best[height<=2160]",
    "2k":         "bestvideo[height<=1440]+bestaudio/best[height<=1440]",
    "1080p":      "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
    "720p":       "bestvideo[height<=720]+bestaudio/best[height<=720]",
    "480p":       "bestvideo[height<=480]+bestaudio/best[height<=480]",
    "360p":       "bestvideo[height<=360]+bestaudio/best[height<=360]",
    "240p":       "bestvideo[height<=240]+bestaudio/best[height<=240]",
    "audio-only": "bestaudio/best",
}


# ---------------------------------------------------------------------------
# VideoDownloader
# ---------------------------------------------------------------------------

class VideoDownloader:
    """
    Downloads videos and playlists from any yt-dlp–supported site.

    All blocking I/O is offloaded to a thread pool executor so the
    caller's asyncio event loop is never blocked.

    Parameters
    ----------
    config:
        Optional dictionary with keys:

        ``ffmpeg_location`` – path to ffmpeg binary (auto-detected if absent)
        ``retries``         – number of retries on network errors (default 5)
        ``socket_timeout``  – seconds (default 30)
        ``cookiefile``      – path to Netscape-format cookie file
        ``concurrent_frags``– number of fragments to download in parallel
    """

    def __init__(self, config: Optional[dict] = None) -> None:
        self._config: dict = config or {}

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    async def download(
        self,
        url: str,
        output_dir: str | Path,
        quality: str = "best",
        format_id: Optional[str] = None,
        audio_only: bool = False,
        audio_codec: str = "mp3",
        audio_language: Optional[str] = None,
        subtitles: bool = False,
        subtitle_langs: list[str] | None = None,
        embed_subtitles: bool = True,
        save_subtitles_separate: bool = True,
        embed_thumbnail: bool = False,
        embed_metadata: bool = True,
        on_progress: Optional[Callable[[dict], None]] = None,
        output_template: Optional[str] = None,
    ) -> VideoDownloadResult:
        """
        Download a single video.

        Parameters
        ----------
        url:
            Any URL that yt-dlp supports.
        output_dir:
            Directory where the finished file will be saved.
        quality:
            Preset quality label: ``"best"``, ``"1080p"``, ``"720p"``,
            ``"480p"``, ``"360p"``, ``"240p"``, ``"4k"``, ``"2k"``,
            ``"worst"``, ``"audio-only"``.  Ignored when *format_id* is set.
        format_id:
            Exact yt-dlp format id; overrides *quality*.
        audio_only:
            When *True* extract audio only (MP3 / M4A).
        subtitles:
            Download and embed subtitles.
        subtitle_langs:
            ISO 639-1 language codes to fetch (default ``["tr", "en"]``).
        embed_thumbnail:
            Embed the video thumbnail into the file.
        embed_metadata:
            Embed title, uploader, etc. via FFmpegMetadata.
        on_progress:
            Callable invoked with yt-dlp progress dicts during download.

        Returns
        -------
        VideoDownloadResult
        """
        if subtitle_langs is None:
            subtitle_langs = ["tr", "en"]

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        # Collect completed file path via closure
        completed: dict[str, Any] = {}

        opts = self._build_ydl_opts(
            output_dir=output_dir,
            quality=quality,
            format_id=format_id,
            audio_only=audio_only,
            audio_codec=audio_codec,
            audio_language=audio_language,
            subtitles=subtitles,
            subtitle_langs=subtitle_langs,
            embed_subtitles=embed_subtitles,
            save_subtitles_separate=save_subtitles_separate,
            embed_thumbnail=embed_thumbnail,
            embed_metadata=embed_metadata,
            on_progress=on_progress,
            completed=completed,
            output_template=output_template,
        )

        info = await self._run_in_executor(self._do_download, url, opts)

        result = self._build_result(info, completed, output_dir)
        if subtitles and embed_subtitles and not save_subtitles_separate:
            self._cleanup_subtitle_files(result.output_path)
        return result

    # ------------------------------------------------------------------ #

    async def download_playlist(
        self,
        url: str,
        output_dir: str | Path,
        quality: str = "best",
        max_items: Optional[int] = None,
        subtitles: bool = False,
        subtitle_langs: list[str] | None = None,
        embed_subtitles: bool = True,
        save_subtitles_separate: bool = True,
        output_template: Optional[str] = None,
    ) -> list[VideoDownloadResult]:
        """
        Download every video in a playlist.

        Parameters
        ----------
        url:
            Playlist / channel URL.
        output_dir:
            Root directory; each video is placed in a sub-folder named after
            the playlist.
        quality:
            Quality preset (applied to every item).
        max_items:
            Limit the number of items downloaded (``None`` = all).

        Returns
        -------
        list[VideoDownloadResult]
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        completed_list: list[dict] = []
        results: list[VideoDownloadResult] = []

        opts = self._build_ydl_opts(
            output_dir=output_dir,
            quality=quality,
            format_id=None,
            audio_only=False,
            subtitles=subtitles,
            subtitle_langs=subtitle_langs or ["tr", "en"],
            embed_subtitles=embed_subtitles,
            save_subtitles_separate=save_subtitles_separate,
            embed_thumbnail=False,
            embed_metadata=True,
            on_progress=None,
            completed={"list": completed_list},
            is_playlist=True,
            output_template=output_template,
        )

        if max_items is not None:
            opts["playlistend"] = max_items

        all_infos = await self._run_in_executor(self._do_download_playlist, url, opts)

        for info in all_infos:
            results.append(self._build_result(info, {}, output_dir))

        return results

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _build_ydl_opts(
        self,
        output_dir: Path,
        quality: str,
        format_id: Optional[str],
        audio_only: bool,
        subtitles: bool,
        subtitle_langs: list[str],
        embed_thumbnail: bool,
        embed_metadata: bool,
        on_progress: Optional[Callable],
        completed: dict,
        is_playlist: bool = False,
        audio_codec: str = "mp3",
        audio_language: Optional[str] = None,
        embed_subtitles: bool = True,
        save_subtitles_separate: bool = True,
        output_template: Optional[str] = None,
    ) -> dict:
        """Assemble the yt-dlp options dictionary."""

        # ---- format selection ----------------------------------------
        if audio_only:
            if audio_language:
                fmt = f"bestaudio[language={audio_language}]/bestaudio[language^={audio_language}]/bestaudio/best"
            else:
                fmt = "bestaudio/best"
        elif format_id:
            fmt = format_id
        else:
            fmt = self._quality_to_format(quality, audio_language=audio_language)

        # ---- output template -----------------------------------------
        if output_template:
            outtmpl = str(output_dir / output_template)
        elif is_playlist:
            outtmpl = str(
                output_dir / "%(playlist_title)s" / "%(playlist_index)s - %(title)s.%(ext)s"
            )
        else:
            outtmpl = str(output_dir / "%(title)s.%(ext)s")

        # ---- postprocessors -----------------------------------------
        postprocessors: list[dict] = []

        if audio_only:
            codec = "wav" if audio_codec.lower() in ("wav", "wave") else "mp3"
            postprocessors.append(
                {"key": "FFmpegExtractAudio", "preferredcodec": codec, "preferredquality": "192"}
            )
        else:
            # Merge separate video+audio streams with FFmpeg
            postprocessors.append({"key": "FFmpegVideoConvertor", "preferedformat": "mp4"})

        need_subs = bool(subtitles and (embed_subtitles or save_subtitles_separate))
        if subtitles and embed_subtitles and not audio_only:
            postprocessors.append({"key": "FFmpegEmbedSubtitle", "already_have_subtitle": False})

        if embed_thumbnail:
            postprocessors.append({"key": "EmbedThumbnail", "already_have_thumbnail": False})

        if embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})

        # ---- progress hook wrapper -----------------------------------
        hooks: list[Callable] = [self._make_progress_hook(on_progress, completed)]

        # ---- full options dict ---------------------------------------
        opts: dict = {
            "format": fmt,
            "outtmpl": outtmpl,
            "quiet": True,
            "no_warnings": True,
            "merge_output_format": "mp4",
            "writethumbnail": embed_thumbnail,
            "writesubtitles": need_subs,
            "writeautomaticsub": need_subs,
            "subtitleslangs": subtitle_langs if need_subs else [],
            "subtitlesformat": "srt/vtt/best",
            "embedthumbnail": embed_thumbnail,
            "postprocessors": postprocessors,
            "progress_hooks": hooks,
            "retries": self._config.get("retries", 5),
            "socket_timeout": self._config.get("socket_timeout", 30),
            "concurrent_fragment_downloads": self._config.get("concurrent_frags", 4),
            "geo_bypass": True,
            "nocheckcertificate": False,
            "ignoreerrors": is_playlist,   # skip bad items in playlists
        }

        if self._config.get("ffmpeg_location"):
            opts["ffmpeg_location"] = self._config["ffmpeg_location"]

        if self._config.get("cookiefile"):
            opts["cookiefile"] = self._config["cookiefile"]

        return opts

    # ------------------------------------------------------------------ #

    @staticmethod
    def _quality_to_format(quality: str, audio_language: Optional[str] = None) -> str:
        """
        Map a human-readable quality label to a yt-dlp format selector.

        Unknown labels fall back to ``"bestvideo+bestaudio/best"``.
        """
        base_fmt = _QUALITY_FORMAT_MAP.get(quality.lower(), "bestvideo+bestaudio/best")
        if audio_language:
            audio_spec = f"bestaudio[language={audio_language}]/bestaudio[language^={audio_language}]/bestaudio"
            if "+bestaudio" in base_fmt:
                return base_fmt.replace("+bestaudio", f"+({audio_spec})")
            elif "bestaudio" in base_fmt:
                return base_fmt.replace("bestaudio", f"({audio_spec})")
            else:
                return f"{base_fmt}+({audio_spec})"
        return base_fmt

    # ------------------------------------------------------------------ #

    def _make_progress_hook(
        self,
        on_progress: Optional[Callable[[dict], None]],
        completed: dict,
    ) -> Callable[[dict], None]:
        """Return a yt-dlp progress hook that delegates to *on_progress*."""

        def hook(d: dict) -> None:
            if d.get("status") == "finished":
                # Store the final filename so _build_result can find it
                completed["filename"] = d.get("filename") or d.get("info_dict", {}).get("_filename")
                completed["info"] = d.get("info_dict", {})

            if on_progress is not None:
                try:
                    on_progress(d)
                except Exception:
                    logger.debug("on_progress callback raised an exception", exc_info=True)

        return hook

    # ------------------------------------------------------------------ #

    @staticmethod
    def _do_download(url: str, opts: dict) -> dict:
        """Synchronous yt-dlp download — always call via executor."""
        try:
            import yt_dlp  # type: ignore[import]
        except ImportError as exc:
            raise ImportError("yt-dlp is not installed. Run: pip install yt-dlp") from exc

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)

        return info or {}

    # ------------------------------------------------------------------ #

    @staticmethod
    def _do_download_playlist(url: str, opts: dict) -> list[dict]:
        """Synchronous playlist download — always call via executor."""
        try:
            import yt_dlp  # type: ignore[import]
        except ImportError as exc:
            raise ImportError("yt-dlp is not installed. Run: pip install yt-dlp") from exc

        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True) or {}

        entries = info.get("entries") or []
        return [e for e in entries if e]

    # ------------------------------------------------------------------ #

    @staticmethod
    def _cleanup_subtitle_files(output_path: Path) -> None:
        """Remove subtitle sidecar files when user wants embed-only."""
        if not output_path:
            return
        try:
            stem = output_path.stem
            parent = output_path.parent
            for p in parent.iterdir():
                if not p.is_file():
                    continue
                if not p.name.startswith(stem + "."):
                    continue
                if p.suffix.lower() in {".vtt", ".srt", ".ass", ".sub", ".lrc"}:
                    try:
                        p.unlink()
                    except Exception:
                        pass
        except Exception:
            pass

    @staticmethod
    def _build_result(
        info: dict,
        completed: dict,
        output_dir: Path,
    ) -> VideoDownloadResult:
        """Construct a :py:class:`VideoDownloadResult` from yt-dlp data."""

        # Try to find the actual output file
        candidates_to_try = [
            completed.get("filename"),
            (info.get("requested_downloads") or [{}])[0].get("filepath"),
            info.get("_filename"),
        ]

        output_path = None
        for cand in candidates_to_try:
            if cand:
                p = Path(cand)
                if p.is_file():
                    output_path = p.resolve()
                    break
                # If postprocessed, it might have changed extension (e.g. .mp4, .mp3, .wav, .mkv)
                base = p.with_suffix("")
                for ext in [".mp4", ".mp3", ".wav", ".mkv", ".webm", ".m4a"]:
                    cand_ext = base.with_suffix(ext)
                    if cand_ext.is_file():
                        output_path = cand_ext.resolve()
                        break
                if output_path:
                    break

        if not output_path or not output_path.is_file():
            # Best-effort fallback: scan the output dir for the most recent media file
            media_files = []
            for ext in ("*.mp4", "*.mkv", "*.webm", "*.mp3", "*.wav", "*.m4a"):
                media_files.extend(output_dir.glob(ext))
            if media_files:
                media_files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
                output_path = media_files[0].resolve()
            else:
                fallback_str = completed.get("filename") or info.get("_filename")
                output_path = Path(fallback_str).resolve() if fallback_str else output_dir.resolve()

        # Determine resolution from requested_downloads or formats
        req_dl = (info.get("requested_downloads") or [{}])[0]
        width = req_dl.get("width") or info.get("width")
        height = req_dl.get("height") or info.get("height")
        if width and height:
            resolution = f"{width}x{height}"
        else:
            resolution = "audio only"

        actual_size = output_path.stat().st_size if output_path and output_path.is_file() else None
        return VideoDownloadResult(
            output_path=output_path,
            title=info.get("title", "Unknown"),
            duration=info.get("duration"),
            format_id=req_dl.get("format_id") or info.get("format_id", ""),
            resolution=resolution,
            filesize=actual_size or req_dl.get("filesize") or req_dl.get("filesize_approx"),
        )

    # ------------------------------------------------------------------ #

    @staticmethod
    async def _run_in_executor(func: Callable, *args: Any) -> Any:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, functools.partial(func, *args))
