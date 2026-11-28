"""
Progress Widget - Multi-segment download progress visualization.
Shows each segment's download progress in colored blocks, like IDM.
"""
import tkinter as tk
import customtkinter as ctk
from dataclasses import dataclass, field
from typing import List, Optional


# ---------------------------------------------------------------------------
# Segment state
# ---------------------------------------------------------------------------

@dataclass
class SegmentState:
    """Represents one download segment."""
    index:       int
    start:       int           # byte offset start
    end:         int           # byte offset end (inclusive)
    downloaded:  int = 0       # bytes downloaded in this segment
    status:      str = "pending"  # pending | downloading | complete | error

    @property
    def total(self) -> int:
        return max(1, self.end - self.start + 1)

    @property
    def progress(self) -> float:
        return min(1.0, self.downloaded / self.total)


# ---------------------------------------------------------------------------
# Color palette
# ---------------------------------------------------------------------------

_COLORS = {
    "downloading": "#2196F3",   # blue
    "complete":    "#4CAF50",   # green
    "paused":      "#FFC107",   # amber
    "error":       "#F44336",   # red
    "pending":     "#424242",   # dark-grey
}
_BG_COLOR    = "#1a1a1a"
_TEXT_COLOR  = "#ffffff"
_GAP_COLOR   = "#0d0d0d"       # thin gap between segments


# ---------------------------------------------------------------------------
# Widget
# ---------------------------------------------------------------------------

class SegmentProgressBar(tk.Canvas):
    """
    IDM-style segmented download progress bar.

    Usage::

        bar = SegmentProgressBar(parent, width=400, height=24)
        bar.set_segments([SegmentState(i, start, end) for i, ...])
        bar.update_segment(0, downloaded_bytes)
    """

    def __init__(self, parent, width: int = 400, height: int = 24,
                 show_text: bool = True, show_speed_eta: bool = True,
                 **kwargs):
        kwargs.setdefault("bg", _BG_COLOR)
        kwargs.setdefault("highlightthickness", 0)
        kwargs.setdefault("bd", 0)
        super().__init__(parent, width=width, height=height, **kwargs)

        self._segments:    List[SegmentState] = []
        self._overall:     float = 0.0          # fallback progress 0-100
        self._use_overall: bool  = False
        self._speed_text:  str   = ""
        self._eta_text:    str   = ""
        self._show_text:   bool  = show_text
        self._show_se:     bool  = show_speed_eta
        self._bar_h:       int   = height

        self.bind("<Configure>", self._on_resize)
        self._draw()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def set_segments(self, segments: List[SegmentState]):
        """Set the list of segment states and redraw."""
        self._segments    = list(segments)
        self._use_overall = False
        self._draw()

    def update_segment(self, index: int, downloaded_bytes: int,
                       status: Optional[str] = None):
        """Update a single segment's downloaded bytes (and optionally status)."""
        for seg in self._segments:
            if seg.index == index:
                seg.downloaded = downloaded_bytes
                if status is not None:
                    seg.status = status
                break
        self._use_overall = False
        self._draw()

    def set_segment_status(self, index: int, status: str):
        """Update only the status of a segment."""
        for seg in self._segments:
            if seg.index == index:
                seg.status = status
                break
        self._draw()

    def set_overall_progress(self, percent: float,
                             speed: str = "", eta: str = ""):
        """
        Fallback for non-segmented downloads.
        *percent* is 0–100.
        """
        self._overall     = max(0.0, min(100.0, percent))
        self._use_overall = True
        self._speed_text  = speed
        self._eta_text    = eta
        self._draw()

    def set_speed_eta(self, speed: str, eta: str):
        """Update the speed / ETA text below the bar."""
        self._speed_text = speed
        self._eta_text   = eta
        self._draw()

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------

    def _on_resize(self, event):
        self._draw()

    def _draw(self):
        self.delete("all")
        w = self.winfo_width()  or int(self.cget("width"))
        h = self.winfo_height() or int(self.cget("height"))

        bar_h = min(h, 20)   # progress-bar portion height
        bar_y = 0

        # Background
        self.create_rectangle(0, bar_y, w, bar_y + bar_h,
                              fill=_BG_COLOR, outline="")

        if self._use_overall or not self._segments:
            self._draw_overall(w, bar_y, bar_h)
        else:
            self._draw_segments(w, bar_y, bar_h)

        # Percentage text centred on bar
        if self._show_text:
            pct = self._get_overall_pct()
            self.create_text(w // 2, bar_y + bar_h // 2,
                             text=f"{pct:.1f}%",
                             fill=_TEXT_COLOR,
                             font=("Segoe UI", 8, "bold"),
                             anchor="center")

        # Speed / ETA below bar
        if self._show_se and (self._speed_text or self._eta_text):
            y_txt = bar_y + bar_h + 2
            if self._speed_text:
                self.create_text(4, y_txt,
                                 text=self._speed_text,
                                 fill="#aaaaaa",
                                 font=("Segoe UI", 8),
                                 anchor="nw")
            if self._eta_text:
                self.create_text(w - 4, y_txt,
                                 text=f"ETA {self._eta_text}",
                                 fill="#aaaaaa",
                                 font=("Segoe UI", 8),
                                 anchor="ne")

    def _draw_overall(self, w: int, y: int, h: int):
        """Draw a simple single-colour progress bar."""
        fill_w = int(w * self._overall / 100)
        if fill_w > 0:
            color = (_COLORS["complete"]
                     if self._overall >= 100
                     else _COLORS["downloading"])
            self.create_rectangle(0, y, fill_w, y + h,
                                  fill=color, outline="")

    def _draw_segments(self, w: int, y: int, h: int):
        """Draw one coloured block per segment."""
        n = len(self._segments)
        if n == 0:
            return

        gap   = 1 if n > 1 else 0
        total = sum(seg.total for seg in self._segments)

        x = 0
        for idx, seg in enumerate(self._segments):
            # Segment pixel width proportional to its byte range
            seg_w = int(w * seg.total / total) if total > 0 else w // n
            # Last segment gets remaining pixels to avoid rounding gaps
            if idx == n - 1:
                seg_w = w - x

            if seg_w <= 0:
                continue

            base_color  = _COLORS.get(seg.status, _COLORS["pending"])
            filled_w    = int(seg_w * seg.progress)

            # Filled portion
            if filled_w > 0:
                self.create_rectangle(x, y, x + filled_w, y + h,
                                      fill=base_color, outline="")

            # Unfilled portion of downloading segments
            if seg.status == "downloading" and filled_w < seg_w:
                self.create_rectangle(x + filled_w, y, x + seg_w, y + h,
                                      fill=_COLORS["pending"], outline="")
            elif seg.status == "pending":
                self.create_rectangle(x, y, x + seg_w, y + h,
                                      fill=_COLORS["pending"], outline="")

            # Gap
            if gap and idx < n - 1:
                gx = x + seg_w - gap
                self.create_rectangle(gx, y, gx + gap, y + h,
                                      fill=_GAP_COLOR, outline="")

            x += seg_w

    def _get_overall_pct(self) -> float:
        if self._use_overall or not self._segments:
            return self._overall
        total_bytes = sum(seg.total      for seg in self._segments)
        done_bytes  = sum(seg.downloaded for seg in self._segments)
        if total_bytes <= 0:
            return 0.0
        return min(100.0, done_bytes / total_bytes * 100)


# ---------------------------------------------------------------------------
# Demo / test harness
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import random, time, threading

    root = tk.Tk()
    root.title("SegmentProgressBar demo")
    root.configure(bg="#121212")
    root.geometry("600x160")

    frm = tk.Frame(root, bg="#121212")
    frm.pack(fill="x", padx=16, pady=16)

    bar = SegmentProgressBar(frm, width=560, height=28)
    bar.pack(fill="x")

    n_segs = 16
    file_size = 100 * 1024 * 1024   # 100 MB
    chunk = file_size // n_segs
    segs = [
        SegmentState(i, i * chunk,
                     (i + 1) * chunk - 1 if i < n_segs - 1 else file_size - 1)
        for i in range(n_segs)
    ]
    bar.set_segments(segs)

    def _animate():
        for seg in segs:
            seg.status = "downloading"
        while True:
            done = True
            for seg in segs:
                if seg.downloaded < seg.total:
                    done = False
                    inc = random.randint(50_000, 500_000)
                    seg.downloaded = min(seg.total, seg.downloaded + inc)
                    if seg.downloaded >= seg.total:
                        seg.status = "complete"
            bar.set_segments(segs)
            if done:
                break
            time.sleep(0.1)

    threading.Thread(target=_animate, daemon=True).start()
    root.mainloop()
