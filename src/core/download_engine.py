"""
Download Engine - Multi-threaded segmented download engine.

This is the heart of FDM. It downloads files using HTTP Range requests,
splitting each file into multiple segments downloaded in parallel, then
merges them into the final file.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import random
import time
import uuid
from dataclasses import dataclass, field, asdict
from enum import Enum
from pathlib import Path
from typing import Callable, Dict, List, Optional, Awaitable, Any
from urllib.parse import urlparse, unquote

import aiohttp
import aiofiles

logger = logging.getLogger("fdm.engine")


# ---------------------------------------------------------------------------
# Smart Resume: State Persistence
# ---------------------------------------------------------------------------

@dataclass
class PersistedSegment:
    """Persisted state for a download segment."""
    index: int
    start: int
    end: int
    downloaded: int
    status: str
    error: Optional[str] = None
    retries: int = 0
    max_retries: int = 5

@dataclass
class PersistedTask:
    """Persisted state for a download task."""
    id: str
    url: str
    filename: str
    output_dir: str
    total_size: int
    downloaded: int
    supports_range: bool
    num_segments: int
    headers: Dict[str, str]
    cookies: Dict[str, str]
    proxy: Optional[str]
    category: str
    created_at: float
    started_at: Optional[float]
    completed_at: Optional[float]
    status: str
    error: Optional[str]
    segments: List[PersistedSegment]
    saved_at: float

    def to_dict(self) -> Dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict) -> 'PersistedTask':
        # Handle backwards compatibility
        segments = []
        for seg_data in data.get("segments", []):
            segments.append(PersistedSegment(**seg_data))
        data["segments"] = segments
        return cls(**data)


class StatePersistence:
    """Handles saving and loading download state for smart resume."""

    def __init__(self, state_dir: Path):
        self.state_dir = state_dir
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.state_file = self.state_dir / "download_state.json"
        self._lock = asyncio.Lock()

    async def save_state(self, tasks: Dict[str, DownloadTask]):
        """Save all incomplete tasks to disk."""
        async with self._lock:
            persisted_tasks = []
            for task in tasks.values():
                # Only persist tasks that are not complete/cancelled
                if task.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PAUSED,
                                   DownloadStatus.CONNECTING, DownloadStatus.QUEUED,
                                   DownloadStatus.MERGING, DownloadStatus.ERROR):
                    persisted_tasks.append(self._task_to_persisted(task))

            data = {
                "version": 1,
                "saved_at": time.time(),
                "tasks": [t.to_dict() for t in persisted_tasks]
            }

            # Write atomically
            temp_file = self.state_file.with_suffix(".tmp")
            async with aiofiles.open(temp_file, "w") as f:
                await f.write(json.dumps(data, indent=2))
            temp_file.replace(self.state_file)

    def _task_to_persisted(self, task: DownloadTask) -> PersistedTask:
        """Convert a DownloadTask to PersistedTask."""
        segments = []
        for seg in task.segments:
            segments.append(PersistedSegment(
                index=seg.index,
                start=seg.start,
                end=seg.end,
                downloaded=seg.downloaded,
                status=seg.status.value,
                error=seg.error,
                retries=seg.retries,
                max_retries=seg.max_retries,
            ))

        return PersistedTask(
            id=task.id,
            url=task.url,
            filename=task.filename,
            output_dir=str(task.output_dir),
            total_size=task.total_size,
            downloaded=task.downloaded,
            supports_range=task.supports_range,
            num_segments=task.num_segments,
            headers=task.headers,
            cookies=task.cookies,
            proxy=task.proxy,
            category=task.category,
            created_at=task.created_at,
            started_at=task.started_at,
            completed_at=task.completed_at,
            status=task.status.value,
            error=task.error,
            segments=segments,
            saved_at=time.time(),
        )

    async def load_state(self) -> List[PersistedTask]:
        """Load persisted tasks from disk."""
        async with self._lock:
            if not self.state_file.exists():
                return []

            try:
                async with aiofiles.open(self.state_file, "r") as f:
                    content = await f.read()
                data = json.loads(content)

                tasks = []
                for task_data in data.get("tasks", []):
                    try:
                        tasks.append(PersistedTask.from_dict(task_data))
                    except Exception as e:
                        logger.warning(f"Failed to load persisted task: {e}")
                        continue

                logger.info(f"Loaded {len(tasks)} persisted tasks from {self.state_file}")
                return tasks

            except Exception as e:
                logger.error(f"Failed to load download state: {e}")
                return []

    async def clear_state(self, task_id: str = None):
        """Clear persisted state for a task or all tasks."""
        async with self._lock:
            if not self.state_file.exists():
                return

            if task_id is None:
                # Clear all
                self.state_file.unlink(missing_ok=True)
                return

            # Clear specific task
            try:
                async with aiofiles.open(self.state_file, "r") as f:
                    content = await f.read()
                data = json.loads(content)
                data["tasks"] = [t for t in data.get("tasks", []) if t.get("id") != task_id]
                temp_file = self.state_file.with_suffix(".tmp")
                async with aiofiles.open(temp_file, "w") as f:
                    await f.write(json.dumps(data, indent=2))
                temp_file.replace(self.state_file)
            except Exception as e:
                logger.error(f"Failed to clear state for {task_id}: {e}")


async def verify_partial_file(segment: DownloadSegment, expected_size: int = None) -> bool:
    """Verify a partial file's integrity before resuming.
    
    Checks:
    - File exists
    - File size matches expected downloaded bytes
    - File is readable
    """
    if not segment.temp_path or not segment.temp_path.exists():
        return False

    try:
        actual_size = segment.temp_path.stat().st_size
        if expected_size is not None and actual_size != expected_size:
            logger.warning(f"Segment {segment.index}: size mismatch "
                          f"(expected {expected_size}, got {actual_size})")
            return False

        # Quick readability check
        async with aiofiles.open(segment.temp_path, "rb") as f:
            await f.read(1)

        return True
    except Exception as e:
        logger.warning(f"Segment {segment.index} verification failed: {e}")
        return False


async def cleanup_stale_partials(state_dir: Path, max_age_days: int = 7):
    """Remove partial files older than max_age_days."""
    if not state_dir.exists():
        return

    max_age_seconds = max_age_days * 24 * 60 * 60
    now = time.time()
    removed = 0

    try:
        for item in state_dir.glob(".*.part*"):
            try:
                if now - item.stat().st_mtime > max_age_seconds:
                    item.unlink()
                    removed += 1
            except Exception:
                pass
    except Exception as e:
        logger.error(f"Cleanup failed: {e}")

    if removed:
        logger.info(f"Cleaned up {removed} stale partial files")


def smart_sleep(attempt: int, base_delay: float = 2.0, max_delay: float = 30.0) -> float:
    """Calculate sleep time with exponential backoff and jitter.
    
    Args:
        attempt: Current attempt number (0-indexed)
        base_delay: Base delay in seconds
        max_delay: Maximum delay cap in seconds
    
    Returns:
        Sleep time in seconds
    """
    # Exponential backoff: base * 2^attempt
    delay = base_delay * (2 ** attempt)
    # Add jitter (±25%)
    delay = delay * (0.75 + random.random() * 0.5)
    return min(delay, max_delay)


class Scheduler:
    """Manages scheduled download windows with optional speed limiting."""
    
    def __init__(self, config=None):
        self.config = config
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._paused_by_scheduler = False
        self._speed_limiter: Optional['SpeedLimiter'] = None
        self._scheduler_speed_limiter: Optional['SpeedLimiter'] = None
        self._callbacks: List[Callable] = []
    
    def set_speed_limiter(self, limiter: 'SpeedLimiter'):
        """Set the global speed limiter to control during active hours."""
        self._speed_limiter = limiter
    
    def add_callback(self, callback: Callable):
        """Add a callback to be called when scheduler state changes."""
        self._callbacks.append(callback)
    
    def _get_config(self) -> dict:
        """Get scheduler config with defaults."""
        if not self.config:
            return {
                "enabled": False,
                "start_time": "02:00",
                "stop_time": "06:00",
                "days_of_week": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                "limit_speed_during_active": False,
                "active_speed_limit_bytes_per_sec": 512_000,
            }
        return {
            "enabled": self.config.get("scheduler.enabled", False),
            "start_time": self.config.get("scheduler.start_time", "02:00"),
            "stop_time": self.config.get("scheduler.stop_time", "06:00"),
            "days_of_week": self.config.get("scheduler.days_of_week", ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]),
            "limit_speed_during_active": self.config.get("scheduler.limit_speed_during_active", False),
            "active_speed_limit_bytes_per_sec": self.config.get("scheduler.active_speed_limit_bytes_per_sec", 512_000),
        }
    
    def _is_active_now(self) -> bool:
        """Check if current time is within active hours."""
        import datetime
        cfg = self._get_config()
        
        if not cfg["enabled"]:
            return True  # If disabled, always "active" (no restrictions)
        
        now = datetime.datetime.now()
        current_day = now.strftime("%a")  # Mon, Tue, etc.
        
        if current_day not in cfg["days_of_week"]:
            return False
        
        try:
            start_h, start_m = map(int, cfg["start_time"].split(":"))
            stop_h, stop_m = map(int, cfg["stop_time"].split(":"))
        except (ValueError, AttributeError):
            return True
        
        current_minutes = now.hour * 60 + now.minute
        start_minutes = start_h * 60 + start_m
        stop_minutes = stop_h * 60 + stop_m
        
        if start_minutes <= stop_minutes:
            # Same day window (e.g., 02:00 - 06:00)
            return start_minutes <= current_minutes < stop_minutes
        else:
            # Overnight window (e.g., 22:00 - 06:00)
            return current_minutes >= start_minutes or current_minutes < stop_minutes
    
    def _should_limit_speed(self) -> bool:
        """Check if speed should be limited right now."""
        cfg = self._get_config()
        return cfg["limit_speed_during_active"] and self._is_active_now()
    
    def get_active_speed_limit(self) -> int:
        """Get the speed limit for active hours."""
        cfg = self._get_config()
        return cfg["active_speed_limit_bytes_per_sec"]
    
    async def _run(self):
        """Main scheduler loop - checks every 30 seconds."""
        while self._running:
            try:
                await self._check_and_update()
            except Exception as e:
                logger.error(f"Scheduler error: {e}")
            await asyncio.sleep(30)
    
    async def _check_and_update(self):
        """Check if state should change and update accordingly."""
        is_active = self._is_active_now()
        should_limit = self._should_limit_speed()
        active_limit = self.get_active_speed_limit()
        
        # Handle pause/resume based on active hours
        if not is_active and not self._paused_by_scheduler:
            # Outside active hours - pause all downloads
            await self._pause_all_downloads()
            self._paused_by_scheduler = True
            logger.info("Scheduler: Paused downloads (outside active hours)")
            for cb in self._callbacks:
                try:
                    cb(False)  # False = paused
                except Exception:
                    pass
        
        elif is_active and self._paused_by_scheduler:
            # Entered active hours - resume all downloads
            await self._resume_all_downloads()
            self._paused_by_scheduler = False
            logger.info("Scheduler: Resumed downloads (active hours started)")
            for cb in self._callbacks:
                try:
                    cb(True)  # True = resumed
                except Exception:
                    pass
        
        # Handle speed limiting during active hours
        if should_limit:
            if self._scheduler_speed_limiter is None:
                self._scheduler_speed_limiter = SpeedLimiter(active_limit)
                if self._speed_limiter:
                    # Replace the global limiter with scheduler's limiter
                    pass  # We'll manage this differently
            else:
                self._scheduler_speed_limiter.set_limit(active_limit)
        else:
            if self._scheduler_speed_limiter is not None:
                self._scheduler_speed_limiter = None
    
    async def _pause_all_downloads(self):
        """Pause all active downloads. To be implemented by DownloadEngine."""
        pass
    
    async def _resume_all_downloads(self):
        """Resume all paused downloads. To be implemented by DownloadEngine."""
        pass
    
    def start(self, loop: asyncio.AbstractEventLoop = None):
        """Start the scheduler background task."""
        if self._running:
            return
        self._running = True
        if loop is None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = asyncio.get_event_loop()
        self._task = loop.create_task(self._run())
        logger.info("Scheduler started")
    
    async def stop(self):
        """Stop the scheduler."""
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        logger.info("Scheduler stopped")
    
    def update_config(self):
        """Call when config changes to update internal state."""
        # The next _check_and_update will pick up new config
        pass
    
    @property
    def is_paused_by_scheduler(self) -> bool:
        return self._paused_by_scheduler
    
    @property
    def is_active_now(self) -> bool:
        return self._is_active_now()
    
    @property
    def is_speed_limited_now(self) -> bool:
        return self._should_limit_speed()


class SpeedLimiter:
    """Global leaky-bucket style speed limiter shared across all downloads.
    
    Tracks the ideal download progress based on the rate limit and sleeps
    if actual progress gets ahead of the ideal schedule. Provides strict
    average rate limiting.
    """
    
    def __init__(self, max_bytes_per_sec: int = 0):
        self._max_bytes_per_sec = max_bytes_per_sec
        self._total_bytes = 0
        self._start_time: float | None = None
        self._lock = asyncio.Lock()
    
    def set_limit(self, max_bytes_per_sec: int):
        self._max_bytes_per_sec = max_bytes_per_sec
        # Reset on limit change
        self._total_bytes = 0
        self._start_time = None
    
    async def acquire(self, num_bytes: int):
        """Wait if necessary to stay within the rate limit."""
        if self._max_bytes_per_sec <= 0:
            return
        
        async with self._lock:
            now = time.monotonic()
            
            if self._start_time is None:
                self._start_time = now
            
            self._total_bytes += num_bytes
            
            # Ideal time to have downloaded this many bytes at the limit rate
            ideal_elapsed = self._total_bytes / self._max_bytes_per_sec
            actual_elapsed = now - self._start_time
            
            if actual_elapsed < ideal_elapsed:
                # We're ahead of schedule, need to wait
                wait_time = ideal_elapsed - actual_elapsed
            else:
                wait_time = 0
        
        # Wait outside the lock
        if wait_time > 0:
            await asyncio.sleep(wait_time)


class DownloadStatus(Enum):
    PENDING    = "pending"
    QUEUED     = "queued"
    CONNECTING = "connecting"
    DOWNLOADING= "downloading"
    PAUSED     = "paused"
    MERGING    = "merging"
    COMPLETE   = "complete"
    ERROR      = "error"
    CANCELLED  = "cancelled"


@dataclass
class DownloadSegment:
    """Represents a single chunk/segment of a file being downloaded."""
    index: int
    start: int
    end: int
    downloaded: int = 0
    temp_path: Optional[Path] = None
    status: DownloadStatus = DownloadStatus.PENDING
    error: Optional[str] = None
    speed: float = 0.0        # bytes/sec
    retries: int = 0
    max_retries: int = 5

    @property
    def size(self) -> int:
        return self.end - self.start + 1

    @property
    def progress(self) -> float:
        if self.size == 0:
            return 100.0
        return min(100.0, (self.downloaded / self.size) * 100.0)

    @property
    def is_complete(self) -> bool:
        return self.downloaded >= self.size


@dataclass
class DownloadTask:
    """Represents a full download job with all its metadata."""
    id: str                   = field(default_factory=lambda: str(uuid.uuid4()))
    url: str                  = ""
    filename: str             = ""
    output_dir: Path          = Path("downloads")
    total_size: int           = 0
    downloaded: int           = 0
    segments: List[DownloadSegment] = field(default_factory=list)
    status: DownloadStatus    = DownloadStatus.PENDING
    supports_range: bool      = False
    num_segments: int         = 16
    headers: Dict[str, str]   = field(default_factory=dict)
    cookies: Dict[str, str]   = field(default_factory=dict)
    proxy: Optional[str]      = None
    created_at: float         = field(default_factory=time.time)
    started_at: Optional[float]   = None
    completed_at: Optional[float] = None
    error: Optional[str]      = None
    speed: float              = 0.0
    eta: Optional[int]        = None
    category: str             = "other"
    _complete_event: asyncio.Event = field(default_factory=asyncio.Event)
    _on_progress: Optional[Callable] = None

    @property
    def progress(self) -> float:
        if self.total_size == 0:
            return 0.0
        total_dl = sum(s.downloaded for s in self.segments) if self.segments else self.downloaded
        return min(100.0, (total_dl / self.total_size) * 100.0)

    @property
    def output_path(self) -> Path:
        return self.output_dir / self.filename

    async def wait_complete(self):
        """Wait until the download is finished (complete, error, or cancelled)."""
        await self._complete_event.wait()


class DownloadEngine:
    """
    Main download engine. Manages multiple concurrent DownloadTasks.
    Each task is split into segments downloaded in parallel using aiohttp.
    """

    def __init__(self, config=None):
        self.config = config
        self.tasks: Dict[str, DownloadTask] = {}
        self.active_tasks: Dict[str, asyncio.Task] = {}
        self._session: Optional[aiohttp.ClientSession] = None
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._running = False
        self.logger = logging.getLogger("fdm.engine")
        
        # Global speed limiter shared across all downloads
        speed_limit = self._get_speed_limit()
        self._speed_limiter = SpeedLimiter(speed_limit)
        
        # Scheduler for timed downloads
        self._scheduler = Scheduler(config)
        self._scheduler.set_speed_limiter(self._speed_limiter)
        self._scheduler.add_callback(self._on_scheduler_state_change)
        # Override scheduler's pause/resume methods
        self._scheduler._pause_all_downloads = self._pause_all_downloads
        self._scheduler._resume_all_downloads = self._resume_all_downloads
        
        # Smart Resume: State persistence
        self._state_persistence: Optional[StatePersistence] = None
        self._auto_save_task: Optional[asyncio.Task] = None
        self._smart_resume_enabled = self._get_smart_resume_config().get("enabled", True)
        
    def _get_smart_resume_config(self) -> dict:
        """Get smart resume config with defaults."""
        if not self.config:
            return {}
        return self.config.get("smart_resume", {
            "enabled": True,
            "auto_save_interval_seconds": 10,
            "verify_integrity": True,
            "auto_resume_on_startup": True,
            "cleanup_stale_partials": True,
            "max_partial_age_days": 7,
            "retry_base_delay_seconds": 2.0,
            "max_retries_per_segment": 5,
        })

    def _get_smart_resume_interval(self) -> int:
        return self._get_smart_resume_config().get("auto_save_interval_seconds", 10)

    def _get_retry_base_delay(self) -> float:
        return self._get_smart_resume_config().get("retry_base_delay_seconds", 2.0)

    def _get_max_retries(self) -> int:
        return self._get_smart_resume_config().get("max_retries_per_segment", 5)

    def _get_max_concurrent(self) -> int:
        return self.config.get("max_concurrent_downloads", 8) if self.config else 8

    def _get_max_segments(self) -> int:
        return self.config.get("max_segments_per_download", 16) if self.config else 16

    def _get_timeout(self) -> int:
        return self.config.get("timeout_seconds", 30) if self.config else 30

    def _get_retry_count(self) -> int:
        return self.config.get("retry_count", 5) if self.config else 5

    def _get_speed_limit(self) -> int:
        """Get global speed limit in bytes/sec. Returns 0 if disabled."""
        if not self.config:
            return 0
        enabled = self.config.get("downloads.speed_limit_enabled", False)
        if not enabled:
            return 0
        return self.config.get("downloads.speed_limit_bytes_per_sec", 0)
    
    def update_speed_limit(self):
        """Update the speed limiter with current config value."""
        limit = self._get_speed_limit()
        self._speed_limiter.set_limit(limit)
    
    def update_scheduler(self):
        """Update scheduler with current config."""
        self._scheduler.update_config()
    
    def start_scheduler(self, loop: asyncio.AbstractEventLoop = None):
        """Start the scheduler."""
        self._scheduler.start(loop)
    
    async def stop_scheduler(self):
        """Stop the scheduler."""
        await self._scheduler.stop()
    
    def _on_scheduler_state_change(self, is_active: bool):
        """Called when scheduler state changes (active/inactive)."""
        self.logger.info(f"Scheduler state changed: active={is_active}")
    
    def _get_active_speed_limiter(self) -> 'SpeedLimiter':
        """Get the currently active speed limiter (scheduler or global)."""
        if self._scheduler.is_speed_limited_now and self._scheduler._scheduler_speed_limiter:
            return self._scheduler._scheduler_speed_limiter
        return self._speed_limiter
    
    async def _pause_all_downloads(self):
        """Pause all active downloads for scheduler."""
        for task_id, task in self.tasks.items():
            if task.status == DownloadStatus.DOWNLOADING:
                await self.pause_download(task_id)
                # Mark as paused by scheduler
                task._paused_by_scheduler = True
        self.logger.info("All downloads paused by scheduler")
    
    async def _resume_all_downloads(self):
        """Resume all downloads paused by scheduler."""
        for task_id, task in self.tasks.items():
            if getattr(task, '_paused_by_scheduler', False):
                task._paused_by_scheduler = False
                await self.resume_download(task_id)
        self.logger.info("All downloads resumed by scheduler")

    # ------------------------------------------------------------------
    # Smart Resume: State Persistence & Auto-Resume
    # ------------------------------------------------------------------

    async def init_smart_resume(self, state_dir: Path = None):
        """Initialize smart resume: load persisted state and start auto-save."""
        if not self._smart_resume_enabled:
            return

        # Default state directory
        if state_dir is None:
            state_dir = Path.home() / "AppData" / "Local" / "FreeDownloadManager" / "state"

        self._state_persistence = StatePersistence(state_dir)

        # Load persisted tasks
        if self._get_smart_resume_config().get("auto_resume_on_startup", True):
            await self._load_and_resume_tasks()

        # Cleanup stale partial files
        if self._get_smart_resume_config().get("cleanup_stale_partials", True):
            max_age = self._get_smart_resume_config().get("max_partial_age_days", 7)
            await cleanup_stale_partials(state_dir, max_age)

        # Start auto-save task
        interval = self._get_smart_resume_interval()
        self._auto_save_task = asyncio.create_task(self._auto_save_loop(interval))
        self.logger.info(f"Smart Resume initialized (auto-save every {interval}s)")

    async def _load_and_resume_tasks(self):
        """Load persisted tasks and resume incomplete ones."""
        if not self._state_persistence:
            return

        persisted_tasks = await self._state_persistence.load_state()
        resumed_count = 0

        for p_task in persisted_tasks:
            try:
                # Reconstruct DownloadTask from persisted state
                task = await self._restore_task(p_task)
                if task:
                    self.tasks[task.id] = task
                    # Resume if it was downloading or paused
                    if task.status in (DownloadStatus.DOWNLOADING, DownloadStatus.PAUSED,
                                       DownloadStatus.CONNECTING, DownloadStatus.QUEUED,
                                       DownloadStatus.ERROR):
                        task._complete_event.clear()
                        await self.start_download(task.id)
                        resumed_count += 1
            except Exception as e:
                self.logger.error(f"Failed to restore task {p_task.id}: {e}")

        if resumed_count:
            self.logger.info(f"Auto-resumed {resumed_count} downloads from persisted state")

    async def _restore_task(self, p_task: PersistedTask) -> Optional[DownloadTask]:
        """Restore a DownloadTask from persisted state."""
        # Verify output directory exists
        output_dir = Path(p_task.output_dir)
        if not output_dir.exists():
            output_dir.mkdir(parents=True, exist_ok=True)

        # Verify partial files exist and are valid
        if self._get_smart_resume_config().get("verify_integrity", True):
            valid_segments = 0
            for p_seg in p_task.segments:
                temp_path = output_dir / f".{p_task.filename}.part{p_seg.index}"
                if temp_path.exists():
                    # Create a temporary segment to verify
                    seg = DownloadSegment(
                        index=p_seg.index,
                        start=p_seg.start,
                        end=p_seg.end,
                        temp_path=temp_path,
                    )
                    if await verify_partial_file(seg, p_seg.downloaded):
                        valid_segments += 1
                    else:
                        # Remove corrupted partial file
                        temp_path.unlink(missing_ok=True)
                        p_seg.downloaded = 0
                        p_seg.status = DownloadStatus.PENDING.value
                else:
                    p_seg.downloaded = 0
                    p_seg.status = DownloadStatus.PENDING.value

            if valid_segments == 0 and p_task.total_size > 0:
                self.logger.warning(f"No valid partial files for {p_task.filename}, restarting download")

        # Create DownloadTask
        task = DownloadTask(
            id=p_task.id,
            url=p_task.url,
            filename=p_task.filename,
            output_dir=output_dir,
            total_size=p_task.total_size,
            downloaded=sum(s.downloaded for s in p_task.segments),
            supports_range=p_task.supports_range,
            num_segments=p_task.num_segments,
            headers=p_task.headers,
            cookies=p_task.cookies,
            proxy=p_task.proxy,
            category=p_task.category,
            created_at=p_task.created_at,
            started_at=p_task.started_at,
            completed_at=p_task.completed_at,
            status=DownloadStatus(p_task.status),
            error=p_task.error,
        )

        # Restore segments
        task.segments = []
        for p_seg in p_task.segments:
            temp_path = output_dir / f".{p_task.filename}.part{p_seg.index}"
            seg = DownloadSegment(
                index=p_seg.index,
                start=p_seg.start,
                end=p_seg.end,
                downloaded=p_seg.downloaded,
                temp_path=temp_path,
                status=DownloadStatus(p_seg.status),
                error=p_seg.error,
                retries=p_seg.retries,
                max_retries=p_seg.max_retries,
            )
            task.segments.append(seg)

        return task

    async def _auto_save_loop(self, interval: int):
        """Periodically save download state."""
        while self._running:
            try:
                await asyncio.sleep(interval)
                if self._state_persistence:
                    await self._state_persistence.save_state(self.tasks)
            except asyncio.CancelledError:
                break
            except Exception as e:
                self.logger.error(f"Auto-save failed: {e}")

    async def shutdown(self):
        """Shutdown the engine, saving state and closing connections."""
        # Save final state
        if self._state_persistence:
            await self._state_persistence.save_state(self.tasks)

        # Stop auto-save
        if self._auto_save_task and not self._auto_save_task.done():
            self._auto_save_task.cancel()
            try:
                await self._auto_save_task
            except asyncio.CancelledError:
                pass

        # Pause all downloads
        for task_id in list(self.active_tasks.keys()):
            await self.pause_download(task_id)

        # Close session
        if self._session and not self._session.closed:
            await self._session.close()
        self.logger.info("DownloadEngine shut down")

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            timeout = aiohttp.ClientTimeout(
                total=None, connect=self._get_timeout(), sock_read=60
            )
            connector = aiohttp.TCPConnector(limit=200, limit_per_host=16, ssl=False)
            self._session = aiohttp.ClientSession(
                timeout=timeout,
                connector=connector,
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/120.0.0.0 Safari/537.36"
                    )
                },
            )
        return self._session

    async def probe_url(self, url: str, headers: Dict[str, str] = None) -> Dict:
        """
        Probe a URL to get file info (size, range support, filename, MIME type).
        Sends HEAD first; falls back to GET if HEAD is not supported.
        """
        import re
        session = await self._get_session()
        req_headers = headers or {}
        info = {
            "url": url,
            "size": 0,
            "supports_range": False,
            "filename": self._filename_from_url(url),
            "mime_type": "",
            "final_url": url,
        }

        for method in ("HEAD", "GET"):
            try:
                async with session.request(
                    method, url, headers=req_headers, allow_redirects=True
                ) as resp:
                    info["final_url"] = str(resp.url)
                    info["mime_type"] = resp.headers.get("Content-Type", "")
                    cl = resp.headers.get("Content-Length")
                    if cl:
                        info["size"] = int(cl)
                    info["supports_range"] = (
                        resp.headers.get("Accept-Ranges", "").lower() == "bytes"
                    )
                    cd = resp.headers.get("Content-Disposition", "")
                    if "filename" in cd:
                        m = re.search(
                            r'filename[^;=\n]*=(?:([\"\'])([^"\'\\]*)\\1|([^\s;]+))', cd
                        )
                        if m:
                            info["filename"] = unquote(m.group(2) or m.group(3) or info["filename"])
                break
            except Exception as e:
                self.logger.warning(f"Probe {method} failed for {url}: {e}")
                continue

        return info

    def _filename_from_url(self, url: str) -> str:
        path = urlparse(url).path
        name = unquote(os.path.basename(path))
        return name or "download"

    def _make_segments(self, task: DownloadTask) -> List[DownloadSegment]:
        """Split the file into segments for parallel downloading."""
        if not task.supports_range or task.total_size == 0:
            task.num_segments = 1
            return [DownloadSegment(
                index=0,
                start=0,
                end=task.total_size - 1 if task.total_size > 0 else 0,
                temp_path=task.output_dir / f".{task.filename}.part0",
            )]

        # Minimum segment size: 512 KB
        min_seg = 512 * 1024
        n = min(task.num_segments, task.total_size // min_seg or 1)
        n = max(1, min(n, 32))
        task.num_segments = n

        segment_size = task.total_size // n
        segments = []
        for i in range(n):
            start = i * segment_size
            end = (start + segment_size - 1) if i < n - 1 else task.total_size - 1
            segments.append(DownloadSegment(
                index=i,
                start=start,
                end=end,
                temp_path=task.output_dir / f".{task.filename}.part{i}",
            ))
        return segments

    async def add_download(
        self,
        url: str,
        output_dir: str | Path = None,
        filename: str = None,
        segments: int = None,
        headers: Dict[str, str] = None,
        cookies: Dict[str, str] = None,
        proxy: str = None,
        category: str = "other",
        on_progress: Callable = None,
    ) -> DownloadTask:
        """Add a new download task. Returns a DownloadTask object."""
        output_dir = Path(output_dir or "downloads")
        output_dir.mkdir(parents=True, exist_ok=True)

        info = await self.probe_url(url, headers)
        final_url = info["final_url"]
        fname = filename or info["filename"]

        # Ensure unique filename
        output_path = output_dir / fname
        counter = 1
        stem = Path(fname).stem
        suffix = Path(fname).suffix
        while output_path.exists():
            fname = f"{stem} ({counter}){suffix}"
            output_path = output_dir / fname
            counter += 1

        task = DownloadTask(
            url=final_url,
            filename=fname,
            output_dir=output_dir,
            total_size=info["size"],
            supports_range=info["supports_range"],
            num_segments=segments or self._get_max_segments(),
            headers=headers or {},
            cookies=cookies or {},
            proxy=proxy,
            category=category,
            _on_progress=on_progress,
        )
        task.segments = self._make_segments(task)
        # Set max_retries from smart resume config
        for seg in task.segments:
            seg.max_retries = self._get_max_retries()
        self.tasks[task.id] = task
        self.logger.info(
            f"Added download: {fname} ({info['size']} bytes, {task.num_segments} segments)"
        )
        return task

    async def start_download(self, task_id: str):
        """Start downloading a task."""
        task = self.tasks.get(task_id)
        if not task:
            raise ValueError(f"Task {task_id} not found")
        if task.status in (DownloadStatus.DOWNLOADING, DownloadStatus.COMPLETE):
            return

        if self._semaphore is None:
            self._semaphore = asyncio.Semaphore(self._get_max_concurrent())

        t = asyncio.create_task(self._run_download(task))
        self.active_tasks[task_id] = t

    async def _run_download(self, task: DownloadTask):
        """Execute the full download lifecycle for a task."""
        async with self._semaphore:
            task.status = DownloadStatus.CONNECTING
            task.started_at = time.time()

            try:
                task.status = DownloadStatus.DOWNLOADING
                await asyncio.gather(*[
                    self._download_segment(task, seg) for seg in task.segments
                ])

                task.status = DownloadStatus.MERGING
                await self._merge_segments(task)

                task.status = DownloadStatus.COMPLETE
                task.completed_at = time.time()
                self.logger.info(f"Download complete: {task.filename}")

            except asyncio.CancelledError:
                task.status = DownloadStatus.CANCELLED
            except Exception as e:
                task.status = DownloadStatus.ERROR
                task.error = str(e)
                self.logger.error(f"Download failed: {task.filename}: {e}", exc_info=True)
            finally:
                task._complete_event.set()
                self._notify_progress(task)

    async def _download_segment(self, task: DownloadTask, seg: DownloadSegment):
        """Download a single segment with retry + resume logic."""
        session = await self._get_session()

        # Use smart resume retry config
        max_retries = self._get_max_retries()
        base_delay = self._get_retry_base_delay()

        for attempt in range(max_retries):
            try:
                seg.status = DownloadStatus.DOWNLOADING
                headers = dict(task.headers)

                if task.supports_range:
                    already = (
                        seg.temp_path.stat().st_size
                        if seg.temp_path and seg.temp_path.exists()
                        else 0
                    )
                    seg.downloaded = already
                    if seg.is_complete:
                        seg.status = DownloadStatus.COMPLETE
                        return
                    headers["Range"] = f"bytes={seg.start + already}-{seg.end}"

                async with session.get(task.url, headers=headers) as resp:
                    if resp.status not in (200, 206):
                        raise RuntimeError(f"HTTP {resp.status}: {resp.reason}")

                    mode = "ab" if task.supports_range else "wb"
                    async with aiofiles.open(seg.temp_path, mode) as f:
                        chunk_size = 65536
                        last_time = time.monotonic()
                        last_bytes = seg.downloaded

                        async for chunk in resp.content.iter_chunked(chunk_size):
                            await f.write(chunk)
                            seg.downloaded += len(chunk)
                            
                            # Apply speed limiting (global or scheduler)
                            limiter = self._get_active_speed_limiter()
                            await limiter.acquire(len(chunk))

                            now = time.monotonic()
                            elapsed = now - last_time
                            if elapsed >= 0.5:
                                seg.speed = (seg.downloaded - last_bytes) / elapsed
                                last_time = now
                                last_bytes = seg.downloaded
                                self._update_task_speed(task)
                                self._notify_progress(task)

                seg.status = DownloadStatus.COMPLETE
                return

            except asyncio.CancelledError:
                raise
            except Exception as e:
                seg.error = str(e)
                seg.retries = attempt + 1
                self.logger.warning(
                    f"Segment {seg.index} attempt {attempt + 1} failed: {e}"
                )
                if attempt < max_retries - 1:
                    # Smart retry with exponential backoff and jitter
                    delay = smart_sleep(attempt, base_delay=base_delay)
                    self.logger.info(f"Segment {seg.index}: retrying in {delay:.1f}s (attempt {attempt + 2}/{max_retries})")
                    await asyncio.sleep(delay)

        seg.status = DownloadStatus.ERROR
        raise RuntimeError(
            f"Segment {seg.index} failed after {max_retries} attempts"
        )

    def _update_task_speed(self, task: DownloadTask):
        task.speed = sum(s.speed for s in task.segments)
        remaining = task.total_size - sum(s.downloaded for s in task.segments)
        task.eta = int(remaining / task.speed) if task.speed > 0 else None

    def _notify_progress(self, task: DownloadTask):
        if task._on_progress:
            try:
                task._on_progress(task)
            except Exception:
                pass

    async def _merge_segments(self, task: DownloadTask):
        """Stream-merge all segment temp files into the final output file."""
        self.logger.info(
            f"Merging {len(task.segments)} segments → {task.filename}"
        )
        output_path = task.output_path

        async with aiofiles.open(output_path, "wb") as out:
            for seg in sorted(task.segments, key=lambda s: s.index):
                if not seg.temp_path or not seg.temp_path.exists():
                    raise RuntimeError(
                        f"Segment {seg.index} temp file missing"
                    )
                async with aiofiles.open(seg.temp_path, "rb") as inp:
                    while True:
                        chunk = await inp.read(65536)
                        if not chunk:
                            break
                        await out.write(chunk)
                seg.temp_path.unlink(missing_ok=True)

        self.logger.info(f"Merge complete: {output_path}")

    async def pause_download(self, task_id: str):
        t = self.active_tasks.get(task_id)
        task = self.tasks.get(task_id)
        if t and not t.done():
            t.cancel()
            if task:
                task.status = DownloadStatus.PAUSED

    async def resume_download(self, task_id: str):
        task = self.tasks.get(task_id)
        if task and task.status == DownloadStatus.PAUSED:
            task._complete_event.clear()
            await self.start_download(task_id)

    async def cancel_download(self, task_id: str):
        await self.pause_download(task_id)
        task = self.tasks.get(task_id)
        if task:
            task.status = DownloadStatus.CANCELLED
            for seg in task.segments:
                if seg.temp_path and seg.temp_path.exists():
                    seg.temp_path.unlink(missing_ok=True)
            # Clear persisted state
            if self._state_persistence:
                await self._state_persistence.clear_state(task_id)

    async def shutdown(self):
        for task_id in list(self.active_tasks.keys()):
            await self.pause_download(task_id)
        if self._session and not self._session.closed:
            await self._session.close()
        self.logger.info("DownloadEngine shut down")
