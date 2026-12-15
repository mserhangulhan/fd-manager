"""
Settings Dialog - Application settings with tabbed interface.
"""
import customtkinter as ctk
import tkinter as tk
from tkinter import filedialog
import subprocess
import shutil
from pathlib import Path
from typing import Optional

from src.utils.i18n import tr


# Default extension lists per category
_DEFAULT_VIDEO_EXTS      = [".mp4", ".mkv", ".avi", ".mov", ".wmv",
                             ".flv", ".webm", ".m4v", ".mpeg", ".mpg"]
_DEFAULT_AUDIO_EXTS      = [".mp3", ".aac", ".flac", ".ogg", ".wav",
                             ".wma", ".m4a", ".opus"]
_DEFAULT_DOCUMENT_EXTS   = [".pdf", ".doc", ".docx", ".xls", ".xlsx",
                             ".ppt", ".pptx", ".txt", ".epub"]
_DEFAULT_COMPRESSED_EXTS = [".zip", ".rar", ".7z", ".tar", ".gz",
                             ".bz2", ".xz", ".iso"]
_DEFAULT_PROGRAM_EXTS    = [".exe", ".msi", ".dmg", ".pkg", ".deb",
                             ".rpm", ".apk"]


class SettingsDialog(ctk.CTkToplevel):
    """Full settings dialog with tabbed interface."""

    def __init__(self, parent, config, initial_tab: str = None):
        super().__init__(parent)
        self.parent_win = parent
        self.config     = config
        self._initial_tab = initial_tab
        # Get language from parent (MainWindow) for translations
        self._lang = getattr(parent, "_lang", "English")

        self.title(tr("settings", self._lang))
        self.geometry("720x580")
        self.minsize(640, 480)
        self.resizable(True, True)
        self.transient(parent)
        self.lift()

        # ---- Tk variables mirroring config -------------------------
        lang_val = "English"
        if hasattr(config, "get"):
            lang_val = config.get("general.language", "English")
        # Normalize common variants
        lang_norm = {"en": "English", "tr": "Turkish", "english": "English", "turkish": "Turkish"}
        lang_val = lang_norm.get(str(lang_val).strip().lower(), lang_val)
        if lang_val not in ("English", "Turkish"):
            lang_val = "English"
        self._lang_var          = tk.StringVar(value=lang_val)
        theme_val = config.get("general.theme", "dark") if hasattr(config, "get") else getattr(config, "theme", "dark")
        self._theme_var         = tk.StringVar(value=theme_val)
        def _cfg_get(key, default=None):
            if hasattr(config, "get"):
                return config.get(key, default)
            return getattr(config, key.replace(".", "_"), default)

        self._startup_var       = tk.BooleanVar(value=bool(_cfg_get("general.start_with_windows", _cfg_get("general.auto_start_on_boot", False))))
        self._tray_var          = tk.BooleanVar(value=bool(_cfg_get("general.minimize_to_tray", True)))
        self._notif_var         = tk.BooleanVar(value=bool(_cfg_get("general.show_notifications", _cfg_get("general.notification_on_complete", True))))
        _complete_action_val    = str(_cfg_get("general.on_complete_action", "none") or "none").strip().lower()
        self._on_complete_var   = tk.StringVar(value=_complete_action_val if _complete_action_val in ("none", "shutdown", "sleep", "hibernate") else "none")
        dl_dir = _cfg_get("downloads.default_download_dir", _cfg_get("downloads.default_save_path", str(Path.home() / "Downloads")))
        self._dl_dir_var        = tk.StringVar(value=str(dl_dir))
        self._max_conc_var      = tk.IntVar(value=int(_cfg_get("downloads.max_concurrent_downloads", 4)))
        self._max_seg_var       = tk.IntVar(value=int(_cfg_get("downloads.max_segments_per_download", _cfg_get("downloads.segments_per_download", 8))))
        self._auto_start_var    = tk.BooleanVar(value=bool(_cfg_get("downloads.auto_start_downloads", True)))
        
        # Speed limiter - read from new config structure
        self._speed_limit_enabled_var = tk.BooleanVar(value=config.get("downloads.speed_limit_enabled", False) if hasattr(config, "get") else getattr(config, "speed_limit_enabled", False))
        self._speed_limit_var   = tk.StringVar(value=str(config.get("downloads.speed_limit_bytes_per_sec", 0) // 1024 if hasattr(config, "get") else getattr(config, "speed_limit_kbps", 0)))
        
        # Scheduler - read from new config structure
        self._scheduler_enabled_var = tk.BooleanVar(value=config.get("scheduler.enabled", False) if hasattr(config, "get") else getattr(config, "scheduler_enabled", False))
        self._scheduler_start_var = tk.StringVar(value=config.get("scheduler.start_time", "02:00") if hasattr(config, "get") else getattr(config, "scheduler_start_time", "02:00"))
        self._scheduler_stop_var = tk.StringVar(value=config.get("scheduler.stop_time", "06:00") if hasattr(config, "get") else getattr(config, "scheduler_stop_time", "06:00"))
        self._scheduler_limit_speed_var = tk.BooleanVar(value=config.get("scheduler.limit_speed_during_active", False) if hasattr(config, "get") else getattr(config, "scheduler_limit_speed", False))
        self._scheduler_speed_limit_var = tk.StringVar(value=str(config.get("scheduler.active_speed_limit_bytes_per_sec", 512000) // 1024 if hasattr(config, "get") else getattr(config, "scheduler_speed_limit_kbps", 512)))
        # Days of week checkboxes
        self._scheduler_day_vars: dict[str, tk.BooleanVar] = {}
        days_config = config.get("scheduler.days_of_week", ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]) if hasattr(config, "get") else getattr(config, "scheduler_days", ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
        for day in ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]:
            self._scheduler_day_vars[day] = tk.BooleanVar(value=day in days_config)
        
        # Smart Resume - read from new config structure
        sr_config = config.get("smart_resume", {}) if hasattr(config, "get") else {}
        self._sr_enabled_var = tk.BooleanVar(value=sr_config.get("enabled", True))
        self._sr_interval_var = tk.StringVar(value=str(sr_config.get("auto_save_interval_seconds", 10)))
        self._sr_verify_var = tk.BooleanVar(value=sr_config.get("verify_integrity", True))
        self._sr_auto_resume_var = tk.BooleanVar(value=sr_config.get("auto_resume_on_startup", True))
        self._sr_cleanup_var = tk.BooleanVar(value=sr_config.get("cleanup_stale_partials", True))
        self._sr_max_age_var = tk.StringVar(value=str(sr_config.get("max_partial_age_days", 7)))
        self._sr_retry_base_var = tk.StringVar(value=str(sr_config.get("retry_base_delay_seconds", 2.0)))
        self._sr_max_retries_var = tk.StringVar(value=str(sr_config.get("max_retries_per_segment", 5)))
        
        self._proxy_enable_var  = tk.BooleanVar(value=getattr(config, "proxy_enabled", False))
        self._proxy_type_var    = tk.StringVar(value=getattr(config, "proxy_type", "HTTP"))
        self._proxy_host_var    = tk.StringVar(value=getattr(config, "proxy_host", ""))
        self._proxy_port_var    = tk.StringVar(value=str(getattr(config, "proxy_port", 8080)))
        self._proxy_user_var    = tk.StringVar(value=getattr(config, "proxy_user", ""))
        self._proxy_pass_var    = tk.StringVar(value=getattr(config, "proxy_pass", ""))
        self._ua_var            = tk.StringVar(value=getattr(config, "user_agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) FDM/1.0"))
        self._ssl_var           = tk.BooleanVar(value=getattr(config, "ssl_verify", True))
        self._vid_quality_var   = tk.StringVar(value=getattr(config, "video_quality", "best"))
        self._vid_format_var    = tk.StringVar(value=getattr(config, "video_format", "mp4"))
        speed_val = (config.get("video.speed", 1.0)
                     if hasattr(config, "get") else getattr(config, "speed", 1.0))
        try:
            speed_val = float(speed_val)
        except (TypeError, ValueError):
            speed_val = 1.0
        speed_choice = f"{speed_val:g}"
        self._vid_speed_var = tk.StringVar(
            value=speed_choice if speed_choice in ("0.5", "0.75", "1", "1.25", "1.5", "2")
            else "1")
        self._ffmpeg_path_var   = tk.StringVar(value=getattr(config, "ffmpeg_path", "ffmpeg"))
        self._embed_meta_var    = tk.BooleanVar(value=getattr(config, "embed_metadata", True))
        self._embed_thumb_var   = tk.BooleanVar(value=getattr(config, "embed_thumbnail", False))
        self._tv_compat_var     = tk.BooleanVar(
            value=bool(config.get("video.tv_compatible", True))
            if hasattr(config, "get") else getattr(config, "tv_compatible", True))
        self._browser_choice_var = tk.StringVar(value="Chrome")
        self._excl_patterns_var = tk.StringVar(value=getattr(config, "exclusion_patterns", "*.tmp\n*.part"))

        self._ext_vars: dict[str, tk.BooleanVar] = {}

        self._build_ui()

    # ------------------------------------------------------------------
    # Build UI
    # ------------------------------------------------------------------

    def _build_ui(self):
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)

        self._tabs = ctk.CTkTabview(self)
        self._tabs.grid(row=0, column=0, sticky="nsew", padx=12, pady=(12, 0))

        # Use translated tab names consistently for both creation and lookup
        self._tab_general     = tr("general", self._lang)
        self._tab_downloads   = tr("downloads", self._lang)
        self._tab_network     = tr("network", self._lang)
        self._tab_file_types  = tr("file_types", self._lang)
        self._tab_video       = tr("video", self._lang)
        self._tab_scheduler   = tr("scheduler_tab", self._lang)
        self._tab_smart       = tr("smart_resume", self._lang)
        self._tab_browser     = tr("browser_tab", self._lang)
        self._tab_about       = tr("about_tab", self._lang)

        for tab_name in [self._tab_general, self._tab_downloads, self._tab_network,
                         self._tab_file_types, self._tab_video, self._tab_scheduler,
                         self._tab_smart, self._tab_browser, self._tab_about]:
            self._tabs.add(tab_name)

        self._build_general_tab()
        self._build_downloads_tab()
        self._build_network_tab()
        self._build_filetypes_tab()
        self._build_video_tab()
        self._build_scheduler_tab()
        self._build_smart_resume_tab()
        self._build_browser_tab()
        self._build_about_tab()

        # Select initial tab if requested
        if self._initial_tab:
            tab_map = {
                "general": self._tab_general,
                "downloads": self._tab_downloads,
                "network": self._tab_network,
                "file_types": self._tab_file_types,
                "video": self._tab_video,
                "scheduler": self._tab_scheduler,
                "smart_resume": self._tab_smart,
                "browser": self._tab_browser,
                "about": self._tab_about,
            }
            tab_name = tab_map.get(self._initial_tab)
            if tab_name:
                try:
                    self._tabs.set(tab_name)
                except Exception:
                    pass

        # Bottom buttons
        btn_frame = ctk.CTkFrame(self, fg_color="transparent")
        btn_frame.grid(row=1, column=0, sticky="ew", padx=12, pady=(8, 12))
        btn_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkButton(btn_frame, text=tr("save", self._lang),
                      height=36, width=100,
                      fg_color="#2ecc71", hover_color="#27ae60",
                      text_color="white",
                      command=self._save).grid(row=0, column=1, padx=(0, 8))
        ctk.CTkButton(btn_frame, text=tr("cancel", self._lang),
                      height=36, width=100,
                      fg_color=("gray75", "gray35"),
                      command=self.destroy).grid(row=0, column=2)

    # ---- Helpers -------------------------------------------------------

    @staticmethod
    def _tab(tabs, name):
        """Return the frame for a tab, configured for scrollable content."""
        frame = tabs.tab(name)
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)
        return frame

    def _scrollable(self, parent):
        sf = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        sf.grid(row=0, column=0, sticky="nsew")
        sf.grid_columnconfigure(0, weight=1)
        return sf

    def _section(self, parent, text, row):
        ctk.CTkLabel(parent, text=text,
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=("gray30", "gray70")).grid(
            row=row, column=0, columnspan=2, sticky="w",
            padx=4, pady=(14, 4))

    def _row(self, parent, label, widget_or_widgets, row,
             label_width=180):
        ctk.CTkLabel(parent, text=label, width=label_width,
                     anchor="w").grid(row=row, column=0, sticky="w",
                                      padx=4, pady=4)
        if isinstance(widget_or_widgets, (list, tuple)):
            f = ctk.CTkFrame(parent, fg_color="transparent")
            f.grid(row=row, column=1, sticky="ew", pady=4)
            for i, w in enumerate(widget_or_widgets):
                w.grid(row=0, column=i, padx=(0, 4))
        else:
            widget_or_widgets.grid(row=row, column=1, sticky="ew",
                                   padx=(0, 4), pady=4)

    # ------------------------------------------------------------------
    # General Tab
    # ------------------------------------------------------------------

    def _build_general_tab(self):
        frame = self._tab(self._tabs, self._tab_general)
        sf    = self._scrollable(frame)
        sf.grid_columnconfigure(1, weight=1)

        r = 0
        self._section(sf, "Appearance", r); r += 1

        lang_menu = ctk.CTkOptionMenu(sf, variable=self._lang_var,
                                      values=["English", "Turkish", "German",
                                              "French", "Spanish", "Chinese"],
                                      width=180)
        self._row(sf, "Language", lang_menu, r); r += 1

        theme_menu = ctk.CTkOptionMenu(sf, variable=self._theme_var,
                                       values=["dark", "light", "system"],
                                       width=180,
                                       command=self._on_theme_change)
        self._row(sf, "Theme", theme_menu, r); r += 1

        self._section(sf, "Startup", r); r += 1

        cb1 = ctk.CTkCheckBox(sf, text="Start with Windows",
                              variable=self._startup_var)
        cb1.grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        cb2 = ctk.CTkCheckBox(sf, text="Minimize to system tray on close",
                              variable=self._tray_var)
        cb2.grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        self._section(sf, "Notifications", r); r += 1

        cb3 = ctk.CTkCheckBox(sf,
                              text="Show notification when download completes",
                              variable=self._notif_var)
        cb3.grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        complete_menu = ctk.CTkOptionMenu(
            sf, variable=self._on_complete_var,
            values=["none", "shutdown", "sleep", "hibernate"], width=180)
        self._row(sf, tr("on_complete_action", self._lang), complete_menu, r); r += 1

        ctk.CTkLabel(sf, text=tr("on_complete_action_hint", self._lang),
                     font=ctk.CTkFont(size=11),
                     text_color=("gray40", "gray70"),
                     justify="left").grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 4))

    def _on_theme_change(self, value):
        ctk.set_appearance_mode(value)

    # ------------------------------------------------------------------
    # Downloads Tab
    # ------------------------------------------------------------------

    def _build_downloads_tab(self):
        frame = self._tab(self._tabs, self._tab_downloads)
        sf    = self._scrollable(frame)
        sf.grid_columnconfigure(1, weight=1)

        r = 0
        self._section(sf, "Save Location", r); r += 1

        dir_frame = ctk.CTkFrame(sf, fg_color="transparent")
        dir_frame.grid(row=r, column=0, columnspan=2, sticky="ew",
                       padx=4, pady=4)
        dir_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(dir_frame, textvariable=self._dl_dir_var, height=32).grid(
            row=0, column=0, sticky="ew")
        ctk.CTkButton(dir_frame, text="Browse", width=70, height=32,
                      command=self._browse_dl_dir).grid(
            row=0, column=1, padx=(6, 0))
        r += 1

        self._section(sf, "Concurrency", r); r += 1

        conc_frame = ctk.CTkFrame(sf, fg_color="transparent")
        conc_frame.grid(row=r, column=0, columnspan=2, sticky="ew",
                        padx=4, pady=4)
        conc_frame.grid_columnconfigure(0, weight=1)
        self._conc_label = ctk.CTkLabel(conc_frame, text=f"Max concurrent downloads: {self._max_conc_var.get()}")
        self._conc_label.grid(row=0, column=0, sticky="w")
        ctk.CTkSlider(conc_frame, from_=1, to=16,
                      number_of_steps=15,
                      variable=self._max_conc_var,
                      command=lambda v: self._conc_label.configure(
                          text=f"Max concurrent downloads: {int(float(v))}")
                      ).grid(row=1, column=0, sticky="ew", pady=4)
        r += 1

        seg_frame = ctk.CTkFrame(sf, fg_color="transparent")
        seg_frame.grid(row=r, column=0, columnspan=2, sticky="ew",
                       padx=4, pady=4)
        seg_frame.grid_columnconfigure(0, weight=1)
        self._seg_label2 = ctk.CTkLabel(seg_frame, text=f"Max segments per download: {self._max_seg_var.get()}")
        self._seg_label2.grid(row=0, column=0, sticky="w")
        ctk.CTkSlider(seg_frame, from_=1, to=32,
                      number_of_steps=31,
                      variable=self._max_seg_var,
                      command=lambda v: self._seg_label2.configure(
                          text=f"Max segments per download: {int(float(v))}")
                      ).grid(row=1, column=0, sticky="ew", pady=4)
        r += 1

        self._section(sf, tr("behaviour", self._lang), r); r += 1

        ctk.CTkCheckBox(sf, text=tr("auto_start_downloads", self._lang),
                        variable=self._auto_start_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Speed Limiter section
        self._section(sf, tr("speed_limiter", self._lang), r); r += 1

        # Enable checkbox
        ctk.CTkCheckBox(sf, text=tr("speed_limit_enabled", self._lang),
                        variable=self._speed_limit_enabled_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Speed limit value entry
        spd_frame = ctk.CTkFrame(sf, fg_color="transparent")
        spd_frame.grid(row=r, column=0, columnspan=2, sticky="ew",
                       padx=4, pady=4)
        ctk.CTkLabel(spd_frame, text=tr("speed_limit_value", self._lang),
                     width=240, anchor="w").pack(side="left")
        self._speed_limit_entry = ctk.CTkEntry(spd_frame, textvariable=self._speed_limit_var,
                     width=100, height=30)
        self._speed_limit_entry.pack(side="left", padx=(8, 0))
        
        # Global speed limit note
        ctk.CTkLabel(sf, text=tr("speed_limit_global", self._lang),
                     font=ctk.CTkFont(size=11),
                     text_color=("gray40", "gray70")).grid(
            row=r+1, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 4))

    def _browse_dl_dir(self):
        folder = filedialog.askdirectory(
            title="Select default download folder",
            initialdir=self._dl_dir_var.get(),
            parent=self
        )
        if folder:
            self._dl_dir_var.set(folder)

    # ------------------------------------------------------------------
    # Network Tab
    # ------------------------------------------------------------------

    def _build_network_tab(self):
        frame = self._tab(self._tabs, self._tab_network)
        sf    = self._scrollable(frame)
        sf.grid_columnconfigure(1, weight=1)

        r = 0
        self._section(sf, "Proxy", r); r += 1

        cb = ctk.CTkCheckBox(sf, text="Enable proxy",
                             variable=self._proxy_enable_var)
        cb.grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        type_menu = ctk.CTkOptionMenu(sf, variable=self._proxy_type_var,
                                      values=["HTTP", "HTTPS", "SOCKS4",
                                              "SOCKS5"],
                                      width=140)
        self._row(sf, "Proxy type", type_menu, r); r += 1

        host_entry = ctk.CTkEntry(sf, textvariable=self._proxy_host_var,
                                  placeholder_text="127.0.0.1", height=30)
        self._row(sf, "Host", host_entry, r); r += 1

        port_entry = ctk.CTkEntry(sf, textvariable=self._proxy_port_var,
                                  placeholder_text="8080", width=100,
                                  height=30)
        self._row(sf, "Port", port_entry, r); r += 1

        user_entry = ctk.CTkEntry(sf, textvariable=self._proxy_user_var,
                                  height=30)
        self._row(sf, "Username (optional)", user_entry, r); r += 1

        pass_entry = ctk.CTkEntry(sf, textvariable=self._proxy_pass_var,
                                  show="*", height=30)
        self._row(sf, "Password (optional)", pass_entry, r); r += 1

        self._section(sf, "Advanced", r); r += 1

        ua_entry = ctk.CTkEntry(sf, textvariable=self._ua_var, height=30)
        self._row(sf, "User-Agent", ua_entry, r); r += 1

        cb2 = ctk.CTkCheckBox(sf, text="Verify SSL certificates",
                              variable=self._ssl_var)
        cb2.grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)

    # ------------------------------------------------------------------
    # File Types Tab
    # ------------------------------------------------------------------

    def _build_filetypes_tab(self):
        frame = self._tab(self._tabs, self._tab_file_types)
        sf    = self._scrollable(frame)
        sf.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(sf, text="Intercept these file extensions:",
                     font=ctk.CTkFont(weight="bold")).grid(
            row=0, column=0, sticky="w", padx=4, pady=(8, 4))

        ctk.CTkLabel(sf, text="Enable or disable interception per extension.",
                     font=ctk.CTkFont(size=11),
                     text_color=("gray40", "gray60")).grid(
            row=1, column=0, sticky="w", padx=4, pady=(0, 8))

        all_exts = (
            _DEFAULT_VIDEO_EXTS + _DEFAULT_AUDIO_EXTS +
            _DEFAULT_DOCUMENT_EXTS + _DEFAULT_COMPRESSED_EXTS +
            _DEFAULT_PROGRAM_EXTS
        )

        cfg_exts = set(getattr(self.config, "intercept_extensions",
                               set(all_exts)))

        # 4-column grid of checkboxes
        ext_grid = ctk.CTkFrame(sf, fg_color="transparent")
        ext_grid.grid(row=2, column=0, sticky="ew", padx=4)
        for col_i in range(4):
            ext_grid.grid_columnconfigure(col_i, weight=1)

        for idx, ext in enumerate(sorted(all_exts)):
            var = tk.BooleanVar(value=ext in cfg_exts)
            self._ext_vars[ext] = var
            r2, c2 = divmod(idx, 4)
            ctk.CTkCheckBox(ext_grid, text=ext, variable=var,
                            height=24).grid(row=r2, column=c2,
                                            sticky="w", padx=4, pady=2)

        # Exclusion patterns
        excl_row = (len(all_exts) // 4) + 4
        ctk.CTkLabel(sf, text="Exclusion patterns (one per line, glob):",
                     font=ctk.CTkFont(weight="bold")).grid(
            row=excl_row, column=0, sticky="w", padx=4, pady=(14, 4))

        self._excl_text = ctk.CTkTextbox(sf, height=80)
        self._excl_text.grid(row=excl_row + 1, column=0, sticky="ew",
                             padx=4, pady=(0, 8))
        self._excl_text.insert("0.0",
                               getattr(self.config, "exclusion_patterns",
                                       "*.tmp\n*.part"))

    # ------------------------------------------------------------------
    # Video Tab
    # ------------------------------------------------------------------

    def _build_video_tab(self):
        frame = self._tab(self._tabs, self._tab_video)
        sf    = self._scrollable(frame)
        sf.grid_columnconfigure(1, weight=1)

        r = 0
        self._section(sf, "Default Format", r); r += 1

        qual_menu = ctk.CTkOptionMenu(sf, variable=self._vid_quality_var,
                                      values=["best", "1080p", "720p",
                                              "480p", "360p", "worst"],
                                      width=140)
        self._row(sf, "Preferred quality", qual_menu, r); r += 1

        fmt_menu = ctk.CTkOptionMenu(sf, variable=self._vid_format_var,
                                     values=["mp4", "mkv", "webm",
                                             "avi", "mov"],
                                     width=140)
        self._row(sf, "Preferred format", fmt_menu, r); r += 1

        speed_menu = ctk.CTkOptionMenu(
            sf, variable=self._vid_speed_var,
            values=["0.5", "0.75", "1", "1.25", "1.5", "2"], width=140,
        )
        self._row(sf, "Playback speed (x)", speed_menu, r); r += 1

        self._section(sf, "FFmpeg", r); r += 1

        ffmpeg_frame = ctk.CTkFrame(sf, fg_color="transparent")
        ffmpeg_frame.grid(row=r, column=0, columnspan=2, sticky="ew",
                          padx=4, pady=4)
        ffmpeg_frame.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(ffmpeg_frame, textvariable=self._ffmpeg_path_var,
                     height=32).grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(ffmpeg_frame, text="Browse", width=70, height=32,
                      command=self._browse_ffmpeg).grid(
            row=0, column=1, padx=(6, 0))
        ctk.CTkButton(ffmpeg_frame, text="Auto-detect",
                      width=100, height=32,
                      command=self._auto_detect_ffmpeg).grid(
            row=0, column=2, padx=(6, 0))
        r += 1

        self._section(sf, "Metadata & Thumbnails", r); r += 1

        ctk.CTkCheckBox(sf, text="Embed metadata in downloaded files",
                        variable=self._embed_meta_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        ctk.CTkCheckBox(sf, text="Embed thumbnail in audio files",
                        variable=self._embed_thumb_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        self._section(sf, "Compatibility", r); r += 1

        ctk.CTkCheckBox(
            sf,
            text="TV compatible (H.264 + AAC) - plays on TVs via USB",
            variable=self._tv_compat_var,
        ).grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        ctk.CTkLabel(
            sf,
            text="Prefers H.264/AAC source; re-encodes VP9/AV1 videos when needed.",
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray60"),
            justify="left",
        ).grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 4))
        r += 1

        self._section(sf, tr("subtitles", self._lang), r); r += 1

        # Enable subtitles checkbox
        self._sub_enabled_var = tk.BooleanVar(value=self.config.get("video.download_subtitles", False) if hasattr(self.config, "get") else getattr(self.config, "download_subtitles", False))
        ctk.CTkCheckBox(sf, text=tr("subtitle_enabled", self._lang),
                        variable=self._sub_enabled_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Embed subtitles checkbox
        self._sub_embed_var = tk.BooleanVar(value=self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else getattr(self.config, "embed_subtitles", True))
        ctk.CTkCheckBox(sf, text=tr("subtitle_embed", self._lang),
                        variable=self._sub_embed_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Separate file checkbox
        self._sub_separate_var = tk.BooleanVar(value=self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else getattr(self.config, "save_subtitles_separate", True))
        ctk.CTkCheckBox(sf, text=tr("subtitle_separate_file", self._lang),
                        variable=self._sub_separate_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Language selection
        ctk.CTkLabel(sf, text=tr("subtitle_languages", self._lang),
                     font=ctk.CTkFont(size=12, weight="bold"),
                     text_color=("gray30", "gray70")).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=(8, 4))
        r += 1

        sub_langs = [("Turkish", "tr"), ("English", "en"),
                     ("German", "de"), ("French", "fr"),
                     ("Spanish", "es"), ("Japanese", "ja"),
                     ("Chinese", "zh"), ("Arabic", "ar"),
                     ("Russian", "ru"), ("Portuguese", "pt"),
                     ("Italian", "it"), ("Korean", "ko")]
        saved_subs = set(self.config.get("video.subtitle_languages", ["tr", "en"]) if hasattr(self.config, "get") else getattr(self.config, "subtitle_languages", ["tr", "en"]))
        self._sub_vars2: dict[str, tk.BooleanVar] = {}

        sub_grid = ctk.CTkFrame(sf, fg_color="transparent")
        sub_grid.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4)
        for col_i in range(4):
            sub_grid.grid_columnconfigure(col_i, weight=1)

        for idx, (name, code) in enumerate(sub_langs):
            var = tk.BooleanVar(value=code in saved_subs)
            self._sub_vars2[code] = var
            rr, cc = divmod(idx, 4)
            ctk.CTkCheckBox(sub_grid, text=name, variable=var,
                            height=26).grid(row=rr, column=cc,
                                            sticky="w", padx=4, pady=2)

    def _browse_ffmpeg(self):
        path = filedialog.askopenfilename(
            title="Select ffmpeg executable",
            filetypes=[("Executable", "*.exe"), ("All files", "*.*")],
            parent=self
        )
        if path:
            self._ffmpeg_path_var.set(path)

    def _auto_detect_ffmpeg(self):
        found = shutil.which("ffmpeg")
        if found:
            self._ffmpeg_path_var.set(found)
        else:
            from tkinter import messagebox
            messagebox.showinfo("FFmpeg",
                                "FFmpeg not found in PATH.\n"
                                "Download from https://ffmpeg.org/download.html",
                                parent=self)

    # ------------------------------------------------------------------
    # Scheduler Tab
    # ------------------------------------------------------------------

    def _build_scheduler_tab(self):
        frame = self._tab(self._tabs, self._tab_scheduler)
        sf    = self._scrollable(frame)
        sf.grid_columnconfigure(1, weight=1)

        r = 0
        self._section(sf, tr("scheduler_active_hours", self._lang), r); r += 1

        # Enable checkbox
        ctk.CTkCheckBox(sf, text=tr("scheduler_enabled", self._lang),
                        variable=self._scheduler_enabled_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Start time
        start_frame = ctk.CTkFrame(sf, fg_color="transparent")
        start_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        ctk.CTkLabel(start_frame, text=tr("scheduler_start_time", self._lang), width=180, anchor="w").pack(side="left")
        self._start_time_entry = ctk.CTkEntry(start_frame, textvariable=self._scheduler_start_var, width=100, height=30, placeholder_text="HH:MM")
        self._start_time_entry.pack(side="left", padx=(8, 0))
        r += 1

        # Stop time
        stop_frame = ctk.CTkFrame(sf, fg_color="transparent")
        stop_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        ctk.CTkLabel(stop_frame, text=tr("scheduler_stop_time", self._lang), width=180, anchor="w").pack(side="left")
        self._stop_time_entry = ctk.CTkEntry(stop_frame, textvariable=self._scheduler_stop_var, width=100, height=30, placeholder_text="HH:MM")
        self._stop_time_entry.pack(side="left", padx=(8, 0))
        r += 1

        # Days of week
        self._section(sf, tr("scheduler_days", self._lang), r); r += 1

        days_frame = ctk.CTkFrame(sf, fg_color="transparent")
        days_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        day_keys = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        day_labels = [tr(day.lower(), self._lang) for day in day_keys]
        for col_i in range(7):
            days_frame.grid_columnconfigure(col_i, weight=1)
        for idx, (key, label) in enumerate(zip(day_keys, day_labels)):
            ctk.CTkCheckBox(days_frame, text=label, variable=self._scheduler_day_vars[key], height=24).grid(
                row=0, column=idx, padx=4, pady=4)
        r += 1

        # Speed limit during active hours
        self._section(sf, tr("scheduler_limit_speed", self._lang), r); r += 1

        ctk.CTkCheckBox(sf, text=tr("scheduler_limit_speed", self._lang),
                        variable=self._scheduler_limit_speed_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        speed_frame = ctk.CTkFrame(sf, fg_color="transparent")
        speed_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        ctk.CTkLabel(speed_frame, text=tr("scheduler_speed_limit", self._lang), width=240, anchor="w").pack(side="left")
        self._scheduler_speed_entry = ctk.CTkEntry(speed_frame, textvariable=self._scheduler_speed_limit_var, width=100, height=30)
        self._scheduler_speed_entry.pack(side="left", padx=(8, 0))
        r += 1

        # Notes
        ctk.CTkLabel(sf, text=tr("scheduler_note", self._lang),
                     font=ctk.CTkFont(size=11),
                     text_color=("gray40", "gray70")).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=(8, 4))
        r += 1

        ctk.CTkLabel(sf, text=tr("scheduler_speed_note", self._lang),
                     font=ctk.CTkFont(size=11),
                     text_color=("gray40", "gray70")).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=(0, 8))

    # ------------------------------------------------------------------
    # Smart Resume Tab
    # ------------------------------------------------------------------

    def _build_smart_resume_tab(self):
        frame = self._tab(self._tabs, self._tab_smart)
        sf    = self._scrollable(frame)
        sf.grid_columnconfigure(1, weight=1)

        r = 0
        # Enable checkbox
        ctk.CTkCheckBox(sf, text=tr("smart_resume_enabled", self._lang),
                        variable=self._sr_enabled_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Auto-save interval
        interval_frame = ctk.CTkFrame(sf, fg_color="transparent")
        interval_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        ctk.CTkLabel(interval_frame, text=tr("smart_resume_interval", self._lang), width=280, anchor="w").pack(side="left")
        self._sr_interval_entry = ctk.CTkEntry(interval_frame, textvariable=self._sr_interval_var, width=100, height=30)
        self._sr_interval_entry.pack(side="left", padx=(8, 0))
        r += 1

        # Verify integrity
        ctk.CTkCheckBox(sf, text=tr("smart_resume_verify", self._lang),
                        variable=self._sr_verify_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Auto-resume on startup
        ctk.CTkCheckBox(sf, text=tr("smart_resume_auto_resume", self._lang),
                        variable=self._sr_auto_resume_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Cleanup stale partials
        ctk.CTkCheckBox(sf, text=tr("smart_resume_cleanup", self._lang),
                        variable=self._sr_cleanup_var).grid(
            row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        r += 1

        # Max partial age
        max_age_frame = ctk.CTkFrame(sf, fg_color="transparent")
        max_age_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        ctk.CTkLabel(max_age_frame, text=tr("smart_resume_max_age", self._lang), width=280, anchor="w").pack(side="left")
        self._sr_max_age_entry = ctk.CTkEntry(max_age_frame, textvariable=self._sr_max_age_var, width=100, height=30)
        self._sr_max_age_entry.pack(side="left", padx=(8, 0))
        r += 1

        # Retry base delay
        retry_frame = ctk.CTkFrame(sf, fg_color="transparent")
        retry_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        ctk.CTkLabel(retry_frame, text=tr("smart_resume_retry_base", self._lang), width=280, anchor="w").pack(side="left")
        self._sr_retry_base_entry = ctk.CTkEntry(retry_frame, textvariable=self._sr_retry_base_var, width=100, height=30)
        self._sr_retry_base_entry.pack(side="left", padx=(8, 0))
        r += 1

        # Max retries per segment
        max_retries_frame = ctk.CTkFrame(sf, fg_color="transparent")
        max_retries_frame.grid(row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        ctk.CTkLabel(max_retries_frame, text=tr("smart_resume_max_retries", self._lang), width=280, anchor="w").pack(side="left")
        self._sr_max_retries_entry = ctk.CTkEntry(max_retries_frame, textvariable=self._sr_max_retries_var, width=100, height=30)
        self._sr_max_retries_entry.pack(side="left", padx=(8, 0))
        r += 1

    # ------------------------------------------------------------------
    # About Tab
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Browser Tab
    # ------------------------------------------------------------------

    def _build_browser_tab(self):
        frame = self._tab(self._tabs, self._tab_browser)
        sf = self._scrollable(frame)
        r = 0

        self._section(sf, tr("browser_tab", self._lang), r); r += 1

        btn_row = ctk.CTkFrame(sf, fg_color="transparent")
        btn_row.grid(row=r, column=0, columnspan=2, sticky="w", padx=4, pady=4)
        ctk.CTkButton(
            btn_row, text=tr("browser_install", self._lang),
            fg_color="#2ecc71", hover_color="#27ae60", text_color="white",
            command=self._install_browser_extension,
        ).pack(side="left", padx=(0, 8))
        ctk.CTkButton(
            btn_row, text=tr("browser_uninstall", self._lang),
            command=self._uninstall_browser_extension,
        ).pack(side="left")
        r += 1

        menu = ctk.CTkOptionMenu(
            sf, variable=self._browser_choice_var,
            values=["Chrome", "Opera", "Firefox"], width=200,
            command=lambda _value: self._update_browser_steps(),
        )
        self._row(sf, tr("browser_choose", self._lang), menu, r); r += 1

        self._browser_steps = ctk.CTkTextbox(sf, height=320, wrap="word")
        self._browser_steps.grid(
            row=r, column=0, columnspan=2, sticky="ew", padx=4, pady=4)
        r += 1

        self._update_browser_steps()

    def _update_browser_steps(self):
        key = {
            "Chrome": "browser_steps_chrome",
            "Opera": "browser_steps_opera",
            "Firefox": "browser_steps_firefox",
        }.get(self._browser_choice_var.get(), "browser_steps_chrome")
        self._browser_steps.configure(state="normal")
        self._browser_steps.delete("1.0", "end")
        self._browser_steps.insert("1.0", tr(key, self._lang))
        self._browser_steps.configure(state="disabled")

    def _install_browser_extension(self):
        from tkinter import messagebox

        try:
            from src.browser.installer import install
            install()
        except Exception as exc:
            messagebox.showerror(
                tr("browser_tab", self._lang), str(exc), parent=self)
            return
        messagebox.showinfo(
            tr("browser_tab", self._lang),
            tr("browser_installed", self._lang), parent=self)

    def _uninstall_browser_extension(self):
        from tkinter import messagebox

        try:
            from src.browser.installer import uninstall
            uninstall()
        except Exception as exc:
            messagebox.showerror(
                tr("browser_tab", self._lang), str(exc), parent=self)
            return
        messagebox.showinfo(
            tr("browser_tab", self._lang),
            tr("browser_removed", self._lang), parent=self)

    def _build_about_tab(self):
        frame = self._tab(self._tabs, self._tab_about)
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        inner = ctk.CTkFrame(frame, fg_color="transparent")
        inner.place(relx=0.5, rely=0.5, anchor="center")

        ctk.CTkLabel(inner, text="Free Download Manager",
                     font=ctk.CTkFont(size=22, weight="bold")).pack(pady=(0, 4))
        ctk.CTkLabel(inner, text="Version 1.0.0",
                     font=ctk.CTkFont(size=13)).pack()
        ctk.CTkLabel(inner,
                     text="Fast, multi-segment, open-source download manager\n"
                          "with video download support.",
                     font=ctk.CTkFont(size=12),
                     text_color=("gray30", "gray70"),
                     justify="center").pack(pady=(8, 4))

        ctk.CTkLabel(inner, text="Licensed under GPLv3",
                     font=ctk.CTkFont(size=11),
                     text_color=("gray40", "gray60")).pack(pady=2)

        ctk.CTkButton(inner, text="🌐  GitHub Repository",
                      fg_color="transparent",
                      border_width=1,
                      command=lambda: self._open_url(
                          "https://github.com/your-org/free-download-manager")
                      ).pack(pady=(12, 4))

        ctk.CTkButton(inner, text="📋  View License",
                      fg_color="transparent",
                      border_width=1,
                      command=lambda: self._open_url(
                          "https://www.gnu.org/licenses/gpl-3.0.html")
                      ).pack(pady=4)

    def _open_url(self, url: str):
        import webbrowser
        webbrowser.open(url)

    # ------------------------------------------------------------------
    # Save
    # ------------------------------------------------------------------

    def _save(self):
        cfg = self.config

        lang_val = self._lang_var.get()
        # General
        cfg.language           = lang_val
        cfg.theme              = self._theme_var.get()
        cfg.on_complete_action = self._on_complete_var.get()
        cfg.start_with_windows = self._startup_var.get()
        cfg.minimize_to_tray   = self._tray_var.get()
        cfg.notifications      = self._notif_var.get()

        if hasattr(cfg, "set"):
            cfg.set("general.language", lang_val)
            cfg.set("general.theme", self._theme_var.get())
            cfg.set("general.start_with_windows", self._startup_var.get())
            cfg.set("general.auto_start_on_boot", self._startup_var.get())
            cfg.set("general.minimize_to_tray", self._tray_var.get())
            cfg.set("general.show_notifications", self._notif_var.get())
            cfg.set("general.on_complete_action", self._on_complete_var.get())
            cfg.set("downloads.default_download_dir", self._dl_dir_var.get())
            cfg.set("downloads.default_save_path", self._dl_dir_var.get())

        # Downloads
        cfg.default_download_dir = self._dl_dir_var.get()
        cfg.max_concurrent       = int(self._max_conc_var.get())
        cfg.max_segments         = int(self._max_seg_var.get())
        cfg.auto_start           = self._auto_start_var.get()
        if hasattr(cfg, "set"):
            cfg.set("downloads.max_concurrent_downloads", int(self._max_conc_var.get()))
            cfg.set("downloads.max_segments_per_download", int(self._max_seg_var.get()))
            cfg.set("downloads.segments_per_download", int(self._max_seg_var.get()))
            cfg.set("downloads.auto_start_downloads", self._auto_start_var.get())
        
        # Speed limiter - save to new config structure
        if hasattr(cfg, "set"):
            cfg.set("downloads.speed_limit_enabled", self._speed_limit_enabled_var.get())
            try:
                speed_kbps = int(self._speed_limit_var.get())
            except ValueError:
                speed_kbps = 0
            cfg.set("downloads.speed_limit_bytes_per_sec", speed_kbps * 1024)

        # Scheduler - save to new config structure
        if hasattr(cfg, "set"):
            cfg.set("scheduler.enabled", self._scheduler_enabled_var.get())
            cfg.set("scheduler.start_time", self._scheduler_start_var.get())
            cfg.set("scheduler.stop_time", self._scheduler_stop_var.get())
            cfg.set("scheduler.limit_speed_during_active", self._scheduler_limit_speed_var.get())
            try:
                scheduler_speed_kbps = int(self._scheduler_speed_limit_var.get())
            except ValueError:
                scheduler_speed_kbps = 512
            cfg.set("scheduler.active_speed_limit_bytes_per_sec", scheduler_speed_kbps * 1024)
            # Days of week
            selected_days = [day for day, var in self._scheduler_day_vars.items() if var.get()]
            cfg.set("scheduler.days_of_week", selected_days)

        # Network
        cfg.proxy_enabled = self._proxy_enable_var.get()
        cfg.proxy_type    = self._proxy_type_var.get()
        cfg.proxy_host    = self._proxy_host_var.get()
        try:
            cfg.proxy_port = int(self._proxy_port_var.get())
        except ValueError:
            cfg.proxy_port = 8080
        cfg.proxy_user   = self._proxy_user_var.get()
        cfg.proxy_pass   = self._proxy_pass_var.get()
        cfg.user_agent   = self._ua_var.get()
        cfg.ssl_verify   = self._ssl_var.get()

        # File types
        cfg.intercept_extensions = {ext for ext, var in self._ext_vars.items()
                                     if var.get()}
        cfg.exclusion_patterns   = self._excl_text.get("0.0", "end").strip()

        # Video
        cfg.video_quality   = self._vid_quality_var.get()
        cfg.video_format    = self._vid_format_var.get()
        cfg.ffmpeg_path     = self._ffmpeg_path_var.get()
        cfg.embed_metadata  = self._embed_meta_var.get()
        cfg.embed_thumbnail = self._embed_thumb_var.get()
        if hasattr(self, "_sub_vars2"):
            cfg.subtitle_languages = [c for c, v in self._sub_vars2.items()
                                      if v.get()]
        
        # Subtitles - save to new config structure
        if hasattr(cfg, "set"):
            cfg.set("video.download_subtitles", self._sub_enabled_var.get())
            cfg.set("video.embed_subtitles", self._sub_embed_var.get())
            cfg.set("video.save_subtitles_separate", self._sub_separate_var.get())
            cfg.set("video.subtitle_languages", [c for c, v in self._sub_vars2.items() if v.get()])
            cfg.set("video.tv_compatible", self._tv_compat_var.get())
            try:
                cfg.set("video.speed", float(self._vid_speed_var.get()))
            except ValueError:
                cfg.set("video.speed", 1.0)

        # Smart Resume - save to new config structure
        if hasattr(cfg, "set"):
            cfg.set("smart_resume.enabled", self._sr_enabled_var.get())
            try:
                cfg.set("smart_resume.auto_save_interval_seconds", int(self._sr_interval_var.get()))
            except ValueError:
                cfg.set("smart_resume.auto_save_interval_seconds", 10)
            cfg.set("smart_resume.verify_integrity", self._sr_verify_var.get())
            cfg.set("smart_resume.auto_resume_on_startup", self._sr_auto_resume_var.get())
            cfg.set("smart_resume.cleanup_stale_partials", self._sr_cleanup_var.get())
            try:
                cfg.set("smart_resume.max_partial_age_days", int(self._sr_max_age_var.get()))
            except ValueError:
                cfg.set("smart_resume.max_partial_age_days", 7)
            try:
                cfg.set("smart_resume.retry_base_delay_seconds", float(self._sr_retry_base_var.get()))
            except ValueError:
                cfg.set("smart_resume.retry_base_delay_seconds", 2.0)
            try:
                cfg.set("smart_resume.max_retries_per_segment", int(self._sr_max_retries_var.get()))
            except ValueError:
                cfg.set("smart_resume.max_retries_per_segment", 5)

        # Persist to disk if config supports it
        if hasattr(cfg, "save"):
            try:
                cfg.save()
            except Exception:
                pass

        self.destroy()
