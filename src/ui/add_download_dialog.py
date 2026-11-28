"""
Add Download Dialog - Dialog for adding new download tasks.
"""
import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog
import asyncio
import threading
import re
import os
import urllib.request
import urllib.parse
import urllib.error
from pathlib import Path
from typing import Optional
from src.utils.i18n import tr


# ---------------------------------------------------------------------------
# Category auto-detection helpers
# ---------------------------------------------------------------------------

_VIDEO_EXT      = {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
                   ".m4v", ".mpeg", ".mpg", ".3gp", ".ts"}
_AUDIO_EXT      = {".mp3", ".aac", ".flac", ".ogg", ".wav", ".wma", ".m4a",
                   ".opus", ".aiff"}
_DOCUMENT_EXT   = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
                   ".txt", ".epub", ".mobi", ".odt", ".rtf"}
_COMPRESSED_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz",
                   ".tgz", ".cab", ".iso"}
_PROGRAM_EXT    = {".exe", ".msi", ".dmg", ".pkg", ".deb", ".rpm", ".apk",
                   ".appimage"}


def _detect_category(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in _VIDEO_EXT:      return "video"
    if ext in _AUDIO_EXT:      return "audio"
    if ext in _DOCUMENT_EXT:   return "document"
    if ext in _COMPRESSED_EXT: return "compressed"
    if ext in _PROGRAM_EXT:    return "program"
    return "other"


def _fmt_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "Unknown"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} PB"


class AddDownloadDialog(ctk.CTkToplevel):
    """Dialog for adding a new download task to FDM."""

    def _get_lang(self) -> str:
        if hasattr(self.config, "get"):
            return self.config.get("general.language", "English")
        return getattr(self.config, "language", "English")

    def __init__(self, parent, config):
        super().__init__(parent)
        self.parent_win = parent
        self.config     = config
        self._lang      = self._get_lang()

        self._url_text          = ""  # multi-line URL input stored as plain text
        self._filename_var      = tk.StringVar(value="")
        self._save_dir_var      = tk.StringVar(
            value=str(getattr(config, "default_download_dir",
                              Path.home() / "Downloads")))
        self._category_var      = tk.StringVar(value="other")
        self._segments_var      = tk.IntVar(value=16)
        self._start_now_var     = tk.BooleanVar(value=True)
        self._username_var      = tk.StringVar()
        self._password_var      = tk.StringVar()
        self._referrer_var      = tk.StringVar()
        self._filesize_var      = tk.StringVar(value="-")
        self._resume_var        = tk.StringVar(value="Unknown")
        self._auth_expanded     = False
        self._ref_expanded      = False
        self._analyze_thread: Optional[threading.Thread] = None
        self._pending_url       = ""

        # Media / Video options
        self._is_video_mode     = False
        self._video_mode_var    = tk.StringVar(value="video")  # "video" or "audio"
        self._quality_var       = tk.StringVar(value="best")   # "best", "1080p", "720p", "480p", "360p", etc.
        self._audio_codec_var   = tk.StringVar(value="mp3")    # "mp3" or "wav"
        self._audio_lang_var    = tk.StringVar(value="")       # selected dubbing language code
        self._audio_lang_choices= []                            # list of (code, label)
        self._video_title_base  = ""
        # Subtitle options
        self._sub_enabled_var   = tk.BooleanVar(value=False)
        self._sub_embed_var     = tk.BooleanVar(value=True)
        self._sub_separate_var  = tk.BooleanVar(value=True)
        self._sub_langs_var     = tk.StringVar(value="tr,en")  # comma-separated language codes

        self.title(tr("add_download", self._lang))
        self.geometry("580x640")
        self.resizable(False, True)
        self.transient(parent)
        self.lift()

        self._build_ui()

        # Try to pre-fill from clipboard
        try:
            clip = parent.clipboard_get().strip()
            if clip.startswith(("http://", "https://", "ftp://")):
                self._set_url_text(clip)
                self._on_url_change()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        # Scrollable container
        scroll = ctk.CTkScrollableFrame(self, label_text="")
        scroll.grid(row=0, column=0, sticky="nsew", padx=0, pady=0)
        scroll.grid_columnconfigure(0, weight=1)

        row = 0

        # ---- URL ---------------------------------------------------
        ctk.CTkLabel(scroll, text=tr("download_url", self._lang),
                     font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, sticky="w", padx=16, pady=(14, 2))
        row += 1

        url_frame = ctk.CTkFrame(scroll, fg_color="transparent")
        url_frame.grid(row=row, column=0, sticky="ew", padx=16, pady=(0, 6))
        url_frame.grid_columnconfigure(0, weight=1)
        row += 1

        self._url_entry = ctk.CTkTextbox(url_frame, height=72, wrap="none")
        self._url_entry.grid(row=0, column=0, sticky="ew")
        self._url_entry.bind("<KeyRelease>", lambda e: self._on_url_change())
        self._url_entry.bind("<<Paste>>", lambda e: self.after(10, self._on_url_change))

        paste_btn = ctk.CTkButton(url_frame, text=tr("paste", self._lang), width=60,
                                  height=36, command=self._paste_url)
        paste_btn.grid(row=0, column=1, padx=(6, 0), sticky="n")

        # ---- Detected info -----------------------------------------
        info_frame = ctk.CTkFrame(scroll, fg_color=("gray88", "gray22"),
                                  corner_radius=8)
        info_frame.grid(row=row, column=0, sticky="ew", padx=16, pady=(0, 10))
        info_frame.grid_columnconfigure(1, weight=1)
        row += 1

        self._analyzing_label = ctk.CTkLabel(info_frame, text="",
                                             font=ctk.CTkFont(size=11),
                                             text_color=("gray40", "gray60"))
        self._analyzing_label.grid(row=0, column=0, columnspan=2,
                                   sticky="w", padx=10, pady=(6, 0))

        ctk.CTkLabel(info_frame, text="Filename:",
                     font=ctk.CTkFont(size=11)).grid(
            row=1, column=0, sticky="w", padx=10, pady=2)
        ctk.CTkLabel(info_frame, textvariable=self._filename_var,
                     font=ctk.CTkFont(size=11),
                     text_color=("gray20", "gray80")).grid(
            row=1, column=1, sticky="w", padx=4, pady=2)

        ctk.CTkLabel(info_frame, text="Size:",
                     font=ctk.CTkFont(size=11)).grid(
            row=2, column=0, sticky="w", padx=10, pady=2)
        ctk.CTkLabel(info_frame, textvariable=self._filesize_var,
                     font=ctk.CTkFont(size=11)).grid(
            row=2, column=1, sticky="w", padx=4, pady=2)

        ctk.CTkLabel(info_frame, text="Resumable:",
                     font=ctk.CTkFont(size=11)).grid(
            row=3, column=0, sticky="w", padx=10, pady=(2, 6))
        ctk.CTkLabel(info_frame, textvariable=self._resume_var,
                     font=ctk.CTkFont(size=11)).grid(
            row=3, column=1, sticky="w", padx=4, pady=(2, 6))

        # ---- Save location -----------------------------------------
        ctk.CTkLabel(scroll, text=tr("save_to", self._lang),
                     font=ctk.CTkFont(weight="bold")).grid(
            row=row, column=0, sticky="w", padx=16, pady=(4, 2))
        row += 1

        save_frame = ctk.CTkFrame(scroll, fg_color="transparent")
        save_frame.grid(row=row, column=0, sticky="ew", padx=16, pady=(0, 8))
        save_frame.grid_columnconfigure(0, weight=1)
        row += 1

        ctk.CTkEntry(save_frame, textvariable=self._save_dir_var,
                     height=34).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(save_frame, text=tr("browse", self._lang), width=70, height=34,
                      command=self._browse_folder).grid(
            row=0, column=1, padx=(6, 0))

        # ---- Category & Segments -----------------------------------
        mid_frame = ctk.CTkFrame(scroll, fg_color="transparent")
        mid_frame.grid(row=row, column=0, sticky="ew", padx=16, pady=(0, 8))
        mid_frame.grid_columnconfigure(0, weight=1)
        mid_frame.grid_columnconfigure(1, weight=1)
        row += 1

        # Category
        cat_frame = ctk.CTkFrame(mid_frame, fg_color="transparent")
        cat_frame.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        ctk.CTkLabel(cat_frame, text=tr("category", self._lang),
                     font=ctk.CTkFont(weight="bold")).pack(anchor="w")
        self._cat_menu = ctk.CTkOptionMenu(
            cat_frame,
            variable=self._category_var,
            values=["video", "audio", "document",
                    "compressed", "program", "other"],
            height=34
        )
        self._cat_menu.pack(fill="x", pady=(4, 0))

        # Segments
        seg_frame = ctk.CTkFrame(mid_frame, fg_color="transparent")
        seg_frame.grid(row=0, column=1, sticky="ew")
        ctk.CTkLabel(seg_frame, text=tr("segments", self._lang),
                     font=ctk.CTkFont(weight="bold")).pack(anchor="w")
        seg_inner = ctk.CTkFrame(seg_frame, fg_color="transparent")
        seg_inner.pack(fill="x", pady=(4, 0))
        self._seg_slider = ctk.CTkSlider(seg_inner, from_=1, to=32,
                                         number_of_steps=31,
                                         variable=self._segments_var,
                                         command=self._on_seg_change)
        self._seg_slider.pack(side="left", fill="x", expand=True)
        self._seg_label = ctk.CTkLabel(seg_inner, text="16",
                                       width=28, font=ctk.CTkFont(size=12))
        self._seg_label.pack(side="left", padx=(6, 0))

        # ---- Start now checkbox ------------------------------------
        ctk.CTkCheckBox(scroll, text=tr("start_immediately", self._lang),
                        variable=self._start_now_var).grid(
            row=row, column=0, sticky="w", padx=16, pady=(0, 8))
        row += 1

        # ---- Media Quality & Format Section (for video/audio streams) ----
        self._media_frame = ctk.CTkFrame(scroll, fg_color=("gray85", "gray20"), corner_radius=8)
        self._media_row = row
        row += 1
        self._build_media_options_ui()

        # ---- Auth section ------------------------------------------
        self._auth_toggle = ctk.CTkButton(
            scroll, text=tr("authentication", self._lang),
            fg_color="transparent",
            hover_color=("gray80", "gray30"),
            text_color=("gray20", "gray80"),
            anchor="w", height=28,
            command=self._toggle_auth
        )
        self._auth_toggle.grid(row=row, column=0, sticky="ew",
                               padx=12, pady=(0, 2))
        row += 1

        self._auth_frame = ctk.CTkFrame(scroll, fg_color=("gray88", "gray22"),
                                        corner_radius=8)
        # (hidden by default – packed on toggle)
        self._auth_frame.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(self._auth_frame, text="Username:",
                     font=ctk.CTkFont(size=11)).grid(
            row=0, column=0, padx=10, pady=(8, 2), sticky="w")
        ctk.CTkEntry(self._auth_frame, textvariable=self._username_var,
                     height=30).grid(
            row=0, column=1, padx=(4, 10), pady=(8, 2), sticky="ew")
        ctk.CTkLabel(self._auth_frame, text="Password:",
                     font=ctk.CTkFont(size=11)).grid(
            row=1, column=0, padx=10, pady=(2, 8), sticky="w")
        ctk.CTkEntry(self._auth_frame, textvariable=self._password_var,
                     show="*", height=30).grid(
            row=1, column=1, padx=(4, 10), pady=(2, 8), sticky="ew")
        self._auth_row = row
        row += 1

        # ---- Referrer section --------------------------------------
        self._ref_toggle = ctk.CTkButton(
            scroll, text=tr("referrer_url", self._lang),
            fg_color="transparent",
            hover_color=("gray80", "gray30"),
            text_color=("gray20", "gray80"),
            anchor="w", height=28,
            command=self._toggle_ref
        )
        self._ref_toggle.grid(row=row, column=0, sticky="ew",
                              padx=12, pady=(0, 2))
        row += 1

        self._ref_frame = ctk.CTkFrame(scroll, fg_color=("gray88", "gray22"),
                                       corner_radius=8)
        self._ref_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(self._ref_frame, textvariable=self._referrer_var,
                     placeholder_text="https://referrer-site.com",
                     height=30).grid(row=0, column=0, padx=10, pady=10,
                                     sticky="ew")
        self._ref_row = row
        row += 1

        # ---- Bottom buttons ----------------------------------------
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=1, column=0, sticky="ew", padx=16, pady=(8, 14))
        btn_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkButton(btn_frame, text=tr("download", self._lang),
                      height=38,
                      fg_color="#2ecc71", hover_color="#27ae60",
                      text_color="white",
                      font=ctk.CTkFont(size=14, weight="bold"),
                      command=self._start_download).grid(
            row=0, column=1, padx=(0, 8))

        ctk.CTkButton(btn_frame, text=tr("cancel", self._lang),
                      height=38,
                      fg_color=("gray75", "gray35"),
                      command=self.destroy).grid(
            row=0, column=2)

    # ------------------------------------------------------------------
    # Interaction helpers
    # ------------------------------------------------------------------

    def _build_media_options_ui(self):
        """Build the media options controls inside _media_frame."""
        self._media_frame.grid_columnconfigure(1, weight=1)

        # Title / header
        ctk.CTkLabel(
            self._media_frame,
            text=tr("media_options", self._lang),
            font=ctk.CTkFont(size=12, weight="bold")
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=12, pady=(10, 8))

        # Type: Video vs Audio
        ctk.CTkLabel(
            self._media_frame,
            text=tr("download_type", self._lang),
            font=ctk.CTkFont(size=11, weight="bold")
        ).grid(row=1, column=0, sticky="w", padx=12, pady=4)

        type_frame = ctk.CTkFrame(self._media_frame, fg_color="transparent")
        type_frame.grid(row=1, column=1, sticky="w", padx=4, pady=4)

        self._radio_video = ctk.CTkRadioButton(
            type_frame,
            text=tr("video_and_audio", self._lang),
            variable=self._video_mode_var,
            value="video",
            command=self._on_media_mode_changed
        )
        self._radio_video.pack(side="left", padx=(0, 10))

        self._radio_audio = ctk.CTkRadioButton(
            type_frame,
            text=tr("audio_only", self._lang),
            variable=self._video_mode_var,
            value="audio",
            command=self._on_media_mode_changed
        )
        self._radio_audio.pack(side="left")

        # Row 2: Video Quality (360p, 480p, 720p, 1080p, 2k, 4k, best)
        self._quality_label = ctk.CTkLabel(
            self._media_frame,
            text=tr("video_quality", self._lang),
            font=ctk.CTkFont(size=11, weight="bold")
        )
        self._quality_label.grid(row=2, column=0, sticky="w", padx=12, pady=4)

        self._quality_menu = ctk.CTkOptionMenu(
            self._media_frame,
            variable=self._quality_var,
            values=["best (Full)", "4k (2160p)", "2k (1440p)", "1080p (FHD)", "720p (HD)", "480p (SD)", "360p"],
            width=170,
            command=self._on_quality_changed
        )
        self._quality_menu.grid(row=2, column=1, sticky="w", padx=4, pady=4)

        # Row 3: Audio Format (MP3 or WAV)
        self._audio_codec_label = ctk.CTkLabel(
            self._media_frame,
            text=tr("audio_format", self._lang),
            font=ctk.CTkFont(size=11, weight="bold")
        )

        self._audio_codec_menu = ctk.CTkOptionMenu(
            self._media_frame,
            variable=self._audio_codec_var,
            values=["MP3", "WAV"],
            width=170,
            command=self._on_audio_codec_changed
        )

        # Row 4: YouTube Audio / Dubbing language (hidden unless multi-audio YouTube)
        self._dubbing_label = ctk.CTkLabel(
            self._media_frame,
            text=tr("audio_language", self._lang),
            font=ctk.CTkFont(size=11, weight="bold")
        )

        self._dubbing_menu = ctk.CTkOptionMenu(
            self._media_frame,
            variable=self._audio_lang_var,
            values=["Default"],
            width=170,
        )

        # Row 5: Subtitle options (only for video mode)
        self._sub_enabled_check = ctk.CTkCheckBox(
            self._media_frame,
            text=tr("subtitle_enabled", self._lang),
            variable=self._sub_enabled_var,
            command=self._on_subtitle_toggle
        )
        self._sub_enabled_check.grid(row=5, column=0, columnspan=2, sticky="w", padx=12, pady=(8, 4))

        self._sub_options_frame = ctk.CTkFrame(self._media_frame, fg_color="transparent")
        self._sub_options_frame.grid(row=6, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 8))
        self._sub_options_frame.grid_columnconfigure(1, weight=1)
        self._sub_options_frame.grid_remove()  # Initially hidden

        # Embed subtitles checkbox
        ctk.CTkCheckBox(
            self._sub_options_frame,
            text=tr("subtitle_embed", self._lang),
            variable=self._sub_embed_var
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=4, pady=4)

        # Separate file checkbox
        ctk.CTkCheckBox(
            self._sub_options_frame,
            text=tr("subtitle_separate_file", self._lang),
            variable=self._sub_separate_var
        ).grid(row=1, column=0, columnspan=2, sticky="w", padx=4, pady=4)

        # Subtitle languages entry
        ctk.CTkLabel(
            self._sub_options_frame,
            text=tr("subtitle_languages", self._lang),
            font=ctk.CTkFont(size=11, weight="bold")
        ).grid(row=2, column=0, sticky="w", padx=4, pady=(8, 4))

        self._sub_langs_entry = ctk.CTkEntry(
            self._sub_options_frame,
            textvariable=self._sub_langs_var,
            width=200,
            placeholder_text="tr,en,de,fr..."
        )
        self._sub_langs_entry.grid(row=2, column=1, sticky="ew", padx=4, pady=(8, 4))

    def _show_media_options(self, show: bool = True):
        self._is_video_mode = show
        if show:
            self._media_frame.grid(
                row=self._media_row, column=0, sticky="ew", padx=16, pady=(0, 10)
            )
            self._on_media_mode_changed()
        else:
            self._dubbing_label.grid_remove()
            self._dubbing_menu.grid_remove()
            self._media_frame.grid_remove()

    def _on_media_mode_changed(self):
        mode = self._video_mode_var.get()
        if mode == "video":
            self._category_var.set("video")
            self._audio_codec_label.grid_remove()
            self._audio_codec_menu.grid_remove()
            self._quality_label.grid(row=2, column=0, sticky="w", padx=12, pady=(4, 10))
            self._quality_menu.grid(row=2, column=1, sticky="w", padx=4, pady=(4, 10))
            if self._audio_lang_choices:
                self._dubbing_label.grid(row=3, column=0, sticky="w", padx=12, pady=(4, 10))
                self._dubbing_menu.grid(row=3, column=1, sticky="w", padx=4, pady=(4, 10))
            # Show subtitle options for video mode
            self._sub_enabled_check.grid(row=5, column=0, columnspan=2, sticky="w", padx=12, pady=(8, 4))
            if self._sub_enabled_var.get():
                self._sub_options_frame.grid(row=6, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 8))
            if self._video_title_base:
                self._filename_var.set(f"{self._video_title_base}.mp4")
        else:
            self._category_var.set("audio")
            self._quality_label.grid_remove()
            self._quality_menu.grid_remove()
            self._audio_codec_label.grid(row=2, column=0, sticky="w", padx=12, pady=(4, 10))
            self._audio_codec_menu.grid(row=2, column=1, sticky="w", padx=4, pady=(4, 10))
            if self._audio_lang_choices:
                self._dubbing_label.grid(row=3, column=0, sticky="w", padx=12, pady=(4, 10))
                self._dubbing_menu.grid(row=3, column=1, sticky="w", padx=4, pady=(4, 10))
            # Hide subtitle options for audio mode
            self._sub_enabled_check.grid_remove()
            self._sub_options_frame.grid_remove()
            self._on_audio_codec_changed(self._audio_codec_var.get())

    def _on_subtitle_toggle(self):
        if self._sub_enabled_var.get():
            self._sub_options_frame.grid(row=6, column=0, columnspan=2, sticky="ew", padx=12, pady=(0, 8))
        else:
            self._sub_options_frame.grid_remove()

    def _on_quality_changed(self, choice: str):
        pass

    def _on_audio_codec_changed(self, codec: str):
        ext = codec.lower()
        if self._video_title_base:
            self._filename_var.set(f"{self._video_title_base}.{ext}")

    def _get_url_text(self) -> str:
        try:
            return self._url_entry.get("1.0", "end").strip()
        except Exception:
            return ""

    def _set_url_text(self, text: str):
        try:
            self._url_entry.delete("1.0", "end")
            self._url_entry.insert("1.0", text.strip())
        except Exception:
            pass

    def _get_urls(self) -> list[str]:
        """Parse one or many URLs from the input box."""
        raw = self._get_url_text()
        if not raw:
            return []
        # Split by whitespace/newlines/commas
        parts = re.split(r'[\s,;]+', raw)
        urls = []
        seen = set()
        for p in parts:
            p = p.strip().strip('"').strip("'")
            if not p:
                continue
            if p.startswith(("http://", "https://", "ftp://")) and p not in seen:
                seen.add(p)
                urls.append(p)
        return urls

    def _paste_url(self):
        try:
            clip = self.clipboard_get().strip()
            if clip:
                # If multiple URLs pasted, replace content; if single, also fine
                self._set_url_text(clip)
                self._on_url_change()
        except Exception:
            pass

    def _browse_folder(self):
        folder = filedialog.askdirectory(
            title="Select save folder",
            initialdir=self._save_dir_var.get(),
            parent=self
        )
        if folder:
            self._save_dir_var.set(folder)

    def _on_seg_change(self, value):
        self._seg_label.configure(text=str(int(float(value))))

    def _toggle_auth(self):
        self._auth_expanded = not self._auth_expanded
        if self._auth_expanded:
            self._auth_frame.grid(row=self._auth_row, column=0,
                                  sticky="ew", padx=16, pady=(0, 6))
            self._auth_toggle.configure(text="▼  Authentication (optional)")
        else:
            self._auth_frame.grid_remove()
            self._auth_toggle.configure(text="▶  Authentication (optional)")

    def _toggle_ref(self):
        self._ref_expanded = not self._ref_expanded
        if self._ref_expanded:
            self._ref_frame.grid(row=self._ref_row, column=0,
                                 sticky="ew", padx=16, pady=(0, 6))
            self._ref_toggle.configure(text="▼  Referrer URL (optional)")
        else:
            self._ref_frame.grid_remove()
            self._ref_toggle.configure(text="▶  Referrer URL (optional)")

    # ------------------------------------------------------------------
    # URL analysis
    # ------------------------------------------------------------------

    def _on_url_change(self, *_):
        urls = self._get_urls()
        raw = self._get_url_text()
        if raw == self._pending_url:
            return
        self._pending_url = raw

        if len(urls) > 1:
            self._analyzing_label.configure(text=f"🔗 {len(urls)} URL algılandı / {len(urls)} URLs detected")
            self._filename_var.set(f"{len(urls)} URLs")
            self._filesize_var.set("-")
            self._resume_var.set("-")
            self._show_media_options(False)
            return

        url = urls[0] if urls else ""
        if url.startswith(("http://", "https://", "ftp://")):
            self._analyzing_label.configure(text="Analyzing URL…")
            self._analyze_thread = threading.Thread(
                target=self._analyze_url, args=(url,), daemon=True)
            self._analyze_thread.start()
        else:
            self._analyzing_label.configure(text="")
            self._filename_var.set("")
            self._filesize_var.set("-")
            self._resume_var.set("Unknown")
            self._show_media_options(False)

    def _analyze_url(self, url: str):
        """Probe the URL in a background thread to get filename/size/resume."""
        try:
            # First check if this is a supported video/media streaming site (YouTube etc.)
            from src.video.supported_sites import is_supported as is_video_site
            if is_video_site(url):
                self.after(0, lambda: self._category_var.set("video"))
                self.after(0, lambda: self._analyzing_label.configure(text="🎬 Video site detected! Extracting formats…"))
                try:
                    import yt_dlp
                    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True}) as ydl:
                        info = ydl.extract_info(url, download=False)
                        title = info.get("title", "video")
                        safe_title = re.sub(r'[\\/*?:"<>|]', "_", title)
                        self._video_title_base = safe_title
                        dur = info.get("duration", 0)
                        dur_str = f"{dur//60}m {dur%60}s" if dur else ""

                        # Extract available heights / video formats
                        formats = info.get("formats") or []
                        heights = set()
                        for f in formats:
                            h = f.get("height")
                            if h and isinstance(h, int) and h > 0:
                                heights.add(h)
                        
                        # Build quality choices sorted descending
                        quality_options = ["best (Full)"]
                        standard_order = [2160, 1440, 1080, 720, 480, 360, 240, 144]
                        labels = {
                            2160: "4k (2160p)",
                            1440: "2k (1440p)",
                            1080: "1080p (FHD)",
                            720:  "720p (HD)",
                            480:  "480p (SD)",
                            360:  "360p",
                            240:  "240p",
                            144:  "144p",
                        }
                        for h in standard_order:
                            if h in heights:
                                quality_options.append(labels.get(h, f"{h}p"))
                        
                        # If none detected from list, add defaults
                        if len(quality_options) == 1:
                            quality_options.extend(["1080p (FHD)", "720p (HD)", "480p (SD)", "360p"])

                        # Extract YouTube dubbing / audio language tracks if present
                        dub_choices = []
                        netloc_lower = urllib.parse.urlparse(url).netloc.lower()
                        is_yt = any(y in netloc_lower for y in ("youtube.com", "youtu.be", "y2u.be"))
                        if is_yt:
                            audio_formats = [f for f in formats if f.get("vcodec") == "none" and f.get("acodec") != "none"]
                            langs_map = {}
                            for f in audio_formats:
                                l_code = f.get("language")
                                if l_code and l_code not in langs_map:
                                    langs_map[l_code] = f.get("format_note") or ""

                            if len(langs_map) > 1:
                                lang_names = {
                                    "tr": "Türkçe", "en": "English", "en-US": "English (US)", "en-GB": "English (UK)",
                                    "es": "Español", "es-419": "Español (LatAm)", "de": "Deutsch", "fr": "Français",
                                    "it": "Italiano", "ja": "日本語", "ko": "한국어", "ru": "Русский",
                                    "pt": "Português", "pt-BR": "Português (Brasil)", "ar": "العربية", "hi": "हिन्दी",
                                    "id": "Bahasa Indonesia",
                                }
                                for code, note in langs_map.items():
                                    base = code.split("-")[0]
                                    disp = lang_names.get(code) or lang_names.get(base) or code
                                    nl = note.lower()
                                    if "original" in nl:
                                        lbl = f"{disp} (Orijinal)"
                                    elif "dub" in nl:
                                        lbl = f"{disp} (Dublaj)"
                                    else:
                                        lbl = disp
                                    dub_choices.append((code, lbl))

                                def _sort_dub(item):
                                    c = item[0].lower()
                                    if c.startswith("tr"):
                                        return (0, item[1])
                                    if "original" in item[1].lower():
                                        return (1, item[1])
                                    if c.startswith("en"):
                                        return (2, item[1])
                                    return (3, item[1])

                                dub_choices.sort(key=_sort_dub)

                        def update_ui_for_video():
                            self._audio_lang_choices = dub_choices
                            self._show_media_options(True)
                            self._quality_menu.configure(values=quality_options)
                            self._quality_var.set(quality_options[0])

                            if dub_choices:
                                labels = [lbl for _, lbl in dub_choices]
                                self._dubbing_menu.configure(values=labels)
                                self._audio_lang_var.set(labels[0])
                                self._dubbing_label.grid(row=3, column=0, sticky="w", padx=12, pady=(4, 10))
                                self._dubbing_menu.grid(row=3, column=1, sticky="w", padx=4, pady=(4, 10))
                            else:
                                self._dubbing_label.grid_remove()
                                self._dubbing_menu.grid_remove()

                            self._filename_var.set(f"{safe_title}.mp4")
                            self._filesize_var.set(dur_str or "Stream (Auto)")
                            self._resume_var.set("✔ Video Stream")
                            self._analyzing_label.configure(text="✔ Video & formats retrieved")

                        self.after(0, update_ui_for_video)
                        return
                except Exception as e:
                    self.after(0, lambda: self._analyzing_label.configure(text=f"Video info error: {e}"))

            self.after(0, lambda: self._show_media_options(False))

            parsed   = urllib.parse.urlparse(url)
            path_str = parsed.path
            filename = os.path.basename(urllib.parse.unquote(path_str)) or "unknown"

            # Sanitize
            filename = re.sub(r'[\\/*?:"<>|]', "_", filename)

            self.after(0, lambda: self._filename_var.set(filename))
            self.after(0, lambda: self._category_var.set(
                _detect_category(filename)))

            req = urllib.request.Request(url, method="HEAD")
            req.add_header("User-Agent",
                           "Mozilla/5.0 (Windows NT 10.0; Win64; x64) FDM/1.0")
            if getattr(self.config, "referrer", ""):
                req.add_header("Referer", self.config.referrer)

            try:
                with urllib.request.urlopen(req, timeout=8) as resp:
                    headers     = resp.headers
                    content_len = headers.get("Content-Length")
                    accept_rang = headers.get("Accept-Ranges", "none")

                    # Content-Disposition filename override
                    cd = headers.get("Content-Disposition", "")
                    if cd:
                        m = re.search(r'filename\*?=["\']?(?:UTF-8\'\')?([^"\';\r\n]+)',
                                      cd, re.IGNORECASE)
                        if m:
                            filename = urllib.parse.unquote(m.group(1).strip())
                            self.after(0, lambda f=filename:
                                       self._filename_var.set(f))
                            self.after(0, lambda f=filename:
                                       self._category_var.set(_detect_category(f)))

                    size_str   = (_fmt_size(int(content_len))
                                  if content_len else "Unknown")
                    resume_str = ("✔ Yes" if accept_rang.lower() != "none"
                                  else "✘ No")

                    if url != self._pending_url:
                        return  # stale

                    self.after(0, lambda: self._filesize_var.set(size_str))
                    self.after(0, lambda: self._resume_var.set(resume_str))
                    self.after(0, lambda: self._analyzing_label.configure(
                        text="✔ URL analyzed"))
            except urllib.error.HTTPError as e:
                self.after(0, lambda: self._analyzing_label.configure(
                    text=f"HTTP {e.code}: {e.reason}"))
            except Exception as e:
                self.after(0, lambda: self._analyzing_label.configure(
                    text=f"Could not reach URL: {e}"))
        except Exception as exc:
            self.after(0, lambda: self._analyzing_label.configure(
                text=f"Analysis error: {exc}"))

    # ------------------------------------------------------------------
    # Start download
    # ------------------------------------------------------------------

    def _start_download(self):
        urls = self._get_urls()
        if not urls:
            from tkinter import messagebox
            messagebox.showwarning("No URL", "Please enter a download URL.",
                                   parent=self)
            return

        save_dir = Path(self._save_dir_var.get().strip())
        segments = int(self._segments_var.get())
        start    = self._start_now_var.get()
        username = self._username_var.get().strip()
        password = self._password_var.get().strip()
        referrer = self._referrer_var.get().strip()

        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            print("[AddDownload] No download queue available")
            self.destroy()
            return

        # Batch mode: multiple URLs pasted
        if len(urls) > 1:
            subtitles = self.config.get("video.subtitle_languages", ["tr", "en"]) if hasattr(self.config, "get") else ["tr", "en"]
            download_subs = self.config.get("video.download_subtitles", False) if hasattr(self.config, "get") else False
            embed_subtitles = self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else True
            save_subtitles_separate = self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else True
            if not download_subs:
                subtitles = []
            added = 0
            for url in urls:
                try:
                    queue.add_task(
                        url=url,
                        save_path=str(save_dir),
                        segments=segments,
                        subtitles=subtitles,
                        embed_subtitles=embed_subtitles,
                        save_subtitles_separate=save_subtitles_separate,
                        username=username or None,
                        password=password or None,
                        referrer=referrer or None,
                        auto_start=start,
                    )
                    added += 1
                except Exception:
                    pass
            from tkinter import messagebox
            messagebox.showinfo(tr("import_urls_title", self._lang),
                                tr("import_urls_success", self._lang).format(count=added),
                                parent=self)
            self.destroy()
            return

        # Single URL mode
        url = urls[0]
        filename = self._filename_var.get().strip() or "download"
        category = self._category_var.get()

        # Video / Audio specific params
        is_video = self._is_video_mode
        audio_only = (self._video_mode_var.get() == "audio") if is_video else False
        audio_codec = self._audio_codec_var.get().lower() if audio_only else "mp3"
        raw_quality = self._quality_var.get()
        # Parse quality string like "1080p (FHD)" -> "1080p" or "best (Full)" -> "best"
        quality = raw_quality.split()[0].lower() if raw_quality else "best"

        # Resolve selected audio language code if any
        audio_language = None
        selected_dub_label = self._audio_lang_var.get()
        if self._audio_lang_choices and selected_dub_label:
            for code, lbl in self._audio_lang_choices:
                if lbl == selected_dub_label:
                    audio_language = code
                    break

        # Subtitle parameters
        subtitles = []
        if is_video and not audio_only and self._sub_enabled_var.get():
            subtitles = [lang.strip() for lang in self._sub_langs_var.get().split(",") if lang.strip()]

        task_params = {
            "url":            url,
            "save_path":      str(save_dir / filename),
            "filename":       filename,
            "category":       category,
            "segments":       segments,
            "is_video":       is_video,
            "quality":        quality,
            "audio_only":     audio_only,
            "audio_codec":    audio_codec,
            "audio_language": audio_language,
            "subtitles":      subtitles,
            "embed_subtitles": self._sub_embed_var.get(),
            "save_subtitles_separate": self._sub_separate_var.get(),
            "username":       username or None,
            "password":       password or None,
            "referrer":       referrer or None,
            "auto_start":     start,
        }

        queue = getattr(self.config, "download_queue", None)
        if queue is not None:
            try:
                queue.add_task(**task_params)
            except Exception as exc:
                from tkinter import messagebox
                messagebox.showerror("Error",
                                     f"Could not add download:\n{exc}",
                                     parent=self)
                return
        else:
            # Fallback: just log
            print(f"[AddDownload] Would add: {task_params}")

        self.destroy()
