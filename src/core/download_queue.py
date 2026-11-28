"""
Download Queue Manager.

Manages queuing, prioritization, scheduling, and persistence of download tasks.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Callable, Dict, List, Optional

logger = logging.getLogger("fdm.queue")


class QueuePriority(Enum):
    HIGH   = 1
    NORMAL = 2
    LOW    = 3


class DownloadCategory(Enum):
    VIDEO      = "video"
    AUDIO      = "audio"
    DOCUMENT   = "document"
    COMPRESSED = "compressed"
    PROGRAM    = "program"
    OTHER      = "other"


EXTENSION_CATEGORY_MAP: Dict[str, DownloadCategory] = {
    **{ext: DownloadCategory.VIDEO for ext in
       [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".ts"]},
    **{ext: DownloadCategory.AUDIO for ext in
       [".mp3", ".aac", ".flac", ".wav", ".ogg", ".m4a", ".wma", ".opus"]},
    **{ext: DownloadCategory.DOCUMENT for ext in
       [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".epub"]},
    **{ext: DownloadCategory.COMPRESSED for ext in
       [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".zst"]},
    **{ext: DownloadCategory.PROGRAM for ext in
       [".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".appimage"]},
}


def categorize_by_extension(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return EXTENSION_CATEGORY_MAP.get(ext, DownloadCategory.OTHER).value


@dataclass
class QueueEntry:
    task_id: str
    url: str
    filename: str
    priority: int         = QueuePriority.NORMAL.value
    category: str         = DownloadCategory.OTHER.value
    scheduled_at: Optional[float] = None
    added_at: float       = field(default_factory=time.time)
    status: str           = "queued"


class DownloadQueue:
    """
    Manages a persistent queue of download tasks.
    Supports priorities, scheduling, and category filtering.
    """

    def __init__(self, config=None, persist_path: Path = None):
        self.config = config
        self.persist_path = persist_path or Path("config/queue.json")
        self._entries: List[QueueEntry] = []
        self._lock = asyncio.Lock()
        self._on_start: Optional[Callable]    = None
        self._on_complete: Optional[Callable] = None
        self._on_error: Optional[Callable]    = None
        self._on_progress: Optional[Callable] = None
        self.load()

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    async def add(
        self,
        task_id: str,
        url: str,
        filename: str,
        priority: QueuePriority = QueuePriority.NORMAL,
        category: str = None,
        scheduled_at: float = None,
    ) -> QueueEntry:
        entry = QueueEntry(
            task_id=task_id,
            url=url,
            filename=filename,
            priority=priority.value,
            category=category or categorize_by_extension(filename),
            scheduled_at=scheduled_at,
        )
        async with self._lock:
            self._entries.append(entry)
            self._sort()
            self.save()
        logger.info(f"Queued: {filename} (priority={priority.name})")
        return entry

    async def remove(self, task_id: str) -> bool:
        async with self._lock:
            before = len(self._entries)
            self._entries = [e for e in self._entries if e.task_id != task_id]
            if len(self._entries) < before:
                self.save()
                return True
        return False

    async def next_ready(self) -> Optional[QueueEntry]:
        """Get the next entry ready to download (not scheduled for the future)."""
        now = time.time()
        async with self._lock:
            for entry in self._entries:
                if entry.status == "queued":
                    if entry.scheduled_at is None or entry.scheduled_at <= now:
                        return entry
        return None

    async def mark_started(self, task_id: str):
        async with self._lock:
            for e in self._entries:
                if e.task_id == task_id:
                    e.status = "downloading"
                    self.save()
                    break

    async def mark_complete(self, task_id: str):
        async with self._lock:
            for e in self._entries:
                if e.task_id == task_id:
                    e.status = "complete"
                    self.save()
                    break
        if self._on_complete:
            self._on_complete(task_id)

    async def mark_error(self, task_id: str, error: str = ""):
        async with self._lock:
            for e in self._entries:
                if e.task_id == task_id:
                    e.status = "error"
                    self.save()
                    break
        if self._on_error:
            self._on_error(task_id, error)

    def get_all(self, category: str = None) -> List[QueueEntry]:
        if category:
            return [e for e in self._entries if e.category == category]
        return list(self._entries)

    def get_by_status(self, status: str) -> List[QueueEntry]:
        return [e for e in self._entries if e.status == status]

    # ------------------------------------------------------------------ #
    # Persistence                                                          #
    # ------------------------------------------------------------------ #

    def save(self):
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.persist_path, "w", encoding="utf-8") as f:
                json.dump([asdict(e) for e in self._entries], f, indent=2)
        except Exception as e:
            logger.warning(f"Queue save failed: {e}")

    def load(self):
        if not self.persist_path.exists():
            return
        try:
            with open(self.persist_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            self._entries = [QueueEntry(**d) for d in data]
            # Reset any "downloading" items to "queued" (crashed mid-download)
            for e in self._entries:
                if e.status == "downloading":
                    e.status = "queued"
            self._sort()
            logger.info(f"Queue loaded: {len(self._entries)} entries")
        except Exception as e:
            logger.warning(f"Queue load failed: {e}")

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _sort(self):
        self._entries.sort(key=lambda e: (e.priority, e.added_at))

    # ------------------------------------------------------------------ #
    # Event hooks                                                          #
    # ------------------------------------------------------------------ #

    def on_start(self, fn: Callable):    self._on_start    = fn
    def on_complete(self, fn: Callable): self._on_complete = fn
    def on_error(self, fn: Callable):    self._on_error    = fn
    def on_progress(self, fn: Callable): self._on_progress = fn
