"""
FFmpeg Wrapper - Media processing utilities using FFmpeg.
Handles merging, conversion, extraction, and thumbnail generation.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import shutil
import stat
import tempfile
import zipfile
from pathlib import Path
from typing import Callable, Optional

import aiohttp

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class FFmpegNotFoundError(FileNotFoundError):
    """
    Raised when the FFmpeg binary cannot be located.

    Call :py:func:`download_ffmpeg` to fetch it automatically, or install
    FFmpeg system-wide and ensure it is on ``PATH``.
    """


# ---------------------------------------------------------------------------
# FFmpegWrapper
# ---------------------------------------------------------------------------

class FFmpegWrapper:
    """
    High-level async wrapper around the FFmpeg command-line tool.

    Parameters
    ----------
    ffmpeg_path:
        Explicit path to the ``ffmpeg`` binary.  When *None* (default) the
        binary is located via :py:meth:`find_ffmpeg`.
    ffprobe_path:
        Explicit path to the ``ffprobe`` binary.  Inferred from
        *ffmpeg_path* when *None*.

    Raises
    ------
    FFmpegNotFoundError
        If the binary cannot be found during the first operation that
        requires it.
    """

    # Common installation locations searched during auto-discovery
    _COMMON_PATHS: list[str] = [
        # Windows
        r"C:\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files\ffmpeg\bin\ffmpeg.exe",
        r"C:\Program Files (x86)\ffmpeg\bin\ffmpeg.exe",
        # Linux
        "/usr/bin/ffmpeg",
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
        "/snap/bin/ffmpeg",
        # macOS (Homebrew Intel / ARM)
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
    ]

    def __init__(
        self,
        ffmpeg_path: Optional[Path | str] = None,
        ffprobe_path: Optional[Path | str] = None,
    ) -> None:
        self._ffmpeg: Optional[Path] = Path(ffmpeg_path) if ffmpeg_path else None
        self._ffprobe: Optional[Path] = Path(ffprobe_path) if ffprobe_path else None

    # ------------------------------------------------------------------ #
    # Binary discovery                                                     #
    # ------------------------------------------------------------------ #

    @classmethod
    def find_ffmpeg(cls) -> Optional[Path]:
        """
        Locate the ``ffmpeg`` binary.

        Search order:
        1. ``PATH`` environment variable (via :py:func:`shutil.which`)
        2. Common installation directories
        3. A ``bin/`` folder next to the calling module (bundled binary)

        Returns
        -------
        Path or None
        """
        # 1. PATH
        which = shutil.which("ffmpeg")
        if which:
            return Path(which)

        # 2. Common locations
        for p in cls._COMMON_PATHS:
            candidate = Path(p)
            if candidate.is_file():
                return candidate

        # 3. Bundled: <package_root>/bin/ffmpeg[.exe]
        exe_name = "ffmpeg.exe" if platform.system() == "Windows" else "ffmpeg"
        bundled = Path(__file__).parent.parent.parent / "bin" / exe_name
        if bundled.is_file():
            return bundled

        return None

    def _require_ffmpeg(self) -> Path:
        """Return the ffmpeg path, discovering it if necessary."""
        if self._ffmpeg is None:
            self._ffmpeg = self.find_ffmpeg()
        if self._ffmpeg is None:
            raise FFmpegNotFoundError(
                "FFmpeg was not found. Install it or call download_ffmpeg()."
            )
        return self._ffmpeg

    def _require_ffprobe(self) -> Path:
        """Return the ffprobe path, deriving it from ffmpeg if necessary."""
        if self._ffprobe is None:
            ffmpeg = self._require_ffmpeg()
            probe_name = "ffprobe.exe" if ffmpeg.suffix == ".exe" else "ffprobe"
            self._ffprobe = ffmpeg.with_name(probe_name)
        if not self._ffprobe.is_file():
            # Last resort: try PATH
            which = shutil.which("ffprobe")
            if which:
                self._ffprobe = Path(which)
            else:
                raise FFmpegNotFoundError(
                    "ffprobe was not found. It is usually bundled with FFmpeg."
                )
        return self._ffprobe

    # ------------------------------------------------------------------ #
    # Public media operations                                              #
    # ------------------------------------------------------------------ #

    async def merge_av(
        self,
        video_path: Path,
        audio_path: Path,
        output_path: Path,
        on_progress: Optional[Callable[[float], None]] = None,
    ) -> Path:
        """
        Merge separate video and audio streams into a single container.

        Parameters
        ----------
        video_path:
            Path to the video-only file.
        audio_path:
            Path to the audio-only file.
        output_path:
            Destination file (created or overwritten).
        on_progress:
            Callable receiving a float ``[0.0, 1.0]`` progress value.

        Returns
        -------
        Path
            *output_path* on success.
        """
        video_info = await self.get_media_info(video_path)
        duration = video_info.get("duration", 0)

        args = [
            str(self._require_ffmpeg()),
            "-y",
            "-i", str(video_path),
            "-i", str(audio_path),
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "192k",
            "-movflags", "+faststart",
            str(output_path),
        ]

        await self._run(args, on_progress=on_progress, total_duration=duration)
        return output_path

    # ------------------------------------------------------------------ #

    async def convert(
        self,
        input_path: Path,
        output_path: Path,
        options: Optional[dict] = None,
        on_progress: Optional[Callable[[float], None]] = None,
    ) -> Path:
        """
        Convert a media file to another format.

        Parameters
        ----------
        input_path:
            Source file.
        output_path:
            Destination file (format inferred from extension).
        options:
            Extra FFmpeg options as a flat ``{flag: value}`` mapping, e.g.
            ``{"-vf": "scale=1280:-2", "-crf": "23"}``.  Flags without a
            value should map to an empty string.
        on_progress:
            Callable receiving ``[0.0, 1.0]`` progress values.

        Returns
        -------
        Path
        """
        options = options or {}
        info = await self.get_media_info(input_path)
        duration = info.get("duration", 0)

        args = [str(self._require_ffmpeg()), "-y", "-i", str(input_path)]
        for flag, value in options.items():
            args.append(flag)
            if value:
                args.append(str(value))
        args.append(str(output_path))

        await self._run(args, on_progress=on_progress, total_duration=duration)
        return output_path

    # ------------------------------------------------------------------ #

    async def extract_audio(
        self,
        video_path: Path,
        output_path: Path,
        bitrate: str = "192k",
    ) -> Path:
        """
        Extract the audio track from a video file.

        Parameters
        ----------
        video_path:
            Source video file.
        output_path:
            Destination audio file (format inferred from extension).
        bitrate:
            Target audio bitrate (default ``"192k"``).

        Returns
        -------
        Path
        """
        args = [
            str(self._require_ffmpeg()),
            "-y",
            "-i", str(video_path),
            "-vn",
            "-acodec", "libmp3lame" if output_path.suffix.lower() == ".mp3" else "copy",
            "-ab", bitrate,
            str(output_path),
        ]
        await self._run(args)
        return output_path

    # ------------------------------------------------------------------ #

    async def get_media_info(self, filepath: Path) -> dict:
        """
        Return technical metadata for *filepath*.

        Returns
        -------
        dict with keys:
            ``duration`` (float, seconds),
            ``width`` (int or None),
            ``height`` (int or None),
            ``codec`` (str, video codec name),
            ``audio_codec`` (str),
            ``bitrate`` (int, bits/s).
        """
        args = [
            str(self._require_ffprobe()),
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(filepath),
        ]

        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()

        if proc.returncode != 0:
            raise RuntimeError(
                f"ffprobe failed for '{filepath}':\n{stderr.decode(errors='replace')}"
            )

        data = json.loads(stdout.decode())
        fmt = data.get("format", {})
        streams = data.get("streams", [])

        video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), {})

        def _parse_fps(value) -> float:
            try:
                num, den = str(value).split("/")
                den_f = float(den)
                return float(num) / den_f if den_f else 0.0
            except (TypeError, ValueError):
                return 0.0

        return {
            "duration": float(fmt.get("duration") or video_stream.get("duration") or 0),
            "width": video_stream.get("width"),
            "height": video_stream.get("height"),
            "fps": _parse_fps(
                video_stream.get("avg_frame_rate") or video_stream.get("r_frame_rate")
            ),
            "codec": video_stream.get("codec_name"),
            "audio_codec": audio_stream.get("codec_name"),
            "bitrate": int(fmt.get("bit_rate") or 0),
        }

    # ------------------------------------------------------------------ #

    async def extract_thumbnail(
        self,
        video_path: Path,
        output_path: Path,
        time: str = "00:00:05",
    ) -> Path:
        """
        Capture a single frame from *video_path* as an image.

        Parameters
        ----------
        video_path:
            Source video file.
        output_path:
            Destination image file (.jpg, .png, etc.).
        time:
            Seek position in ``HH:MM:SS.ms`` format (default ``"00:00:05"``).

        Returns
        -------
        Path
        """
        args = [
            str(self._require_ffmpeg()),
            "-y",
            "-ss", time,
            "-i", str(video_path),
            "-frames:v", "1",
            "-q:v", "2",
            str(output_path),
        ]
        await self._run(args)
        return output_path

    # ------------------------------------------------------------------ #
    # Internal subprocess runner                                           #
    # ------------------------------------------------------------------ #

    async def _run(
        self,
        args: list[str],
        on_progress: Optional[Callable[[float], None]] = None,
        total_duration: float = 0,
    ) -> None:
        """
        Execute an FFmpeg command and stream stderr for progress parsing.

        Parameters
        ----------
        args:
            Full argument list (first element must be the ffmpeg binary).
        on_progress:
            Optional callable receiving a ``[0.0, 1.0]`` float each time
            a ``time=`` token is parsed from FFmpeg's stderr output.
        total_duration:
            Expected total duration in seconds; required for meaningful
            progress values.  If 0 or unknown, progress is not emitted.

        Raises
        ------
        RuntimeError
            If FFmpeg exits with a non-zero return code.
        """
        logger.debug("FFmpeg command: %s", " ".join(args))

        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        stderr_lines: list[str] = []

        async def read_stderr() -> None:
            assert proc.stderr is not None
            async for raw_line in proc.stderr:
                line = raw_line.decode(errors="replace").rstrip()
                stderr_lines.append(line)

                if on_progress and total_duration > 0:
                    progress = self._parse_progress(line, total_duration)
                    if progress is not None:
                        try:
                            on_progress(progress)
                        except Exception:
                            logger.debug("on_progress raised", exc_info=True)

        await read_stderr()
        await proc.wait()

        if proc.returncode != 0:
            tail = "\n".join(stderr_lines[-20:])
            raise RuntimeError(
                f"FFmpeg exited with code {proc.returncode}.\n{tail}"
            )

    # ------------------------------------------------------------------ #

    @staticmethod
    def _parse_progress(line: str, total_duration: float) -> Optional[float]:
        """
        Parse FFmpeg's ``time=HH:MM:SS.ms`` progress token.

        Parameters
        ----------
        line:
            A single line from FFmpeg's stderr output.
        total_duration:
            Total expected duration in seconds.

        Returns
        -------
        float or None
            Progress value in ``[0.0, 1.0]``, or *None* if the line does not
            contain a ``time=`` token.
        """
        match = re.search(r"time=(\d+):(\d+):(\d+)\.(\d+)", line)
        if not match:
            return None

        hours, minutes, seconds, centis = (int(x) for x in match.groups())
        elapsed = hours * 3600 + minutes * 60 + seconds + centis / 100.0

        if total_duration <= 0:
            return None

        return min(elapsed / total_duration, 1.0)


# ---------------------------------------------------------------------------
# FFmpeg auto-downloader
# ---------------------------------------------------------------------------

async def download_ffmpeg(
    target_dir: Optional[Path] = None,
    on_progress: Optional[Callable[[float], None]] = None,
) -> Path:
    """
    Download a static FFmpeg binary from GitHub releases.

    Currently supports **Windows x86_64** only.  On other platforms an
    ``OSError`` is raised with guidance to install FFmpeg manually.

    Parameters
    ----------
    target_dir:
        Directory where the binary should be placed.  Defaults to
        ``<project_root>/bin``.
    on_progress:
        Optional callable receiving a ``[0.0, 1.0]`` download progress.

    Returns
    -------
    Path
        Path to the extracted ``ffmpeg.exe`` (Windows) or ``ffmpeg`` binary.

    Raises
    ------
    OSError
        On unsupported platforms.
    aiohttp.ClientError
        On network failures.
    """
    system = platform.system()
    machine = platform.machine().lower()

    if system == "Windows":
        # Use the BtbN static build from GitHub releases
        release_url = (
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
            "ffmpeg-master-latest-win64-gpl.zip"
        )
        archive_ext = ".zip"
        binary_name = "ffmpeg.exe"
    elif system == "Linux":
        if "aarch64" in machine or "arm64" in machine:
            release_url = (
                "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
                "ffmpeg-master-latest-linuxarm64-gpl.tar.xz"
            )
        else:
            release_url = (
                "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/"
                "ffmpeg-master-latest-linux64-gpl.tar.xz"
            )
        archive_ext = ".tar.xz"
        binary_name = "ffmpeg"
    elif system == "Darwin":
        raise OSError(
            "Automatic FFmpeg download is not supported on macOS. "
            "Install via Homebrew: brew install ffmpeg"
        )
    else:
        raise OSError(
            f"Automatic FFmpeg download is not supported on {system}. "
            "Please install FFmpeg manually."
        )

    if target_dir is None:
        target_dir = Path(__file__).parent.parent.parent / "bin"
    target_dir.mkdir(parents=True, exist_ok=True)

    binary_path = target_dir / binary_name
    if binary_path.is_file():
        logger.info("FFmpeg already present at %s", binary_path)
        return binary_path

    logger.info("Downloading FFmpeg from %s", release_url)

    # --- Download to a temp file -----------------------------------------
    with tempfile.NamedTemporaryFile(
        delete=False, suffix=archive_ext
    ) as tmp:
        tmp_path = Path(tmp.name)

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(release_url) as resp:
                resp.raise_for_status()
                total = int(resp.headers.get("Content-Length", 0))
                downloaded = 0

                with tmp_path.open("wb") as f:
                    async for chunk in resp.content.iter_chunked(1 << 16):
                        f.write(chunk)
                        downloaded += len(chunk)
                        if on_progress and total:
                            try:
                                on_progress(downloaded / total)
                            except Exception:
                                pass

        # --- Extract the binary ----------------------------------------
        if archive_ext == ".zip":
            _extract_from_zip(tmp_path, binary_name, binary_path)
        else:
            _extract_from_tarxz(tmp_path, binary_name, binary_path)

    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass

    # Make executable on POSIX
    if system != "Windows":
        binary_path.chmod(binary_path.stat().st_mode | stat.S_IEXEC)

    logger.info("FFmpeg installed at %s", binary_path)
    return binary_path


# ---------------------------------------------------------------------------
# Archive extraction helpers
# ---------------------------------------------------------------------------

def _extract_from_zip(archive: Path, binary_name: str, dest: Path) -> None:
    """Extract *binary_name* from a zip *archive* to *dest*."""
    with zipfile.ZipFile(archive) as zf:
        members = zf.namelist()
        # Find the binary (may be nested in a directory)
        target = next(
            (m for m in members if m.endswith(f"bin/{binary_name}") or m.endswith(binary_name)),
            None,
        )
        if target is None:
            raise FileNotFoundError(
                f"Could not find '{binary_name}' inside the downloaded archive."
            )
        with zf.open(target) as src, dest.open("wb") as out:
            shutil.copyfileobj(src, out)


def _extract_from_tarxz(archive: Path, binary_name: str, dest: Path) -> None:
    """Extract *binary_name* from a ``.tar.xz`` *archive* to *dest*."""
    import tarfile

    with tarfile.open(archive, "r:xz") as tf:
        member = next(
            (
                m for m in tf.getmembers()
                if m.isfile() and (m.name.endswith(f"/{binary_name}") or m.name == binary_name)
            ),
            None,
        )
        if member is None:
            raise FileNotFoundError(
                f"Could not find '{binary_name}' inside the downloaded archive."
            )
        src = tf.extractfile(member)
        if src is None:
            raise RuntimeError(f"Failed to open '{member.name}' from archive.")
        with dest.open("wb") as out:
            shutil.copyfileobj(src, out)
