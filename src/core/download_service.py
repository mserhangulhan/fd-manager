"""
Download Manager Service - Bridges DownloadEngine and GUI.
Provides a unified interface for adding, controlling, and querying downloads
(both direct file downloads and stream/video downloads like YouTube).
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Callable, Dict, List, Optional
from dataclasses import dataclass

from src.core.download_engine import DownloadEngine, DownloadTask, DownloadStatus
from src.video.supported_sites import is_supported as is_video_site
from src.video.video_downloader import VideoDownloader

logger = logging.getLogger("fdm.service")


@dataclass
class ServiceTaskWrapper:
    """Wrapper that matches what MainWindow Treeview expects."""
    task_id: str
    filename: str
    save_path: str = ""
    total_size: int = 0
    downloaded_bytes: int = 0
    status: str = "queued"
    speed_bps: float = 0.0
    eta_seconds: Optional[int] = None
    category: str = "other"
    url: str = ""
    is_video: bool = False

    @property
    def progress_percent(self) -> float:
        if self.total_size <= 0:
            return 100.0 if self.status == "complete" else 0.0
        return min(100.0, (self.downloaded_bytes / self.total_size) * 100.0)


class DownloadManagerService:
    """
    Central service that runs inside the GUI application.
    Manages both file downloads (DownloadEngine) and video downloads (VideoDownloader).
    """

    def __init__(self, config, loop: asyncio.AbstractEventLoop):
        self.config = config
        self.loop = loop
        self.engine = DownloadEngine(config)
        self.video_downloader = VideoDownloader(config)
        self.tasks: Dict[str, ServiceTaskWrapper] = {}
        self._raw_tasks: Dict[str, any] = {}
        
        # Start scheduler
        self.engine.start_scheduler(self.loop)

    def get_all_tasks(self) -> List[ServiceTaskWrapper]:
        """Return list of all tasks for UI listing."""
        # Synchronize engine tasks
        for tid, task in self.engine.tasks.items():
            if tid in self.tasks:
                wrapper = self.tasks[tid]
                wrapper.status = task.status.value
                wrapper.speed_bps = task.speed
                wrapper.eta_seconds = task.eta
                wrapper.downloaded_bytes = sum(s.downloaded for s in task.segments) if task.segments else task.downloaded
                wrapper.total_size = task.total_size
        return list(self.tasks.values())

    def get_task(self, task_id: str) -> Optional[ServiceTaskWrapper]:
        """Return a single task by ID."""
        return self.tasks.get(task_id)

    def add_task(
        self,
        url: str,
        save_path: str = None,
        filename: str = None,
        category: str = "other",
        segments: int = 16,
        is_video: bool = False,
        quality: str = "best",
        audio_only: bool = False,
        audio_codec: str = "mp3",
        audio_language: str = None,
        format_id: str = None,
        speed: float = None,
        subtitles: list = None,
        embed_subtitles: bool = None,
        save_subtitles_separate: bool = None,
        playlist: bool = False,
        username: str = None,
        password: str = None,
        referrer: str = None,
        auto_start: bool = True,
    ) -> str:
        """Add a download task from UI."""
        import uuid
        task_id = str(uuid.uuid4())

        # Determine if it's a video site (e.g. YouTube, Vimeo, Twitter, etc.)
        if is_video or is_video_site(url):
            is_video = True
            category = "audio" if audio_only else "video"

        out_dir = Path(save_path) if save_path else Path(self.config.get("default_download_dir", "~/Downloads")).expanduser()
        if out_dir.is_file() or out_dir.suffix:
            filename = out_dir.name
            out_dir = out_dir.parent
        out_dir.mkdir(parents=True, exist_ok=True)

        fname = filename or ("Processing video..." if is_video else "download")

        wrapper = ServiceTaskWrapper(
            task_id=task_id,
            filename=fname,
            save_path=str(out_dir / fname) if filename else str(out_dir),
            category=category,
            url=url,
            is_video=is_video,
            status="queued" if auto_start else "paused"
        )
        self.tasks[task_id] = wrapper

        if auto_start:
            if is_video:
                asyncio.run_coroutine_threadsafe(
                    self._start_video_download(
                        task_id, url, out_dir, format_id, quality, audio_only, audio_codec, audio_language,
                        subtitles, embed_subtitles, save_subtitles_separate, speed=speed
                    ),
                    self.loop
                )
            else:
                asyncio.run_coroutine_threadsafe(
                    self._start_file_download(task_id, url, out_dir, filename, segments, referrer),
                    self.loop
                )

        return task_id

    async def _start_file_download(self, wrapper_id: str, url: str, out_dir: Path, filename: str, segments: int, referrer: str):
        wrapper = self.tasks.get(wrapper_id)
        if not wrapper:
            return
        wrapper.status = "connecting"

        headers = {}
        if referrer:
            headers["Referer"] = referrer

        def on_progress(task: DownloadTask):
            if wrapper_id in self.tasks:
                w = self.tasks[wrapper_id]
                w.status = task.status.value
                w.speed_bps = task.speed
                w.eta_seconds = task.eta
                w.total_size = task.total_size
                w.downloaded_bytes = sum(s.downloaded for s in task.segments) if task.segments else task.downloaded
                w.filename = task.filename

        try:
            task = await self.engine.add_download(
                url=url,
                output_dir=out_dir,
                filename=filename,
                segments=segments,
                headers=headers,
                category=wrapper.category,
                on_progress=on_progress,
            )
            # Map wrapper to engine task id
            self._raw_tasks[wrapper_id] = task
            wrapper.filename = task.filename
            wrapper.total_size = task.total_size
            wrapper.save_path = str(task.save_path)
            await self.engine.start_download(task.id)
            await task.wait_complete()
            wrapper.status = task.status.value
            wrapper.save_path = str(task.save_path)
        except Exception as e:
            logger.error(f"Download failed for {url}: {e}", exc_info=True)
            wrapper.status = "error"

    async def _start_video_download(
        self,
        wrapper_id: str,
        url: str,
        out_dir: Path,
        format_id: str = None,
        quality: str = "best",
        audio_only: bool = False,
        audio_codec: str = "mp3",
        audio_language: str = None,
        subtitles: list = None,
        embed_subtitles: bool = None,
        save_subtitles_separate: bool = None,
        output_template: str = None,
        speed: float = None,
    ):
        wrapper = self.tasks.get(wrapper_id)
        if not wrapper:
            return
        wrapper.status = "connecting"

        def on_video_progress(d: dict):
            if wrapper_id not in self.tasks:
                return
            w = self.tasks[wrapper_id]
            st = d.get("status")
            if st == "downloading":
                w.status = "downloading"
                total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
                dl = d.get("downloaded_bytes", 0)
                speed = d.get("speed") or 0.0
                eta = d.get("eta")
                w.total_size = total
                w.downloaded_bytes = dl
                w.speed_bps = speed
                w.eta_seconds = eta
                fname = d.get("filename")
                if fname:
                    w.filename = Path(fname).name
            elif st == "finished":
                w.status = "merging"

        try:
            vid_quality = "audio-only" if audio_only else quality
            # Parse subtitle settings from config if not provided
            sub_langs = subtitles
            if sub_langs is None:
                sub_langs = self.config.get("video.subtitle_languages", ["tr", "en"]) if hasattr(self.config, "get") else ["tr", "en"]
            if embed_subtitles is None:
                embed_subtitles = self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else True
            if save_subtitles_separate is None:
                save_subtitles_separate = self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else True
            # Generate unique output template to avoid overwriting same video with different quality/language
            if output_template is None:
                parts = ["%(title)s"]
                if quality and quality != "best":
                    parts.append(quality)
                if audio_language:
                    parts.append(audio_language)
                elif audio_only:
                    parts.append(audio_codec)
                output_template = "_".join(parts) + ".%(ext)s"
            # Prefer / force TV-compatible H.264+AAC output when configured
            tv_compatible = True
            if hasattr(self.config, "get"):
                tv_compatible = bool(self.config.get("video.tv_compatible", True))
            # Resolve playback speed (1.0 = unchanged)
            speed_val = speed
            if speed_val is None:
                speed_val = 1.0
                if hasattr(self.config, "get"):
                    try:
                        speed_val = float(self.config.get("video.speed", 1.0) or 1.0)
                    except (TypeError, ValueError):
                        speed_val = 1.0
            if not (0.5 <= speed_val <= 2.0):
                speed_val = 1.0
            res = await self.video_downloader.download(
                url=url,
                output_dir=out_dir,
                quality=vid_quality,
                format_id=format_id,
                audio_only=audio_only,
                audio_codec=audio_codec,
                audio_language=audio_language,
                subtitles=sub_langs is not None and len(sub_langs) > 0,
                subtitle_langs=sub_langs,
                embed_subtitles=embed_subtitles,
                save_subtitles_separate=save_subtitles_separate,
                on_progress=on_video_progress,
                output_template=output_template,
                tv_compatible=tv_compatible,
                speed=speed_val,
            )
            wrapper.filename = res.output_path.name
            wrapper.save_path = str(res.output_path)
            wrapper.total_size = res.filesize
            wrapper.downloaded_bytes = res.filesize
            wrapper.status = "complete"
            wrapper.speed_bps = 0
            wrapper.eta_seconds = None
        except Exception as e:
            logger.error(f"Video download failed for {url}: {e}", exc_info=True)
            wrapper.status = "error"

    def pause_task(self, task_id: str):
        wrapper = self.tasks.get(task_id)
        if wrapper:
            wrapper.status = "paused"
            task = self._raw_tasks.get(task_id)
            if task and self.loop:
                asyncio.run_coroutine_threadsafe(self.engine.pause_download(task.id), self.loop)

    def resume_task(self, task_id: str):
        wrapper = self.tasks.get(task_id)
        if wrapper and wrapper.status == "paused":
            task = self._raw_tasks.get(task_id)
            if task and self.loop:
                asyncio.run_coroutine_threadsafe(self.engine.resume_download(task.id), self.loop)

    def remove_task(self, task_id: str):
        self.pause_task(task_id)
        self.tasks.pop(task_id, None)
        task = self._raw_tasks.pop(task_id, None)
        if task and self.loop:
            asyncio.run_coroutine_threadsafe(self.engine.cancel_download(task.id), self.loop)
