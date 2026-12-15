"""
Video Download Dialog - Specialized dialog for video URL downloads.
Shows video info, format selection, and download options.
"""
import customtkinter as ctk
import tkinter as tk
from tkinter import ttk, filedialog
import threading
import urllib.request
import io
import os
from pathlib import Path
from typing import Optional, List, Dict, Any

try:
    from PIL import Image as PILImage, ImageTk
    _PIL_AVAILABLE = True
except ImportError:
    _PIL_AVAILABLE = False


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _fmt_size(size_bytes) -> str:
    if not size_bytes or size_bytes <= 0:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} TB"


class VideoDownloadDialog(ctk.CTkToplevel):
    """Dialog for downloading videos from URLs using yt-dlp / VideoDetector."""

    THUMB_W = 280
    THUMB_H = 158

    def __init__(self, parent, config, url: str = ""):
        super().__init__(parent)
        self.parent_win  = parent
        self.config      = config
        self.url         = url

        self._info: Optional[Dict[str, Any]] = None
        self._formats: List[Dict[str, Any]]  = []
        self._thumb_img  = None   # keep reference alive
        self._loading    = False

        self._audio_only_var  = tk.BooleanVar(value=False)
        speed_default = 1.0
        if hasattr(config, "get"):
            try:
                speed_default = float(config.get("video.speed", 1.0) or 1.0)
            except (TypeError, ValueError):
                speed_default = 1.0
        speed_choice = f"{speed_default:g}"
        if speed_choice not in ("0.5", "0.75", "1", "1.25", "1.5", "2"):
            speed_choice = "1"
        self._speed_var       = tk.StringVar(value=speed_choice)
        self._save_dir_var    = tk.StringVar(
            value=str(getattr(config, "default_download_dir",
                              Path.home() / "Downloads")))
        self._url_var         = tk.StringVar(value=url)
        self._sub_vars: Dict[str, tk.BooleanVar] = {}

        self.title("Video Download")
        self.geometry("780x640")
        self.resizable(True, True)
        self.transient(parent)
        self.lift()

        self._build_ui()

        if url:
            self._load_video_info(url)

    # ------------------------------------------------------------------
    # Build UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        self.grid_rowconfigure(2, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # ---- URL bar -----------------------------------------------
        url_bar = ctk.CTkFrame(self, fg_color="transparent")
        url_bar.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 6))
        url_bar.grid_columnconfigure(0, weight=1)

        self._url_entry = ctk.CTkEntry(url_bar, textvariable=self._url_var,
                                       placeholder_text="https://www.youtube.com/watch?v=...",
                                       height=36)
        self._url_entry.grid(row=0, column=0, sticky="ew")

        ctk.CTkButton(url_bar, text="Fetch Info", width=90, height=36,
                      command=self._on_fetch).grid(row=0, column=1, padx=(8, 0))

        # ---- Info panel (thumbnail + meta) -------------------------
        info_panel = ctk.CTkFrame(self, fg_color=("gray90", "gray18"),
                                  corner_radius=10)
        info_panel.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        info_panel.grid_columnconfigure(1, weight=1)

        # Thumbnail placeholder
        self._thumb_label = ctk.CTkLabel(
            info_panel, text="", width=self.THUMB_W, height=self.THUMB_H,
            fg_color=("gray75", "gray30"), corner_radius=6,
            font=ctk.CTkFont(size=28)
        )
        self._thumb_label.configure(text="🎬")
        self._thumb_label.grid(row=0, column=0, rowspan=4, padx=12,
                               pady=12, sticky="nw")

        self._title_label = ctk.CTkLabel(
            info_panel, text="Paste a video URL and click Fetch Info",
            font=ctk.CTkFont(size=14, weight="bold"),
            wraplength=400, justify="left", anchor="nw"
        )
        self._title_label.grid(row=0, column=1, sticky="nw", padx=(4, 12),
                               pady=(14, 2))

        self._duration_label = ctk.CTkLabel(
            info_panel, text="Duration: -",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray60")
        )
        self._duration_label.grid(row=1, column=1, sticky="nw",
                                  padx=(4, 12), pady=2)

        self._channel_label = ctk.CTkLabel(
            info_panel, text="Channel: -",
            font=ctk.CTkFont(size=12),
            text_color=("gray40", "gray60")
        )
        self._channel_label.grid(row=2, column=1, sticky="nw",
                                 padx=(4, 12), pady=2)

        self._playlist_frame = ctk.CTkFrame(info_panel,
                                            fg_color="transparent")
        self._playlist_frame.grid(row=3, column=1, sticky="nw",
                                  padx=(4, 12), pady=(4, 12))
        self._playlist_label = ctk.CTkLabel(
            self._playlist_frame, text="",
            font=ctk.CTkFont(size=12),
            text_color="#f39c12"
        )
        self._playlist_label.pack(side="left")
        self._dl_all_btn = ctk.CTkButton(
            self._playlist_frame, text="Download All",
            width=110, height=28,
            fg_color="#f39c12", hover_color="#e67e22",
            text_color="white",
            command=self._download_all_playlist
        )
        # (shown only when playlist detected)

        # ---- Format table ------------------------------------------
        fmt_frame = ctk.CTkFrame(self, fg_color="transparent")
        fmt_frame.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 6))
        fmt_frame.grid_rowconfigure(1, weight=1)
        fmt_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(fmt_frame, text="Available Formats",
                     font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 4))

        cols = ("format_id", "resolution", "fps", "vcodec", "acodec", "size")
        style = ttk.Style()
        style.configure("FmtTree.Treeview",
                        background="#1c1c1c", foreground="#e0e0e0",
                        rowheight=24, fieldbackground="#1c1c1c",
                        borderwidth=0)
        style.configure("FmtTree.Treeview.Heading",
                        background="#2a2a2a", foreground="#aaaaaa",
                        relief="flat")
        style.map("FmtTree.Treeview",
                  background=[("selected", "#1a5276")],
                  foreground=[("selected", "white")])

        self._fmt_tree = ttk.Treeview(fmt_frame, columns=cols,
                                      show="headings",
                                      style="FmtTree.Treeview",
                                      selectmode="browse", height=8)
        col_defs = [
            ("format_id",  "Format ID", 80,  "center"),
            ("resolution", "Resolution", 100, "center"),
            ("fps",        "FPS",        50,  "center"),
            ("vcodec",     "Video Codec", 110, "w"),
            ("acodec",     "Audio Codec", 110, "w"),
            ("size",       "Size",        90,  "e"),
        ]
        for col_id, header, width, anchor in col_defs:
            self._fmt_tree.heading(col_id, text=header)
            self._fmt_tree.column(col_id, width=width, anchor=anchor,
                                  stretch=(col_id == "vcodec"))

        vsb = ttk.Scrollbar(fmt_frame, orient="vertical",
                            command=self._fmt_tree.yview)
        self._fmt_tree.configure(yscrollcommand=vsb.set)
        self._fmt_tree.grid(row=1, column=0, sticky="nsew")
        vsb.grid(row=1, column=1, sticky="ns")

        # ---- Options row -------------------------------------------
        opts_frame = ctk.CTkFrame(self, fg_color="transparent")
        opts_frame.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 6))
        opts_frame.grid_columnconfigure(2, weight=1)

        ctk.CTkCheckBox(opts_frame, text="Audio only",
                        variable=self._audio_only_var).grid(
            row=0, column=0, padx=(0, 16))

        # Subtitle checkboxes
        ctk.CTkLabel(opts_frame, text="Subtitles:",
                     font=ctk.CTkFont(size=12)).grid(
            row=0, column=1, padx=(0, 6))

        sub_langs = [("Turkish", "tr"), ("English", "en"),
                     ("German", "de"), ("French", "fr"), ("Spanish", "es")]
        for i, (name, code) in enumerate(sub_langs):
            var = tk.BooleanVar(value=(code == "en"))
            self._sub_vars[code] = var
            ctk.CTkCheckBox(opts_frame, text=name, variable=var,
                            width=90).grid(row=0, column=2 + i, padx=4)

        # ---- Save location -----------------------------------------
        save_frame = ctk.CTkFrame(self, fg_color="transparent")
        save_frame.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 8))
        save_frame.grid_columnconfigure(1, weight=1)

        ctk.CTkLabel(save_frame, text="Save to:",
                     font=ctk.CTkFont(size=12)).grid(row=0, column=0,
                                                     padx=(0, 6))
        ctk.CTkEntry(save_frame, textvariable=self._save_dir_var,
                     height=32).grid(row=0, column=1, sticky="ew")
        ctk.CTkButton(save_frame, text="Browse", width=70, height=32,
                      command=self._browse_folder).grid(
            row=0, column=2, padx=(6, 0))

        ctk.CTkLabel(save_frame, text="Speed (x):",
                     font=ctk.CTkFont(size=12)).grid(
            row=1, column=0, padx=(0, 6), pady=(8, 0), sticky="w")
        ctk.CTkOptionMenu(save_frame, variable=self._speed_var,
                          values=["0.5", "0.75", "1", "1.25", "1.5", "2"],
                          width=110).grid(
            row=1, column=1, pady=(8, 0), sticky="w")

        # ---- Buttons -----------------------------------------------
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=5, column=0, sticky="ew", padx=16, pady=(0, 14))
        btn_frame.grid_columnconfigure(0, weight=1)

        self._status_label = ctk.CTkLabel(btn_frame, text="",
                                          font=ctk.CTkFont(size=11),
                                          text_color=("gray40", "gray60"))
        self._status_label.grid(row=0, column=0, sticky="w")

        ctk.CTkButton(btn_frame, text="Download",
                      height=38, width=120,
                      fg_color="#2ecc71", hover_color="#27ae60",
                      text_color="white",
                      font=ctk.CTkFont(size=14, weight="bold"),
                      command=self._start_download).grid(
            row=0, column=1, padx=(0, 8))

        ctk.CTkButton(btn_frame, text="Cancel",
                      height=38, width=90,
                      fg_color=("gray75", "gray35"),
                      command=self.destroy).grid(row=0, column=2)

    # ------------------------------------------------------------------
    # Video info loading
    # ------------------------------------------------------------------

    def _on_fetch(self):
        url = self._url_var.get().strip()
        if not url:
            return
        self.url = url
        self._load_video_info(url)

    def _load_video_info(self, url: str):
        if self._loading:
            return
        self._loading = True
        self._status_label.configure(text="Fetching video info…")
        t = threading.Thread(target=self._fetch_info_thread,
                             args=(url,), daemon=True)
        t.start()

    def _fetch_info_thread(self, url: str):
        try:
            # Try to import yt-dlp
            try:
                import yt_dlp as youtube_dl
            except ImportError:
                try:
                    import youtube_dl
                except ImportError:
                    self.after(0, lambda: self._status_label.configure(
                        text="yt-dlp not installed. Install with: pip install yt-dlp"))
                    self._loading = False
                    return

            ydl_opts = {
                "quiet": True,
                "no_warnings": True,
                "skip_download": True,
            }
            with youtube_dl.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)

            self._info = info
            self._formats = info.get("formats", [])
            self.after(0, self._populate_info)
        except Exception as exc:
            self.after(0, lambda e=exc: self._status_label.configure(
                text=f"Error: {e}"))
        finally:
            self._loading = False

    def _populate_info(self):
        if not self._info:
            return
        info     = self._info
        title    = info.get("title", "Unknown Title")
        duration = info.get("duration")
        channel  = info.get("uploader") or info.get("channel", "-")
        thumb    = info.get("thumbnail")
        playlist = info.get("playlist")

        self._title_label.configure(text=title[:120])

        if duration:
            m, s = divmod(int(duration), 60)
            h, m = divmod(m, 60)
            dur_str = (f"{h:02d}:{m:02d}:{s:02d}"
                       if h else f"{m:02d}:{s:02d}")
            self._duration_label.configure(text=f"Duration: {dur_str}")

        self._channel_label.configure(text=f"Channel: {channel}")

        if playlist:
            cnt = info.get("playlist_count", "?")
            self._playlist_label.configure(
                text=f"📋  Playlist: {playlist} ({cnt} videos)")
            self._dl_all_btn.pack(side="left", padx=(8, 0))

        # Thumbnail
        if thumb:
            t = threading.Thread(target=self._load_thumbnail,
                                 args=(thumb,), daemon=True)
            t.start()

        # Populate format table
        for iid in self._fmt_tree.get_children():
            self._fmt_tree.delete(iid)

        formats = sorted(
            [f for f in self._formats if f.get("vcodec", "none") != "none"],
            key=lambda f: f.get("height") or 0,
            reverse=True
        )
        # Add audio-only formats last
        audio_fmts = [f for f in self._formats
                      if f.get("vcodec", "none") == "none"
                      and f.get("acodec", "none") != "none"]
        formats += audio_fmts

        for fmt in formats:
            fid  = fmt.get("format_id", "-")
            h    = fmt.get("height")
            w    = fmt.get("width")
            res  = f"{w}x{h}" if w and h else ("audio" if not h else "-")
            fps  = str(fmt.get("fps") or "-")
            vc   = fmt.get("vcodec", "none") or "none"
            ac   = fmt.get("acodec", "none") or "none"
            sz   = fmt.get("filesize") or fmt.get("filesize_approx")
            size = _fmt_size(sz) if sz else "?"
            self._fmt_tree.insert("", "end",
                                  values=(fid, res, fps, vc, ac, size))

        # Select best format by default
        children = self._fmt_tree.get_children()
        if children:
            self._fmt_tree.selection_set(children[0])

        self._status_label.configure(
            text=f"✔ Found {len(formats)} formats")

    def _load_thumbnail(self, thumb_url: str):
        if not _PIL_AVAILABLE:
            return
        try:
            req = urllib.request.Request(
                thumb_url,
                headers={"User-Agent": "Mozilla/5.0 FDM/1.0"}
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
            img = PILImage.open(io.BytesIO(data))
            img = img.resize((self.THUMB_W, self.THUMB_H),
                             PILImage.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self._thumb_img = photo
            self.after(0, lambda: self._thumb_label.configure(
                image=photo, text=""))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # UI callbacks
    # ------------------------------------------------------------------

    def _browse_folder(self):
        folder = filedialog.askdirectory(
            title="Select save folder",
            initialdir=self._save_dir_var.get(),
            parent=self
        )
        if folder:
            self._save_dir_var.set(folder)

    def _download_all_playlist(self):
        self._status_label.configure(
            text="Playlist download queued (all entries).")
        self._start_download(playlist=True)

    def _start_download(self, playlist: bool = False):
        url      = self.url or self._url_var.get().strip()
        save_dir = self._save_dir_var.get().strip()
        audio    = self._audio_only_var.get()

        # Get selected format
        fmt_id = None
        sel    = self._fmt_tree.selection()
        if sel:
            vals   = self._fmt_tree.item(sel[0], "values")
            fmt_id = vals[0] if vals else None

        # Subtitles
        subs = [code for code, var in self._sub_vars.items()
                if var.get()]

        embed_subtitles = self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else True
        save_subtitles_separate = self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else True
        task_params = {
            "url":        url,
            "save_path":  save_dir,
            "is_video":   True,
            "audio_only": audio,
            "format_id":  fmt_id,
            "speed":      float(self._speed_var.get()),
            "subtitles":  subs,
            "embed_subtitles": embed_subtitles,
            "save_subtitles_separate": save_subtitles_separate,
            "playlist":   playlist,
            "category":   "audio" if audio else "video",
        }

        queue = getattr(self.config, "download_queue", None)
        if queue is not None:
            try:
                queue.add_task(**task_params)
                self._status_label.configure(text="✔ Added to queue")
                self.after(1000, self.destroy)
            except Exception as exc:
                self._status_label.configure(text=f"Error: {exc}")
        else:
            print(f"[VideoDownload] Would add: {task_params}")
            self.destroy()
