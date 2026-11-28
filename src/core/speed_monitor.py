"""
Speed Monitor.

Tracks download speeds, averages, ETA, and history for graphing.
Thread-safe for use with Tkinter/Qt UI threads.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, Deque, List, Optional, Tuple


@dataclass
class SpeedSample:
    timestamp: float
    bytes_transferred: int


class SpeedMonitor:
    """
    Real-time speed monitor for a single download task.
    Maintains a sliding window of samples for accurate speed calculation.
    """

    WINDOW_SECONDS  = 5   # Sliding window for current speed
    HISTORY_SECONDS = 60  # Seconds of history to keep for graph

    def __init__(self, task_id: str, file_size: int = 0):
        self.task_id    = task_id
        self._file_size = file_size
        self._lock      = threading.Lock()
        self._samples:  Deque[SpeedSample]   = deque()
        self._history:  Deque[Tuple[float, float]] = deque()  # (ts, speed)
        self._start_time = time.monotonic()
        self._total_bytes = 0
        self._segment_speeds: Dict[int, float] = {}

    # ------------------------------------------------------------------ #
    # Recording                                                            #
    # ------------------------------------------------------------------ #

    def set_file_size(self, size: int):
        with self._lock:
            self._file_size = size

    def record(self, bytes_downloaded: int):
        """Record cumulative bytes downloaded so far."""
        now = time.monotonic()
        with self._lock:
            self._total_bytes = bytes_downloaded
            self._samples.append(SpeedSample(now, bytes_downloaded))
            # Prune old window samples
            cutoff = now - self.WINDOW_SECONDS
            while self._samples and self._samples[0].timestamp < cutoff:
                self._samples.popleft()
            # Append to history
            speed = self._calc_current_speed()
            self._history.append((now, speed))
            cutoff_hist = now - self.HISTORY_SECONDS
            while self._history and self._history[0][0] < cutoff_hist:
                self._history.popleft()

    def record_segment(self, index: int, speed: float):
        """Record the current speed for a specific segment."""
        with self._lock:
            self._segment_speeds[index] = speed

    # ------------------------------------------------------------------ #
    # Properties                                                           #
    # ------------------------------------------------------------------ #

    def _calc_current_speed(self) -> float:
        """Internal — must be called with lock held."""
        if len(self._samples) < 2:
            return 0.0
        oldest, newest = self._samples[0], self._samples[-1]
        elapsed = newest.timestamp - oldest.timestamp
        if elapsed <= 0:
            return 0.0
        return (newest.bytes_transferred - oldest.bytes_transferred) / elapsed

    @property
    def current_speed(self) -> float:
        """Current download speed in bytes/sec (sliding window)."""
        with self._lock:
            return self._calc_current_speed()

    @property
    def average_speed(self) -> float:
        """Average speed since download started, in bytes/sec."""
        with self._lock:
            elapsed = time.monotonic() - self._start_time
            if elapsed <= 0 or self._total_bytes == 0:
                return 0.0
            return self._total_bytes / elapsed

    @property
    def peak_speed(self) -> float:
        """Peak speed ever recorded."""
        with self._lock:
            if not self._history:
                return 0.0
            return max(s for _, s in self._history)

    @property
    def eta_seconds(self) -> Optional[int]:
        """Estimated seconds to completion."""
        with self._lock:
            if self._file_size <= 0:
                return None
            remaining = self._file_size - self._total_bytes
            speed = self._calc_current_speed()
            if speed <= 0:
                return None
            return int(remaining / speed)

    @property
    def progress(self) -> float:
        """Progress percentage 0–100."""
        with self._lock:
            if self._file_size <= 0:
                return 0.0
            return min(100.0, (self._total_bytes / self._file_size) * 100.0)

    # ------------------------------------------------------------------ #
    # Data export                                                          #
    # ------------------------------------------------------------------ #

    def get_history(self) -> List[Tuple[float, float]]:
        """Return (timestamp, speed_bps) history for graphing."""
        with self._lock:
            return list(self._history)

    def get_segment_speeds(self) -> Dict[int, float]:
        with self._lock:
            return dict(self._segment_speeds)

    def reset(self):
        """Reset monitor state (call after resume)."""
        with self._lock:
            self._samples.clear()
            self._start_time = time.monotonic()


# ------------------------------------------------------------------ #
# Formatters                                                           #
# ------------------------------------------------------------------ #

def format_speed(bps: float) -> str:
    """Format bytes/sec to human-readable string."""
    if bps < 1024:
        return f"{bps:.0f} B/s"
    elif bps < 1024 ** 2:
        return f"{bps / 1024:.1f} KB/s"
    elif bps < 1024 ** 3:
        return f"{bps / 1024 ** 2:.1f} MB/s"
    else:
        return f"{bps / 1024 ** 3:.2f} GB/s"


def format_eta(seconds: Optional[int]) -> str:
    """Format seconds to human-readable ETA string."""
    if seconds is None or seconds < 0:
        return "—"
    if seconds < 60:
        return f"{seconds}s"
    elif seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    else:
        h = seconds // 3600
        m = (seconds % 3600) // 60
        return f"{h}h {m:02d}m"


# ------------------------------------------------------------------ #
# Global tracker                                                       #
# ------------------------------------------------------------------ #

class GlobalSpeedTracker:
    """Tracks combined speed across all active downloads."""

    def __init__(self):
        self._monitors: Dict[str, SpeedMonitor] = {}
        self._lock = threading.Lock()

    def add_task(self, task_id: str, file_size: int = 0) -> SpeedMonitor:
        m = SpeedMonitor(task_id, file_size)
        with self._lock:
            self._monitors[task_id] = m
        return m

    def remove_task(self, task_id: str):
        with self._lock:
            self._monitors.pop(task_id, None)

    def get_monitor(self, task_id: str) -> Optional[SpeedMonitor]:
        return self._monitors.get(task_id)

    @property
    def total_speed(self) -> float:
        with self._lock:
            return sum(m.current_speed for m in self._monitors.values())

    @property
    def active_count(self) -> int:
        return len(self._monitors)
