"""
Main Window - FDM primary GUI built with customtkinter.
Modern dark/light themed download manager interface.
"""
import customtkinter as ctk
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import asyncio
from pathlib import Path
from typing import Optional
import time
import sys
import os
import re
from src.utils.i18n import tr
from src.utils.power import execute_completion_action, windows_is_light_theme

# ---------------------------------------------------------------------------
# Drag & Drop support (tkinterdnd2)
# ---------------------------------------------------------------------------
try:
    import tkinterdnd2
    _DND_AVAILABLE = True
except ImportError:
    _DND_AVAILABLE = False

# ---------------------------------------------------------------------------
# Optional tray support (pystray + Pillow)
# ---------------------------------------------------------------------------
try:
    import pystray
    from PIL import Image as PILImage, ImageDraw
    _TRAY_AVAILABLE = True
except ImportError:
    _TRAY_AVAILABLE = False


class MainWindow(ctk.CTk):
    """Primary application window for Free Download Manager."""

    APP_TITLE = "Free Download Manager"
    WIN_WIDTH = 1300
    WIN_HEIGHT = 720
    MIN_WIDTH = 1300
    MIN_HEIGHT = 720

    # Treeview column definitions: (id, header, width, anchor)
    _COLUMNS = [
        ("filename",  "Filename",   320, "w"),
        ("size",      "Size",       80,  "e"),
        ("progress",  "Progress",   100, "center"),
        ("speed",     "Speed",      90,  "e"),
        ("eta",       "ETA",        70,  "e"),
        ("status",    "Status",     90,  "center"),
        ("category",  "Category",   80,  "center"),
    ]

    _CATEGORIES = [
        ("All Downloads", "all"),
        ("🎬  Videos",     "video"),
        ("🎵  Music",      "audio"),
        ("📄  Documents",  "document"),
        ("📦  Compressed", "compressed"),
        ("💻  Programs",   "program"),
        ("🔗  Other",      "other"),
    ]

    def _get_lang(self) -> str:
        if hasattr(self.config, "get"):
            val = self.config.get("general.language", "English")
        else:
            val = getattr(self.config, "language", "English")
        norm = {"en": "English", "tr": "Turkish", "english": "English", "turkish": "Turkish"}
        val = norm.get(str(val).strip().lower(), val)
        return val if val in ("English", "Turkish") else "English"

    def __init__(self, config):
        super().__init__()
        self.config = config
        self._lang = self._get_lang()
        self._active_category = "all"
        self._tray_icon = None
        self._tray_thread = None
        self._is_closing = False
        self._had_active_download = False
        self._completion_action_done = False
        self._system_theme_mode = None
        self._download_rows = {}   # task_id -> iid in treeview
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        self._CATEGORIES = [
            (tr("all_downloads", self._lang), "all"),
            (tr("videos", self._lang),        "video"),
            (tr("music", self._lang),         "audio"),
            (tr("documents", self._lang),     "document"),
            (tr("compressed", self._lang),    "compressed"),
            (tr("programs", self._lang),      "program"),
            (tr("other", self._lang),         "other"),
        ]

        self._COLUMNS = [
            ("filename",  tr("filename", self._lang),   320, "w"),
            ("size",      tr("size", self._lang),       100, "center"),
            ("progress",  tr("progress", self._lang),   100, "center"),
            ("speed",     tr("speed", self._lang),      90,  "e"),
            ("eta",       tr("eta", self._lang),        70,  "e"),
            ("status",    tr("status", self._lang),     90,  "center"),
            ("category",  tr("category", self._lang),   80,  "center"),
        ]

        ctk.set_appearance_mode(getattr(config, "theme", "dark"))
        ctk.set_default_color_theme("blue")

        self._configure_window()
        self._build_ui()
        self.setup_tray()
        self.protocol("WM_DELETE_WINDOW", self.on_closing)

        # Kick off a background event-loop thread for async helpers
        self._start_async_loop()

        # Initialize DownloadManagerService
        from src.core.download_service import DownloadManagerService
        self.config.download_queue = DownloadManagerService(self.config, self._loop)

        # Periodic UI refresh
        self._schedule_refresh()

        # Follow Windows light/dark theme when theme == "system"
        self._sync_theme_to_windows()
        self._schedule_theme_sync()

        # Browser capture listener (Chrome extension -> video dialog)
        self._browser_listener = None
        try:
            from src.browser.listener import BrowserListener
            self._browser_listener = BrowserListener(self._on_browser_capture)
            self._browser_listener.start()
        except Exception:
            pass

        # Clipboard monitoring for auto-detect
        self._last_clipboard = ""
        self._clipboard_popup = None
        self._popup_current_url = ""
        try:
            import ctypes
            self._last_clip_seq = ctypes.windll.user32.GetClipboardSequenceNumber()
        except Exception:
            self._last_clip_seq = None
        self._start_clipboard_monitor()

        # Drag & Drop initialization
        self._setup_drag_and_drop()

        # Smart Resume initialization (after event loop is running)
        self.after(500, self._init_smart_resume)

    # ------------------------------------------------------------------
    # Window setup
    # ------------------------------------------------------------------

    def _configure_window(self):
        self.title(self.APP_TITLE)
        self.geometry(f"{self.WIN_WIDTH}x{self.WIN_HEIGHT}")
        self.minsize(self.MIN_WIDTH, self.MIN_HEIGHT)

        # Try to set a window icon (same artwork as exe/tray icon)
        icon_path = self._app_icon_path("fdm_icon.ico")
        if icon_path is not None:
            try:
                self.iconbitmap(str(icon_path))
            except Exception:
                pass

        # Main grid: toolbar row=0, content row=1, statusbar row=2
        self.grid_rowconfigure(0, weight=0)  # toolbar - fixed height
        self.grid_rowconfigure(1, weight=1)  # content - expands
        self.grid_rowconfigure(2, weight=0)  # statusbar - fixed height
        self.grid_columnconfigure(0, weight=1)

    # ------------------------------------------------------------------
    # Drag & Drop setup
    # ------------------------------------------------------------------

    def _setup_drag_and_drop(self):
        """Enable drag & drop for URLs and files onto the main window."""
        if not _DND_AVAILABLE:
            return

        try:
            # Enable DnD on this tkinter root
            tkinterdnd2.TkinterDnD._require(self)

            # Register the main window as a drop target for text/URI lists and files
            self.drop_target_register(tkinterdnd2.DND_TEXT, tkinterdnd2.DND_FILES)
            self.dnd_bind("<<Drop>>", self._on_drop)
            self.dnd_bind("<<DragEnter>>", self._on_drag_enter)
            self.dnd_bind("<<DragLeave>>", self._on_drag_leave)

            # Also register the content frame and treeview for better drop coverage
            self.after(100, self._register_child_drop_targets)

            self._dnd_active = False
        except Exception as e:
            print(f"Drag & Drop setup failed: {e}")

    def _register_child_drop_targets(self):
        """Register drop targets on child widgets after they're created."""
        if not _DND_AVAILABLE:
            return
        try:
            # Register content frame (covers sidebar + download list area)
            if hasattr(self, "_content_frame"):
                self._content_frame.drop_target_register(tkinterdnd2.DND_TEXT, tkinterdnd2.DND_FILES)
                self._content_frame.dnd_bind("<<Drop>>", self._on_drop)
                self._content_frame.dnd_bind("<<DragEnter>>", self._on_drag_enter)
                self._content_frame.dnd_bind("<<DragLeave>>", self._on_drag_leave)

            # Register treeview for drops directly on the list
            if hasattr(self, "_tree"):
                self._tree.drop_target_register(tkinterdnd2.DND_TEXT, tkinterdnd2.DND_FILES)
                self._tree.dnd_bind("<<Drop>>", self._on_drop)
                self._tree.dnd_bind("<<DragEnter>>", self._on_drag_enter)
                self._tree.dnd_bind("<<DragLeave>>", self._on_drag_leave)
        except Exception as e:
            print(f"Child drop target registration failed: {e}")

    def _on_drag_enter(self, event):
        """Visual feedback when dragging over the window."""
        self._dnd_active = True
        self._show_drop_indicator()

    def _on_drag_leave(self, event):
        """Remove visual feedback when drag leaves the window."""
        self._dnd_active = False
        self._hide_drop_indicator()

    def _on_drop(self, event):
        """Handle dropped URLs or files."""
        self._dnd_active = False
        self._hide_drop_indicator()

        # Get dropped data
        data = event.data
        if not data:
            return

        # Parse dropped data - can be URLs, file paths, or both
        items = self._parse_drop_data(data)
        if not items:
            return

        # Process each item
        for item in items:
            if self._is_valid_url(item):
                # It's a URL - add as download
                self._quick_download(item)
            elif os.path.exists(item):
                # It's a local file path
                if item.lower().endswith(".url"):
                    # Windows Internet Shortcut (.url file) - extract URL
                    url = self._extract_url_from_shortcut(item)
                    if url:
                        self._quick_download(url)
                    else:
                        self._status_msg.configure(text=f"Could not extract URL from {os.path.basename(item)}")
                else:
                    # Other local files - not supported for download, show message
                    self._status_msg.configure(text=f"Local files not supported: {os.path.basename(item)}")
            else:
                # Might be a URL without protocol, try adding https://
                if self._is_valid_url("https://" + item):
                    self._quick_download("https://" + item)

        self.refresh_list()

    def _parse_drop_data(self, data: str) -> list[str]:
        """Parse drop data into a list of URLs/file paths."""
        items = []

        # tkinterdnd2 returns data in various formats:
        # - File paths: {C:\path\to\file} or C:\path\to\file
        # - Text/URLs: http://example.com or multiple lines
        # - URI list: text/uri-list format (one per line, # comments)

        # Remove curly braces from file paths
        data = data.strip()

        # Split by newlines (multiple items)
        lines = data.split("\n")
        for line in lines:
            line = line.strip().strip("{}")
            # Skip URI list comments
            if line.startswith("#"):
                continue
            if line:
                items.append(line)

        # Also handle space-separated URLs (some browsers)
        if len(items) == 1 and " " in items[0]:
            # Check if it's multiple URLs separated by spaces
            parts = items[0].split()
            if all(self._is_valid_url(p) or os.path.exists(p) for p in parts):
                items = parts

        return items

    def _is_valid_url(self, text: str) -> bool:
        """Check if text is a valid URL."""
        url_pattern = re.compile(
            r'^(?:http|https|ftp)://'  # protocol
            r'(?:\S+(?::\S*)?@)?'       # authentication
            r'(?:'
            r'(?:[1-9]\d?|1\d\d|2[01]\d|22[0-3])'  # IP address
            r'(?:\.(?:1?\d{1,2}|2[0-4]\d|25[0-5])){2}'
            r'(?:\.(?:[0-9]\d?|1\d\d|2[0-4]\d|25[0-5]))'
            r'|'
            r'(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,}'    # domain
            r')'
            r'(?::\d{2,5})?'          # port
            r'(?:/\S*)?$'             # path
        )
        return bool(url_pattern.match(text))

    def _extract_url_from_shortcut(self, filepath: str) -> Optional[str]:
        """Extract URL from a Windows .url Internet Shortcut file."""
        try:
            import configparser
            config = configparser.ConfigParser()
            config.read(filepath, encoding="utf-8")
            # .url files typically have [InternetShortcut] section with URL key
            if config.has_section("InternetShortcut"):
                return config.get("InternetShortcut", "URL", fallback="")
            # Some .url files might have the URL in DEFAULT section
            if config.has_option("DEFAULT", "URL"):
                return config.get("DEFAULT", "URL")
        except Exception:
            pass
        return None

    def _show_drop_indicator(self):
        """Show a visual drop indicator overlay."""
        if hasattr(self, "_drop_indicator") and self._drop_indicator:
            return
        try:
            self._drop_indicator = ctk.CTkFrame(
                self,
                corner_radius=16,
                fg_color=("#2ecc71", "#27ae60"),
                border_width=2,
                border_color=("#27ae60", "#2ecc71")
            )
            self._drop_indicator.place(relx=0.5, rely=0.5, anchor="center")

            label = ctk.CTkLabel(
                self._drop_indicator,
                text=tr("drag_drop_active", self._lang),
                font=ctk.CTkFont(size=20, weight="bold"),
                text_color="white",
                padx=40,
                pady=20
            )
            label.pack()
        except Exception:
            self._drop_indicator = None

    def _hide_drop_indicator(self):
        """Hide the drop indicator overlay."""
        if hasattr(self, "_drop_indicator") and self._drop_indicator:
            try:
                self._drop_indicator.destroy()
            except Exception:
                pass
            self._drop_indicator = None

    def _init_smart_resume(self):
        """Initialize smart resume on the download engine."""
        try:
            queue = getattr(self.config, "download_queue", None)
            if queue and hasattr(queue, "_engine"):
                engine = queue._engine
                if hasattr(engine, "init_smart_resume"):
                    # Run in the background loop
                    asyncio.run_coroutine_threadsafe(
                        engine.init_smart_resume(),
                        self._loop
                    )
        except Exception as e:
            print(f"Smart Resume init failed: {e}")

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self):
        self._build_toolbar()

        # Content area: sidebar (col 0) + download list (col 1)
        self._content_frame = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        self._content_frame.grid(row=1, column=0, sticky="nsew")
        self._content_frame.grid_rowconfigure(0, weight=1)
        self._content_frame.grid_columnconfigure(1, weight=1)

        self._build_sidebar()
        self._build_download_list()
        self._build_statusbar()

    # ---- Toolbar -------------------------------------------------------

    def _build_toolbar(self):
        toolbar = ctk.CTkFrame(self, corner_radius=0, height=48,
                               fg_color=("gray85", "gray20"))
        toolbar.grid(row=0, column=0, sticky="ew")
        toolbar.grid_propagate(False)

        # Inner frame for buttons - use pack for reliable button layout
        btn_frame = ctk.CTkFrame(toolbar, fg_color="transparent")
        btn_frame.pack(side="left", fill="y", padx=4, pady=6)

        btn_defs = [
            (tr("add_url", self._lang),    self.add_download_dialog, "green"),
            (tr("import_urls", self._lang), self._on_import_urls,    "green"),
            (tr("resume", self._lang),     self._on_resume,          "blue"),
            (tr("pause", self._lang),      self._on_pause,           "blue"),
            (tr("delete", self._lang),     self._on_delete,          "red"),
            (tr("queue", self._lang),      self._on_queue,           None),
            (tr("scheduler", self._lang),  self._on_scheduler,       None),
            (tr("options", self._lang),    self._on_options,         None),
            (tr("about", self._lang),      self._on_about,           None),
        ]

        self._toolbar_buttons = []
        for label, cmd, color in btn_defs:
            kw = {"text": label, "command": cmd, "height": 36,
                  "font": ctk.CTkFont(size=12)}
            if color == "green":
                kw["fg_color"] = "#2ecc71"
                kw["hover_color"] = "#27ae60"
                kw["text_color"] = "white"
            elif color == "red":
                kw["fg_color"] = "#e74c3c"
                kw["hover_color"] = "#c0392b"
                kw["text_color"] = "white"

            btn = ctk.CTkButton(btn_frame, **kw)
            btn.pack(side="left", padx=4)
            self._toolbar_buttons.append(btn)

    # ---- Sidebar -------------------------------------------------------

    def _build_sidebar(self):
        sidebar = ctk.CTkFrame(self._content_frame, width=180, corner_radius=0,
                               fg_color=("gray90", "gray17"))
        sidebar.grid(row=0, column=0, sticky="ns")
        sidebar.grid_propagate(False)

        self._cat_header = ctk.CTkLabel(sidebar, text=tr("categories", self._lang),
                                        font=ctk.CTkFont(size=11, weight="bold"),
                                        text_color=("gray40", "gray60"))
        self._cat_header.pack(pady=(14, 6), padx=12, anchor="w")

        self._cat_buttons = {}
        for label, cat_id in self._CATEGORIES:
            btn = ctk.CTkButton(
                sidebar,
                text=label,
                anchor="w",
                height=34,
                corner_radius=6,
                fg_color="transparent",
                hover_color=("gray80", "gray28"),
                text_color=("gray10", "gray90"),
                font=ctk.CTkFont(size=13),
                command=lambda c=cat_id: self._filter_category(c),
            )
            btn.pack(fill="x", padx=8, pady=2)
            self._cat_buttons[cat_id] = btn

        self._filter_category("all")

    def _filter_category(self, cat_id: str):
        self._active_category = cat_id
        for cid, btn in self._cat_buttons.items():
            if cid == cat_id:
                btn.configure(fg_color=("gray75", "gray32"))
            else:
                btn.configure(fg_color="transparent")
        self.refresh_list()

    # ---- Download list -------------------------------------------------

    def _build_download_list(self):
        frame = ctk.CTkFrame(self._content_frame, corner_radius=0,
                             fg_color="transparent")
        frame.grid(row=0, column=1, sticky="nsew", padx=(2, 0))
        frame.grid_rowconfigure(0, weight=1)
        frame.grid_columnconfigure(0, weight=1)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("FDM.Treeview",
                        background="#1c1c1c",
                        foreground="#e0e0e0",
                        rowheight=28,
                        fieldbackground="#1c1c1c",
                        borderwidth=0)
        style.configure("FDM.Treeview.Heading",
                        background="#2a2a2a",
                        foreground="#aaaaaa",
                        relief="flat",
                        font=("Segoe UI", 9, "bold"))
        style.map("FDM.Treeview",
                  background=[("selected", "#1a5276")],
                  foreground=[("selected", "#ffffff")])
        style.map("FDM.Treeview.Heading",
                  background=[("active", "#333333")])

        col_ids = [c[0] for c in self._COLUMNS]
        self._tree = ttk.Treeview(frame, columns=col_ids, show="headings",
                                  style="FDM.Treeview", selectmode="extended")

        for col_id, header, width, anchor in self._COLUMNS:
            self._tree.heading(col_id, text=header,
                               command=lambda c=col_id: self._sort_by(c))
            self._tree.column(col_id, width=width, anchor=anchor,
                              stretch=(col_id == "filename"))

        # Tags for row colors
        self._tree.tag_configure("downloading", foreground="#2196F3")
        self._tree.tag_configure("complete",    foreground="#4CAF50")
        self._tree.tag_configure("error",       foreground="#F44336")
        self._tree.tag_configure("paused",      foreground="#FFC107")
        self._tree.tag_configure("queued",      foreground="#9E9E9E")

        vsb = ttk.Scrollbar(frame, orient="vertical",
                            command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)

        self._tree.grid(row=0, column=0, sticky="nsew")
        # Keep ref but hide until there are items
        self._vsb = vsb
        self._vsb.grid(row=0, column=1, sticky="ns")
        self._vsb.grid_remove()  # hidden until needed

        # Empty state hint label (shown when no downloads)
        self._empty_hint = ctk.CTkLabel(
            frame,
            text=tr("drag_drop_hint", self._lang),
            font=ctk.CTkFont(size=13),
            text_color=("gray50", "gray50")
        )
        self._empty_hint.grid(row=0, column=0, sticky="nsew")

        # Right-click context menu
        self._ctx_menu = tk.Menu(self._tree, tearoff=0,
                                 bg="#2a2a2a", fg="#e0e0e0",
                                 activebackground="#1a5276",
                                 activeforeground="white")
        self._ctx_menu.add_command(label=tr("resume", self._lang),  command=self._on_resume)
        self._ctx_menu.add_command(label=tr("pause", self._lang),   command=self._on_pause)
        self._ctx_menu.add_separator()
        self._ctx_menu.add_command(label=tr("open_file", self._lang),   command=self._open_file)
        self._ctx_menu.add_command(label=tr("open_folder", self._lang), command=self._open_folder)
        self._ctx_menu.add_separator()
        self._ctx_menu.add_command(label=tr("delete", self._lang),  command=self._on_delete)
        self._ctx_menu.add_command(label=tr("copy_url", self._lang), command=self._copy_url)

        self._tree.bind("<Button-3>", self._show_ctx_menu)
        self._tree.bind("<Double-1>", self._on_double_click)

    # ---- Statusbar -----------------------------------------------------

    def _build_statusbar(self):
        bar = ctk.CTkFrame(self, corner_radius=0, height=26,
                           fg_color=("gray80", "gray18"))
        bar.grid(row=2, column=0, sticky="ew")
        bar.grid_propagate(False)

        self._status_speed  = ctk.CTkLabel(bar, text=f"{tr('speed', self._lang)}: 0 KB/s",
                                           font=ctk.CTkFont(size=11))
        self._status_active = ctk.CTkLabel(bar, text=f"{tr('active', self._lang)}: 0",
                                           font=ctk.CTkFont(size=11))
        self._status_done   = ctk.CTkLabel(bar, text=f"{tr('completed', self._lang)}: 0",
                                           font=ctk.CTkFont(size=11))

        self._status_speed.pack(side="left",  padx=12)
        self._status_active.pack(side="left", padx=12)
        self._status_done.pack(side="left",   padx=12)

        self._status_msg = ctk.CTkLabel(bar, text=tr("ready", self._lang),
                                        font=ctk.CTkFont(size=11),
                                        text_color=("gray40", "gray60"))
        self._status_msg.pack(side="right", padx=12)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def add_download_dialog(self):
        """Open the Add Download dialog."""
        try:
            from src.ui.add_download_dialog import AddDownloadDialog
        except ImportError:
            try:
                from ui.add_download_dialog import AddDownloadDialog
            except ImportError:
                messagebox.showinfo("Add Download",
                                    "AddDownloadDialog module not found.\n"
                                    "Paste a URL in the box that will appear.")
                return

        dlg = AddDownloadDialog(self, self.config)
        dlg.grab_set()
        self.wait_window(dlg)

    def _on_browser_capture(self, payload: dict):
        """Called from the listener thread; hop to the UI thread."""
        self.after(0, lambda: self.open_video_download_dialog(payload))

    def open_video_download_dialog(self, payload):
        """Open the video download dialog for a captured URL/payload."""
        url = payload.get("url") if isinstance(payload, dict) else payload
        if not url or not str(url).startswith(("http://", "https://")):
            return
        try:
            from src.ui.video_download_dialog import VideoDownloadDialog
        except ImportError:
            return
        self._restore_window()
        dlg = VideoDownloadDialog(self, self.config, str(url))
        dlg.lift()
        dlg.focus_force()

    def _on_import_urls(self):
        """Import a list of URLs from a text file and add them to the queue."""
        path = filedialog.askopenfilename(
            parent=self,
            title=tr("import_urls_title", self._lang),
            filetypes=[("Text files", "*.txt *.csv *.list"), ("All files", "*.*")],
        )
        if not path:
            return

        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except Exception as e:
            messagebox.showerror("Import", str(e), parent=self)
            return

        urls = []
        for line in lines:
            line = line.strip().strip('"').strip("'")
            if not line or line.startswith("#"):
                continue
            # Allow CSV: take first column if comma/semicolon separated and looks like URL
            if "," in line and not line.startswith(("http://", "https://", "ftp://")):
                line = line.split(",")[0].strip().strip('"').strip("'")
            if ";" in line and not line.startswith(("http://", "https://", "ftp://")):
                line = line.split(";")[0].strip().strip('"').strip("'")
            if line.startswith(("http://", "https://", "ftp://")):
                urls.append(line)

        if not urls:
            messagebox.showinfo(tr("import_urls_title", self._lang),
                                tr("import_urls_none", self._lang), parent=self)
            return

        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            messagebox.showerror("Import", "Download queue not available.", parent=self)
            return

        added = 0
        for url in urls:
            try:
                # Let service auto-detect video sites; pass subtitle settings from config
                subtitles = self.config.get("video.subtitle_languages", ["tr", "en"]) if hasattr(self.config, "get") else ["tr", "en"]
                download_subs = self.config.get("video.download_subtitles", False) if hasattr(self.config, "get") else False
                embed_subtitles = self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else True
                save_subtitles_separate = self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else True
                if not download_subs:
                    subtitles = []
                queue.add_task(
                    url=url,
                    subtitles=subtitles,
                    embed_subtitles=embed_subtitles,
                    save_subtitles_separate=save_subtitles_separate,
                    auto_start=True,
                )
                added += 1
            except Exception:
                pass

        self.refresh_list()
        messagebox.showinfo(
            tr("import_urls_title", self._lang),
            tr("import_urls_success", self._lang).format(count=added),
            parent=self,
        )

    def refresh_list(self):
        """Re-populate the treeview from the download queue."""
        try:
            queue = getattr(self.config, "download_queue", None)
            if queue is None:
                return

            tasks = queue.get_all_tasks()
            all_tasks = list(tasks)
            cat = self._active_category

            # Only tasks matching the active category filter are visible
            if cat != "all":
                tasks = [
                    t for t in tasks
                    if getattr(t, "category", "other") == cat
                ]

            # Remove rows no longer visible (deleted or filtered out)
            existing_ids = set(self._download_rows.keys())
            task_ids = {t.task_id for t in tasks}
            for tid in existing_ids - task_ids:
                try:
                    self._tree.delete(self._download_rows[tid])
                except Exception:
                    pass
                del self._download_rows[tid]

            active_count = 0
            done_count   = 0
            total_speed  = 0.0

            for task in tasks:
                status   = getattr(task, "status", "queued")
                speed    = getattr(task, "speed_bps", 0.0)
                progress = getattr(task, "progress_percent", 0.0)
                size     = getattr(task, "total_size", 0)
                eta_secs = getattr(task, "eta_seconds", None)
                filename = getattr(task, "filename", "Unknown")
                category = getattr(task, "category", "other")

                total_speed += speed if status == "downloading" else 0
                if status == "downloading":
                    active_count += 1
                if status == "complete":
                    done_count += 1

                size_str  = _fmt_size(size) if size else "-"
                prog_str  = f"{progress:.1f}%" if progress else "0%"
                speed_str = _fmt_speed(speed) if speed else "-"
                eta_str   = _fmt_eta(eta_secs) if eta_secs else "-"

                values = (filename, size_str, prog_str,
                          speed_str, eta_str, status, category)

                tag = status if status in ("downloading", "complete",
                                           "error", "paused", "queued") else "queued"

                if task.task_id in self._download_rows:
                    iid = self._download_rows[task.task_id]
                    self._tree.item(iid, values=values, tags=(tag,))
                else:
                    iid = self._tree.insert("", "end", values=values, tags=(tag,))
                    self._download_rows[task.task_id] = iid

            # Update statusbar
            self._status_speed.configure(
                text=f"{tr('speed', self._lang)}: {_fmt_speed(total_speed)}")
            self._status_active.configure(text=f"{tr('active', self._lang)}: {active_count}")
            self._status_done.configure(text=f"{tr('completed', self._lang)}: {done_count}")

            self._check_completion_action(all_tasks)

            # Show / hide vertical scrollbar based on row count
            row_count = len(self._tree.get_children(""))
            if row_count > 0:
                self._vsb.grid()
                if hasattr(self, "_empty_hint") and self._empty_hint:
                    self._empty_hint.grid_remove()
            else:
                self._vsb.grid_remove()
                if hasattr(self, "_empty_hint") and self._empty_hint:
                    self._empty_hint.grid()

        except Exception as exc:
            self._status_msg.configure(text=f"Error: {exc}")

    def on_download_complete(self, task):
        """Called when a download finishes – show a notification."""
        filename = getattr(task, "filename", "Unknown file")
        self._status_msg.configure(
            text=f"✔ {filename} completed")

        try:
            self.after(0, lambda: messagebox.showinfo(
                "Download Complete",
                f"'{filename}' has been downloaded successfully.",
                parent=self
            ))
        except Exception:
            pass

        self.refresh_list()

    # ------------------------------------------------------------------
    # Tray
    # ------------------------------------------------------------------

    @staticmethod
    def _app_icon_path(filename: str = "fdm_icon.ico") -> Optional[Path]:
        """Locate an app icon file in dev or PyInstaller (frozen) mode."""
        candidates = []
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass) / "assets" / filename)
        candidates.append(
            Path(__file__).resolve().parent.parent.parent / "assets" / filename
        )
        for path in candidates:
            if path.exists():
                return path
        return None

    def setup_tray(self):
        """Set up system tray icon if pystray is available."""
        if not _TRAY_AVAILABLE:
            return

        try:
            icon_img = self._make_tray_icon()
            menu = pystray.Menu(
                pystray.MenuItem("Open FDM", self._tray_open, default=True),
                pystray.MenuItem("Add Download", self._tray_add),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Exit", self._tray_exit),
            )
            self._tray_icon = pystray.Icon("FDM", icon_img,
                                           self.APP_TITLE, menu)
            self._tray_thread = threading.Thread(
                target=self._tray_icon.run, daemon=True)
            self._tray_thread.start()
        except Exception:
            self._tray_icon = None

    def _make_tray_icon(self):
        """Use the application icon (same as exe/window) for the tray."""
        for name in ("fdm_icon.ico", "icon.png", "icon_128.png"):
            icon_path = self._app_icon_path(name)
            if icon_path is None:
                continue
            try:
                with PILImage.open(icon_path) as img:
                    resample = getattr(PILImage, "Resampling", PILImage).LANCZOS
                    return img.convert("RGBA").resize((64, 64), resample)
            except Exception:
                continue

        # Fallback: simple coloured icon if no icon file is available.
        size = 64
        img  = PILImage.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse([4, 4, size - 4, size - 4], fill=(46, 204, 113, 255))
        # Down-arrow
        cx = size // 2
        draw.polygon([(cx - 14, 20), (cx + 14, 20),
                       (cx + 14, 36), (cx + 22, 36),
                       (cx, 50),
                       (cx - 22, 36), (cx - 14, 36)],
                     fill=(255, 255, 255, 255))
        return img

    def _tray_open(self, icon=None, item=None):
        self.after(0, self._restore_window)

    def _tray_add(self, icon=None, item=None):
        self.after(0, self.add_download_dialog)

    def _tray_exit(self, icon=None, item=None):
        self._is_closing = True
        if self._tray_icon:
            self._tray_icon.stop()
        self._stop_browser_listener()
        self.after(0, self.destroy)

    def _stop_browser_listener(self):
        listener = getattr(self, "_browser_listener", None)
        if listener is not None:
            try:
                listener.stop()
            except Exception:
                pass
            self._browser_listener = None

    def _restore_window(self):
        self.deiconify()
        self.lift()
        self.focus_force()

    # ------------------------------------------------------------------
    # Window closing
    # ------------------------------------------------------------------

    def on_closing(self):
        minimize_to_tray = getattr(self.config, "minimize_to_tray", True)
        if minimize_to_tray:
            self.withdraw()
            if not self._tray_icon and _TRAY_AVAILABLE:
                self.setup_tray()
            return

        if messagebox.askokcancel("Quit",
                                  "Exit Free Download Manager?\n"
                                  "Active downloads will be paused and resumed on next launch.",
                                  parent=self):
            self._is_closing = True
            if self._tray_icon:
                try:
                    self._tray_icon.stop()
                except Exception:
                    pass
            self._stop_browser_listener()
            self.destroy()

    # ------------------------------------------------------------------
    # Async loop helpers
    # ------------------------------------------------------------------

    def _start_async_loop(self):
        ready = threading.Event()

        def _run():
            self._loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self._loop)
            ready.set()
            self._loop.run_forever()

        t = threading.Thread(target=_run, daemon=True, name="fdm-async")
        t.start()
        ready.wait(timeout=5)

    def run_async(self, coro):
        """Schedule *coro* on the internal async loop."""
        if self._loop is None:
            return
        asyncio.run_coroutine_threadsafe(coro, self._loop)

    # ------------------------------------------------------------------
    # Periodic refresh
    # ------------------------------------------------------------------

    def _schedule_refresh(self):
        if not self._is_closing:
            try:
                self.refresh_list()
            except Exception:
                pass
            self.after(1500, self._schedule_refresh)

    # ------------------------------------------------------------------
    # Completion action (shutdown / sleep / hibernate when queue drains)
    # ------------------------------------------------------------------

    _WORKING_STATUSES = ("queued", "connecting", "downloading", "merging", "pending")

    def _check_completion_action(self, tasks):
        """Fire the configured power action once when a batch finishes.

        "Finished" = we previously saw active work, at least one task is
        complete, and nothing is working or paused anymore. Checked on all
        tasks (not just the visible category filter).
        """
        try:
            statuses = [str(getattr(t, "status", "")).lower() for t in tasks]
        except Exception:
            return
        if any(s in self._WORKING_STATUSES for s in statuses):
            self._had_active_download = True
            self._completion_action_done = False
            return
        if "paused" in statuses:
            return
        if not self._had_active_download or self._completion_action_done:
            return
        if "complete" not in statuses:
            self._had_active_download = False
            return

        if hasattr(self.config, "get"):
            action = self.config.get("general.on_complete_action", "none")
        else:
            action = getattr(self.config, "on_complete_action", "none")
        action = str(action or "none").strip().lower()

        # Mark done even for "none" so enabling the action later does not
        # fire for this already-finished batch.
        self._had_active_download = False
        self._completion_action_done = True
        if action == "none" or not execute_completion_action(action):
            return
        try:
            self._status_msg.configure(
                text=tr("on_complete_action_started", self._lang).format(action=action))
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Windows theme sync (theme == "system")
    # ------------------------------------------------------------------

    def _schedule_theme_sync(self):
        if not self._is_closing:
            self.after(4000, self._schedule_theme_sync)
            try:
                self._sync_theme_to_windows()
            except Exception:
                pass

    def _sync_theme_to_windows(self):
        if hasattr(self.config, "get"):
            theme = self.config.get("general.theme", "dark")
        else:
            theme = getattr(self.config, "theme", "dark")
        if str(theme or "").strip().lower() != "system":
            self._system_theme_mode = None
            return
        is_light = windows_is_light_theme()
        if is_light is None:
            return
        desired = "Light" if is_light else "Dark"
        if desired != self._system_theme_mode:
            ctk.set_appearance_mode(desired)
            self._system_theme_mode = desired

    # ------------------------------------------------------------------
    # Toolbar / menu callbacks
    # ------------------------------------------------------------------

    def _selected_task_ids(self):
        ids = []
        for iid in self._tree.selection():
            # Find task_id by reverse-lookup in _download_rows
            for tid, row_iid in self._download_rows.items():
                if row_iid == iid:
                    ids.append(tid)
                    break
        return ids

    def _on_resume(self):
        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            return
        for tid in self._selected_task_ids():
            try:
                queue.resume_task(tid)
            except Exception:
                pass
        self.refresh_list()

    def _on_pause(self):
        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            return
        for tid in self._selected_task_ids():
            try:
                queue.pause_task(tid)
            except Exception:
                pass
        self.refresh_list()

    def _on_delete(self):
        tids = self._selected_task_ids()
        if not tids:
            return

        choice = {"value": "cancel"}

        dlg = ctk.CTkToplevel(self)
        dlg.title(tr("delete_confirm_title", self._lang))
        dlg.geometry("420x180")
        dlg.resizable(False, False)
        dlg.transient(self)
        dlg.grab_set()
        dlg.lift()

        frm = ctk.CTkFrame(dlg, fg_color="transparent")
        frm.pack(fill="both", expand=True, padx=16, pady=16)

        ctk.CTkLabel(
            frm,
            text=tr("delete_confirm_msg", self._lang),
            wraplength=380,
            justify="left",
        ).pack(anchor="w", pady=(0, 14))

        btns = ctk.CTkFrame(frm, fg_color="transparent")
        btns.pack(fill="x")

        def _set(v):
            choice["value"] = v
            dlg.destroy()

        ctk.CTkButton(btns, text=tr("cancel", self._lang), width=110,
                      fg_color=("gray75", "gray35"), command=lambda: _set("cancel")).pack(side="right", padx=4)
        ctk.CTkButton(btns, text=tr("delete_file_too", self._lang), width=170,
                      fg_color="#e74c3c", hover_color="#c0392b",
                      command=lambda: _set("delete_file")).pack(side="right", padx=4)
        ctk.CTkButton(btns, text=tr("remove_from_list", self._lang), width=170,
                      command=lambda: _set("remove_only")).pack(side="right", padx=4)

        self.wait_window(dlg)
        if choice["value"] == "cancel":
            return

        delete_files = choice["value"] == "delete_file"
        queue = getattr(self.config, "download_queue", None)

        # Build task lookup for file deletion
        task_map = {}
        if queue and hasattr(queue, "get_all_tasks"):
            try:
                for t in queue.get_all_tasks():
                    task_map[getattr(t, "task_id", None)] = t
            except Exception:
                pass

        for tid in tids:
            try:
                task = task_map.get(tid)
                if delete_files and task:
                    self._delete_task_file(task)
                if queue:
                    queue.remove_task(tid)
                iid = self._download_rows.pop(tid, None)
                if iid:
                    self._tree.delete(iid)
            except Exception:
                pass

    def _delete_task_file(self, task) -> bool:
        """Best-effort delete of a task's output file from disk."""
        try:
            save_path = getattr(task, "save_path", "") or ""
            fname = getattr(task, "filename", "") or ""
            dest = Path(save_path) if save_path else None

            candidates = []
            if dest:
                if dest.is_file():
                    candidates.append(dest)
                parent = dest.parent if not dest.is_dir() else dest
                if parent.is_dir():
                    if fname:
                        cand = parent / fname
                        if cand.is_file():
                            candidates.append(cand)
                        stem = Path(fname).stem
                        for ext in [".mp4", ".mp3", ".wav", ".mkv", ".webm", ".m4a"]:
                            alt = parent / f"{stem}{ext}"
                            if alt.is_file():
                                candidates.append(alt)

            seen = set()
            deleted_any = False
            for p in candidates:
                rp = str(p.resolve())
                if rp in seen:
                    continue
                seen.add(rp)
                try:
                    if p.is_file():
                        p.unlink()
                        deleted_any = True
                except Exception:
                    pass
            return deleted_any
        except Exception:
            return False

    def _get_engine(self):
        queue = getattr(self.config, "download_queue", None)
        if not queue:
            return None
        return getattr(queue, "engine", None) or getattr(queue, "_engine", None)

    def _on_queue(self):
        """Show a simple queue/status window for active and waiting downloads."""
        engine = self._get_engine()
        win = ctk.CTkToplevel(self)
        win.title(tr("queue", self._lang))
        win.geometry("720x420")
        win.minsize(560, 320)
        win.transient(self)
        win.lift()

        container = ctk.CTkFrame(win)
        container.pack(fill="both", expand=True, padx=12, pady=12)
        container.grid_rowconfigure(1, weight=1)
        container.grid_columnconfigure(0, weight=1)

        header = ctk.CTkLabel(
            container,
            text=tr("queue", self._lang),
            font=ctk.CTkFont(size=16, weight="bold"),
            anchor="w",
        )
        header.grid(row=0, column=0, sticky="ew", padx=8, pady=(8, 4))

        cols = ("filename", "status", "progress", "speed", "category")
        tree_frame = ctk.CTkFrame(container, fg_color="transparent")
        tree_frame.grid(row=1, column=0, sticky="nsew", padx=8, pady=8)
        tree_frame.grid_rowconfigure(0, weight=1)
        tree_frame.grid_columnconfigure(0, weight=1)

        tree = ttk.Treeview(tree_frame, columns=cols, show="headings", selectmode="browse")
        for col, key, w in [
            ("filename", "filename", 320),
            ("status", "status", 120),
            ("progress", "progress", 100),
            ("speed", "speed", 100),
            ("category", "category", 100),
        ]:
            tree.heading(col, text=tr(key, self._lang))
            tree.column(col, width=w, anchor="w")
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        status_map = {
            "pending": tr("pending", self._lang),
            "queued": tr("queued", self._lang),
            "downloading": tr("downloading", self._lang),
            "paused": tr("paused", self._lang),
            "complete": tr("complete", self._lang),
            "error": tr("error", self._lang),
            "cancelled": tr("cancelled", self._lang),
            "merging": tr("merging", self._lang),
        }

        rows = []
        if engine and hasattr(engine, "tasks"):
            for task in engine.tasks.values():
                st = getattr(task.status, "value", str(task.status))
                if st in ("complete", "cancelled"):
                    continue
                progress = 0
                if getattr(task, "total_size", 0):
                    progress = int((getattr(task, "downloaded", 0) / task.total_size) * 100)
                speed = getattr(task, "speed", 0) or 0
                speed_str = f"{speed / 1024:.0f} KB/s" if speed else "-"
                rows.append((
                    getattr(task, "filename", ""),
                    status_map.get(st, st),
                    f"{progress}%",
                    speed_str,
                    getattr(task, "category", ""),
                    st,
                ))
        order = {"downloading": 0, "merging": 1, "queued": 2, "pending": 3, "paused": 4, "error": 5}
        rows.sort(key=lambda r: order.get(r[5], 9))
        for r in rows:
            tree.insert("", "end", values=r[:5])

        if not rows:
            ctk.CTkLabel(container, text=tr("no_downloads", self._lang),
                         text_color=("gray40", "gray60")).grid(row=2, column=0, sticky="w", padx=8, pady=(0, 8))

        btn_row = ctk.CTkFrame(container, fg_color="transparent")
        btn_row.grid(row=3, column=0, sticky="e", padx=8, pady=(0, 8))
        ctk.CTkButton(btn_row, text=tr("scheduler", self._lang), width=110,
                      command=lambda: (win.destroy(), self._on_options("scheduler"))).pack(side="left", padx=4)
        ctk.CTkButton(btn_row, text=tr("close", self._lang), width=90,
                      command=win.destroy).pack(side="left", padx=4)

    def _on_scheduler(self):
        """Open settings on the Scheduler tab."""
        self._on_options(initial_tab="scheduler")

    def _apply_language(self):
        """Update all UI elements with current language."""
        self._lang = self._get_lang()
        self.title(tr("app_title", self._lang))

        # Re-build / re-label categories
        self._CATEGORIES = [
            (tr("all_downloads", self._lang), "all"),
            (tr("videos", self._lang),        "video"),
            (tr("music", self._lang),         "audio"),
            (tr("documents", self._lang),     "document"),
            (tr("compressed", self._lang),    "compressed"),
            (tr("programs", self._lang),      "program"),
            (tr("other", self._lang),         "other"),
        ]
        if hasattr(self, "_cat_header"):
            self._cat_header.configure(text=tr("categories", self._lang))
        if hasattr(self, "_cat_buttons"):
            for label, cat_id in self._CATEGORIES:
                if cat_id in self._cat_buttons:
                    self._cat_buttons[cat_id].configure(text=label)

        # Update Treeview columns
        col_names = {
            "filename": tr("filename", self._lang),
            "size": tr("size", self._lang),
            "progress": tr("progress", self._lang),
            "speed": tr("speed", self._lang),
            "eta": tr("eta", self._lang),
            "status": tr("status", self._lang),
            "category": tr("category", self._lang),
        }
        if hasattr(self, "_tree"):
            for col_id, name in col_names.items():
                self._tree.heading(col_id, text=name)

        # Update toolbar buttons
        if hasattr(self, "_toolbar_buttons"):
            labels = [
                tr("add_url", self._lang),
                tr("import_urls", self._lang),
                tr("resume", self._lang),
                tr("pause", self._lang),
                tr("delete", self._lang),
                tr("queue", self._lang),
                tr("scheduler", self._lang),
                tr("options", self._lang),
                tr("about", self._lang),
            ]
            for btn, text in zip(self._toolbar_buttons, labels):
                btn.configure(text=text)

        # Update context menu
        if hasattr(self, "_ctx_menu"):
            self._ctx_menu.entryconfigure(0, label=tr("resume", self._lang))
            self._ctx_menu.entryconfigure(1, label=tr("pause", self._lang))
            self._ctx_menu.entryconfigure(3, label=tr("open_file", self._lang))
            self._ctx_menu.entryconfigure(4, label=tr("open_folder", self._lang))
            self._ctx_menu.entryconfigure(6, label=tr("delete", self._lang))
            self._ctx_menu.entryconfigure(7, label=tr("copy_url", self._lang))

        # Update statusbar labels
        if hasattr(self, "_status_speed"):
            self._status_speed.configure(text=f"{tr('speed', self._lang)}: 0 KB/s")
            self._status_active.configure(text=f"{tr('active', self._lang)}: 0")
            self._status_done.configure(text=f"{tr('completed', self._lang)}: 0")
        if hasattr(self, "_status_msg") and self._status_msg.cget("text") in ("Ready", "Hazır"):
            self._status_msg.configure(text=tr("ready", self._lang))
        if hasattr(self, "_empty_hint"):
            self._empty_hint.configure(text=tr("drag_drop_hint", self._lang))

    def _on_options(self, initial_tab: str = None):
        try:
            from src.ui.settings_dialog import SettingsDialog
        except ImportError:
            try:
                from ui.settings_dialog import SettingsDialog
            except ImportError:
                messagebox.showinfo("Settings",
                                    "Settings dialog module not found.", parent=self)
                return
        dlg = SettingsDialog(self, self.config, initial_tab=initial_tab)
        dlg.grab_set()
        self.wait_window(dlg)
        self._apply_language()
        
        # Update download engine speed limiter from config
        try:
            queue = getattr(self.config, "download_queue", None)
            if queue and hasattr(queue, "engine"):
                queue.engine.update_speed_limit()
                queue.engine.update_scheduler()
        except Exception:
            pass

    def _on_about(self):
        messagebox.showinfo(
            "About Free Download Manager",
            "Free Download Manager v1.0.0\n\n"
            "Fast, multi-segment, open-source download manager.\n"
            "Licensed under GPLv3.\n\n"
            "https://github.com/your-org/free-download-manager",
            parent=self
        )

    # ------------------------------------------------------------------
    # Context menu callbacks
    # ------------------------------------------------------------------

    def _show_ctx_menu(self, event):
        row = self._tree.identify_row(event.y)
        if row:
            if row not in self._tree.selection():
                self._tree.selection_set(row)
            self._ctx_menu.post(event.x_root, event.y_root)

    def _on_double_click(self, event):
        row = self._tree.identify_row(event.y)
        if row:
            self._tree.selection_set(row)
        self._open_file()

    def _open_file(self):
        """Open the downloaded file directly with its default system application."""
        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            return
        for tid in self._selected_task_ids():
            task = queue.get_task(tid)
            if not task:
                continue

            save_path = getattr(task, "save_path", "")
            fname = getattr(task, "filename", "")
            dest = Path(save_path) if save_path else None

            # 1. Direct file check
            if dest and dest.is_file():
                try:
                    os.startfile(str(dest.resolve()))
                    self._status_msg.configure(text=f"Opened: {dest.name}")
                    return
                except Exception:
                    pass

            # 2. Check parent folder for matching name or converted extension
            if dest:
                parent = dest.parent if not dest.is_dir() else dest
                if parent.is_dir():
                    cand = parent / fname
                    if cand.is_file():
                        try:
                            os.startfile(str(cand.resolve()))
                            self._status_msg.configure(text=f"Opened: {cand.name}")
                            return
                        except Exception:
                            pass
                    stem = cand.stem
                    for ext in [".mp4", ".mp3", ".wav", ".mkv", ".webm", ".m4a"]:
                        alt = parent / f"{stem}{ext}"
                        if alt.is_file():
                            try:
                                os.startfile(str(alt.resolve()))
                                self._status_msg.configure(text=f"Opened: {alt.name}")
                                return
                            except Exception:
                                pass

            # 3. Fallback: open directory
            self._open_folder()
            break

    def _open_folder(self):
        """Open containing folder and select the file in Windows Explorer."""
        import subprocess
        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            return
        for tid in self._selected_task_ids():
            task = queue.get_task(tid)
            if not task:
                continue

            save_path = getattr(task, "save_path", "")
            fname = getattr(task, "filename", "")
            dest = Path(save_path) if save_path else None

            opened = False
            # 1. If file exists, open folder with file selected
            if dest and dest.is_file():
                try:
                    subprocess.Popen(['explorer', '/select,', str(dest.resolve())])
                    opened = True
                except Exception:
                    pass

            # 2. Check in folder
            if not opened and dest:
                parent = dest.parent if not dest.is_dir() else dest
                if parent.is_dir():
                    cand = parent / fname
                    if cand.is_file():
                        try:
                            subprocess.Popen(['explorer', '/select,', str(cand.resolve())])
                            opened = True
                        except Exception:
                            pass
                    if not opened:
                        try:
                            os.startfile(str(parent.resolve()))
                            opened = True
                        except Exception:
                            subprocess.Popen(['explorer', str(parent.resolve())])
                            opened = True

            # 3. Fallback to default download dir
            if not opened:
                default_dir = Path(getattr(self.config, "default_download_dir", Path.home() / "Downloads")).resolve()
                if default_dir.is_dir():
                    try:
                        os.startfile(str(default_dir))
                    except Exception:
                        subprocess.Popen(['explorer', str(default_dir)])
            break

    def _copy_url(self):
        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            return
        for tid in self._selected_task_ids():
            task = queue.get_task(tid)
            if task:
                url = getattr(task, "url", "")
                self.clipboard_clear()
                self.clipboard_append(url)
                self._status_msg.configure(text="URL copied to clipboard")
                break

    # ------------------------------------------------------------------
    # Sort
    # ------------------------------------------------------------------

    def _sort_by(self, col_id: str):
        rows = [(self._tree.set(iid, col_id), iid)
                for iid in self._tree.get_children("")]
        rows.sort(key=lambda x: x[0])
        for idx, (_, iid) in enumerate(rows):
            self._tree.move(iid, "", idx)

    # ------------------------------------------------------------------
    # Clipboard Monitor & Desktop Toast Popup
    # ------------------------------------------------------------------

    @staticmethod
    def _is_downloadable_link(url: str) -> bool:
        """Filter out normal web browsing pages, app stores, and search results."""
        if not url.startswith(("http://", "https://", "ftp://")) or len(url) > 2048:
            return False

        try:
            from src.utils.helpers import is_downloadable_url
            if is_downloadable_url(url):
                return True
        except Exception:
            pass

        try:
            import urllib.parse
            parsed = urllib.parse.urlparse(url)
            netloc = parsed.netloc.lower()
            path = parsed.path.lower()
            query = parsed.query.lower()

            # Google Drive direct download
            if "drive.google.com" in netloc and ("export=download" in query or "/uc" in path):
                return True

            # Common browsing / search / app store domains to ignore
            ignored_domains = [
                "play.google.com", "apps.apple.com", "microsoft.com",
                "google.", "bing.com", "yahoo.", "duckduckgo.com", "yandex.",
                "wikipedia.org", "w3schools.com", "stackoverflow.com",
                "github.com", "gitlab.com", "medium.com", "amazon.",
                "trendyol.com", "hepsiburada.com", "aliexpress.com",
                "ebay.com", "steampowered.com", "steamcommunity.com",
                "epicgames.com"
            ]
            if any(ign in netloc for ign in ignored_domains):
                # Allow direct GitHub / GitLab release or raw files
                if ("github.com" in netloc or "gitlab.com" in netloc) and (
                    "/releases/download/" in path or "/raw/" in path
                ):
                    return True
                return False

            if "search" in path or "q=" in query:
                return False

            # Check if it's a supported video/audio site
            from src.video.supported_sites import is_supported as is_video_site
            if is_video_site(url):
                if netloc in ("reddit.com", "www.reddit.com", "twitter.com", "x.com", "facebook.com", "www.facebook.com"):
                    if path in ("", "/", "/home", "/explore"):
                        return False
                return True

            # URLs containing explicit download parameters or paths
            download_keywords = ["/download/", "/downloads/", "dl=1", "action=download", "export=download"]
            if any(k in path or k in query for k in download_keywords):
                return True
        except Exception:
            pass

        return False

    def _start_clipboard_monitor(self):
        """Poll the system clipboard for new URLs, tracking OS clipboard sequence changes."""
        if self._is_closing:
            return

        current_seq = None
        try:
            import ctypes
            current_seq = ctypes.windll.user32.GetClipboardSequenceNumber()
        except Exception:
            current_seq = None

        should_check = False
        if current_seq is not None:
            # First initialization
            if getattr(self, "_last_clip_seq", None) is None:
                self._last_clip_seq = current_seq
            elif current_seq != self._last_clip_seq:
                # User physically copied something (Ctrl+C / Right click Copy)
                self._last_clip_seq = current_seq
                should_check = True
        else:
            # Fallback when sequence number is unavailable
            should_check = True

        if should_check:
            # Respect clipboard monitor config
            clipboard_enabled = True
            if hasattr(self.config, "get"):
                clipboard_enabled = self.config.get("general.clipboard_monitor_enabled", True)
            if clipboard_enabled:
                try:
                    clip = self.clipboard_get().strip()
                except Exception:
                    clip = ""

                # Check if it is a valid downloadable file or video link (not generic web pages / app stores)
                if self._is_downloadable_link(clip):
                    # If using sequence number: trigger because user copied (even if same URL)
                    # If sequence number unavailable: only trigger if text changed
                    if current_seq is not None or clip != getattr(self, "_last_clipboard", ""):
                        self._last_clipboard = clip
                        # Only show if popup is not already showing this exact URL
                        if self._clipboard_popup is None or clip != getattr(self, "_popup_current_url", ""):
                            self._show_clipboard_popup(clip)

        self.after(1000, self._start_clipboard_monitor)

    def _show_clipboard_popup(self, url: str):
        """Show a standalone desktop toast popup in the bottom-right corner of Windows."""
        self._dismiss_popup()

        popup = ctk.CTkToplevel()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        popup.resizable(False, False)

        # Position at the bottom-right of the Windows desktop
        w, h = 480, 275
        sw = popup.winfo_screenwidth()
        sh = popup.winfo_screenheight()
        x = max(10, sw - w - 24)
        y = max(10, sh - h - 55)
        popup.geometry(f"{w}x{h}+{x}+{y}")
        popup.lift()

        self._clipboard_popup = popup
        self._popup_current_url = url
        self._popup_mode_var = tk.StringVar(value="video")
        self._popup_quality_var = tk.StringVar(value="best (Full)")
        self._popup_audio_codec_var = tk.StringVar(value="MP3")
        self._popup_dub_var = tk.StringVar(value="")
        self._popup_dub_choices = []

        # Outer card container
        outer = ctk.CTkFrame(
            popup,
            corner_radius=12,
            border_width=1,
            border_color=("#b0b0b0", "#3a3a3a"),
            fg_color=("#fcfcfc", "#242424"),
        )
        outer.pack(fill="both", expand=True, padx=2, pady=2)
        outer.grid_columnconfigure(1, weight=1)

        # 1. Header Row
        header_frame = ctk.CTkFrame(outer, fg_color="transparent")
        header_frame.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(10, 4))
        header_frame.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            header_frame,
            text=tr("clipboard_detected", self._lang),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=("#1f77b4", "#38ef7d"),
        ).grid(row=0, column=0, sticky="w")

        close_btn = ctk.CTkButton(
            header_frame, text="✕", width=24, height=24,
            fg_color="transparent", hover_color=("gray85", "gray30"),
            text_color=("gray40", "gray70"),
            font=ctk.CTkFont(size=13, weight="bold"),
            command=self._dismiss_popup,
        )
        close_btn.grid(row=0, column=1, sticky="e")

        # 2. Left side: Thumbnail
        self._popup_thumb_label = ctk.CTkLabel(
            outer, text="🎬", width=120, height=80,
            fg_color=("#e6e6e6", "#1a1a1a"), corner_radius=8,
            font=ctk.CTkFont(size=24),
        )
        self._popup_thumb_label.grid(row=1, column=0, rowspan=2, padx=(12, 10), pady=(0, 6), sticky="nw")

        # 3. Right side: Title & URL
        right_info = ctk.CTkFrame(outer, fg_color="transparent")
        right_info.grid(row=1, column=1, sticky="nsew", padx=(0, 12), pady=(0, 4))
        right_info.grid_columnconfigure(0, weight=1)

        self._popup_title_label = ctk.CTkLabel(
            right_info,
            text=tr("analyzing", self._lang),
            font=ctk.CTkFont(size=12, weight="bold"),
            text_color=("gray10", "gray90"),
            wraplength=280, justify="left", anchor="w",
        )
        self._popup_title_label.grid(row=0, column=0, sticky="ew")

        short_url = (url[:45] + "…") if len(url) > 48 else url
        self._popup_url_label = ctk.CTkLabel(
            right_info, text=short_url,
            font=ctk.CTkFont(size=10),
            text_color=("gray50", "gray50"),
            anchor="w",
        )
        self._popup_url_label.grid(row=1, column=0, sticky="ew", pady=(1, 6))

        # 4. Controls: Mode switch & Quality/Format options
        controls_frame = ctk.CTkFrame(right_info, fg_color="transparent")
        controls_frame.grid(row=2, column=0, sticky="ew")

        self._popup_mode_switch = ctk.CTkSegmentedButton(
            controls_frame,
            values=[tr("clip_video", self._lang), tr("clip_audio", self._lang)],
            command=self._on_popup_mode_changed,
            height=28,
            font=ctk.CTkFont(size=11),
        )
        self._popup_mode_switch.set(tr("clip_video", self._lang))
        self._popup_mode_switch.pack(anchor="w", pady=(0, 6))

        opt_row = ctk.CTkFrame(controls_frame, fg_color="transparent")
        opt_row.pack(fill="x")

        self._popup_opt_label = ctk.CTkLabel(
            opt_row,
            text=tr("quality_label", self._lang),
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self._popup_opt_label.pack(side="left", padx=(0, 6))

        self._popup_opt_menu = ctk.CTkOptionMenu(
            opt_row,
            variable=self._popup_quality_var,
            values=["best (Full)", "1080p (FHD)", "720p (HD)", "480p (SD)", "360p"],
            width=160, height=28,
            font=ctk.CTkFont(size=11),
        )
        self._popup_opt_menu.pack(side="left")

        # YouTube Dubbing Row (Initially hidden, revealed if video has multi-audio tracks)
        self._popup_dub_row = ctk.CTkFrame(controls_frame, fg_color="transparent")
        self._popup_dub_label = ctk.CTkLabel(
            self._popup_dub_row,
            text=tr("dubbing_label", self._lang),
            font=ctk.CTkFont(size=11, weight="bold"),
        )
        self._popup_dub_label.pack(side="left", padx=(0, 6))

        self._popup_dub_menu = ctk.CTkOptionMenu(
            self._popup_dub_row,
            variable=self._popup_dub_var,
            values=["Default"],
            width=160, height=28,
            font=ctk.CTkFont(size=11),
        )
        self._popup_dub_menu.pack(side="left")

        # 5. Bottom action bar
        bot_bar = ctk.CTkFrame(outer, fg_color="transparent")
        bot_bar.grid(row=3, column=0, columnspan=2, sticky="ew", padx=12, pady=(6, 10))
        bot_bar.grid_columnconfigure(0, weight=1)

        self._popup_details_btn = ctk.CTkButton(
            bot_bar, text=tr("open_details", self._lang),
            height=32, width=120,
            fg_color="transparent", hover_color=("gray85", "gray30"),
            text_color=("gray40", "gray70"),
            font=ctk.CTkFont(size=11),
            command=lambda: self._popup_open_details(url),
        )
        self._popup_details_btn.pack(side="left")

        self._popup_download_btn = ctk.CTkButton(
            bot_bar, text=tr("download_now", self._lang),
            height=32, width=120,
            fg_color="#2ecc71", hover_color="#27ae60",
            text_color="white",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=self._popup_confirm_download,
        )
        self._popup_download_btn.pack(side="right")

        # Fetch video metadata and thumbnail in background
        self._load_popup_info(url)

        # Auto-dismiss after 30 seconds
        self._popup_dismiss_id = self.after(30000, self._dismiss_popup)

    def _on_popup_mode_changed(self, choice):
        """Toggle between Video quality and Audio format selection."""
        is_video = (choice == tr("clip_video", self._lang))
        if is_video:
            self._popup_mode_var.set("video")
            self._popup_opt_label.configure(text=tr("quality_label", self._lang))
            self._popup_opt_menu.configure(
                variable=self._popup_quality_var,
                values=getattr(self, "_popup_quality_choices",
                               ["best (Full)", "1080p (FHD)", "720p (HD)", "480p (SD)", "360p"]),
            )
        else:
            self._popup_mode_var.set("audio")
            self._popup_opt_label.configure(text=tr("format_label", self._lang))
            self._popup_opt_menu.configure(
                variable=self._popup_audio_codec_var,
                values=["MP3", "WAV"],
            )

    def _load_popup_info(self, url: str):
        """Fetch title, thumbnail and available resolutions in background."""
        def _fetch():
            title = None
            thumb_url = None
            quality_options = ["best (Full)"]
            dub_choices = []
            is_playlist = False
            playlist_entries = []
            playlist_count = 0

            try:
                from src.video.supported_sites import is_supported as is_video_site
                if is_video_site(url):
                    import yt_dlp
                    # Use extract_flat for faster playlist extraction
                    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "skip_download": True, "extract_flat": "in_playlist"}) as ydl:
                        info = ydl.extract_info(url, download=False)
                        title = info.get("title")
                        thumb_url = info.get("thumbnail")
                        formats = info.get("formats") or []
                        heights = set()
                        for f in formats:
                            h = f.get("height")
                            if h and isinstance(h, int) and h > 0:
                                heights.add(h)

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
                        for h in [2160, 1440, 1080, 720, 480, 360, 240, 144]:
                            if h in heights:
                                quality_options.append(labels.get(h, f"{h}p"))

                        # Detect YouTube multi-language / dubbing audio tracks
                        import urllib.parse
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

                        # Check if it's a playlist
                        if info.get("_type") == "playlist" or info.get("entries"):
                            is_playlist = True
                            entries = info.get("entries") or []
                            for entry in entries:
                                if entry:
                                    playlist_entries.append({
                                        "id": entry.get("id"),
                                        "title": entry.get("title", "Unknown"),
                                        "url": entry.get("url") or entry.get("webpage_url"),
                                        "duration": entry.get("duration"),
                                    })
                            playlist_count = len(playlist_entries)

            except Exception:
                pass

            if not quality_options or len(quality_options) == 1:
                quality_options.extend(["1080p (FHD)", "720p (HD)", "480p (SD)", "360p"])

            def _apply():
                if self._clipboard_popup is None:
                    return
                self._popup_quality_choices = quality_options
                self._popup_dub_choices = dub_choices
                self._popup_is_playlist = is_playlist
                self._popup_playlist_entries = playlist_entries
                self._popup_playlist_count = playlist_count

                if is_playlist:
                    # Show playlist UI
                    self._show_playlist_ui(title, playlist_count)
                else:
                    # Show normal video UI
                    if title:
                        self._popup_title_label.configure(text=title)
                    else:
                        self._popup_title_label.configure(text=url.split("/")[-1] or "Media File")
                    if self._popup_mode_var.get() == "video":
                        self._popup_opt_menu.configure(values=quality_options)
                        self._popup_quality_var.set(quality_options[0])

                    if dub_choices and hasattr(self, "_popup_dub_row"):
                        labels = [lbl for _, lbl in dub_choices]
                        self._popup_dub_menu.configure(values=labels)
                        self._popup_dub_var.set(labels[0])
                        self._popup_dub_row.pack(fill="x", pady=(4, 0))

            self.after(0, _apply)

            # Download thumbnail image
            if thumb_url:
                try:
                    import urllib.request
                    import io
                    req = urllib.request.Request(thumb_url, headers={"User-Agent": "Mozilla/5.0 FDM/1.0"})
                    with urllib.request.urlopen(req, timeout=5) as resp:
                        data = resp.read()

                    from PIL import Image as PILImage
                    img = PILImage.open(io.BytesIO(data))
                    img = img.resize((120, 80), PILImage.LANCZOS)
                    ctk_img = ctk.CTkImage(light_image=img, dark_image=img, size=(120, 80))

                    def _set_thumb():
                        if self._clipboard_popup is not None and hasattr(self, "_popup_thumb_label"):
                            try:
                                self._popup_thumb_label.configure(image=ctk_img, text="")
                                self._popup_thumb_label._ctk_img_ref = ctk_img
                            except Exception:
                                pass
                    self.after(0, _set_thumb)
                except Exception:
                    pass

        t = threading.Thread(target=_fetch, daemon=True)
        t.start()

    def _popup_confirm_download(self):
        """Trigger the download based on user selections in the toast popup."""
        url = self._popup_current_url
        is_video = (self._popup_mode_var.get() == "video")
        raw_quality = self._popup_quality_var.get()
        quality = raw_quality.split()[0].lower() if raw_quality else "best"
        audio_codec = self._popup_audio_codec_var.get().lower()

        # Resolve selected audio language code if dubbing choices exist
        audio_language = None
        selected_dub_label = self._popup_dub_var.get()
        if getattr(self, "_popup_dub_choices", None) and selected_dub_label:
            for code, lbl in self._popup_dub_choices:
                if lbl == selected_dub_label:
                    audio_language = code
                    break

        # Update button to show feedback
        if hasattr(self, "_popup_download_btn"):
            self._popup_download_btn.configure(
                text=tr("download_started", self._lang),
                fg_color="#27ae60",
                state="disabled",
            )

        self._quick_download(
            url=url,
            is_video=is_video,
            quality=quality,
            audio_only=(not is_video),
            audio_codec=audio_codec,
            audio_language=audio_language,
        )

        # Close popup after 1 second
        self.after(1000, self._dismiss_popup)

    def _show_playlist_ui(self, title: str, count: int):
        """Show playlist-specific UI in the toast popup."""
        if self._clipboard_popup is None:
            return
        
        # Update title
        self._popup_title_label.configure(text=f"{title} ({count} videos)")
        
        # Hide video/audio mode switch and quality/audio format options
        self._popup_mode_switch.pack_forget()
        if hasattr(self, "_popup_opt_label"):
            self._popup_opt_label.pack_forget()
        if hasattr(self, "_popup_opt_menu"):
            self._popup_opt_menu.pack_forget()
        if hasattr(self, "_popup_dub_row"):
            self._popup_dub_row.pack_forget()
        
        # Create playlist buttons frame if not exists
        if not hasattr(self, "_popup_playlist_frame"):
            self._popup_playlist_frame = ctk.CTkFrame(
                self._clipboard_popup, fg_color="transparent"
            )
        
        self._popup_playlist_frame.pack(fill="x", padx=12, pady=(6, 12))
        
        # Playlist info label
        info_label = ctk.CTkLabel(
            self._popup_playlist_frame,
            text=tr("playlist_video_count", self._lang).format(count=count),
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray70"),
        )
        info_label.pack(anchor="w", pady=(0, 8))
        
        # Download All button
        self._playlist_download_all_btn = ctk.CTkButton(
            self._popup_playlist_frame,
            text=tr("playlist_download_all", self._lang),
            height=32,
            font=ctk.CTkFont(size=12, weight="bold"),
            fg_color="#27ae60",
            hover_color="#219a52",
            command=self._playlist_download_all,
        )
        self._playlist_download_all_btn.pack(fill="x", pady=(0, 6))
        
        # Select Videos button
        self._playlist_select_btn = ctk.CTkButton(
            self._popup_playlist_frame,
            text=tr("playlist_select_videos", self._lang),
            height=32,
            font=ctk.CTkFont(size=12),
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=self._show_playlist_selection_dialog,
        )
        self._playlist_select_btn.pack(fill="x")

    def _show_playlist_selection_dialog(self):
        """Show a dialog to select which videos from the playlist to download."""
        if not getattr(self, "_popup_playlist_entries", None):
            return
        
        self._dismiss_popup()
        
        # Create selection dialog
        dialog = ctk.CTkToplevel(self)
        dialog.title(tr("playlist_select_videos", self._lang))
        dialog.geometry("500x450")
        dialog.resizable(True, True)
        dialog.transient(self)
        dialog.grab_set()
        dialog.lift()
        
        # Center on screen
        dialog.update_idletasks()
        w, h = 500, 450
        sw = dialog.winfo_screenwidth()
        sh = dialog.winfo_screenheight()
        x = (sw - w) // 2
        y = (sh - h) // 2
        dialog.geometry(f"{w}x{h}+{x}+{y}")
        
        dialog.grid_rowconfigure(1, weight=1)
        dialog.grid_columnconfigure(0, weight=1)
        
        # Header
        header = ctk.CTkFrame(dialog, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 8))
        header.grid_columnconfigure(0, weight=1)
        
        ctk.CTkLabel(
            header,
            text=f"📋 {getattr(self, '_popup_title_label', '').cget('text') or 'Playlist'}",
            font=ctk.CTkFont(size=14, weight="bold"),
        ).grid(row=0, column=0, sticky="w")
        
        self._playlist_selection_count_label = ctk.CTkLabel(
            header,
            text=tr("playlist_selected_count", self._lang).format(count=0, total=len(self._popup_playlist_entries)),
            font=ctk.CTkFont(size=11),
            text_color=("gray40", "gray70"),
        )
        self._playlist_selection_count_label.grid(row=1, column=0, sticky="w", pady=(4, 0))
        
        # Scrollable frame for video checkboxes
        scroll_frame = ctk.CTkScrollableFrame(dialog)
        scroll_frame.grid(row=1, column=0, sticky="nsew", padx=12, pady=(0, 12))
        scroll_frame.grid_columnconfigure(0, weight=1)
        
        self._playlist_checkbox_vars = []
        
        for i, entry in enumerate(self._popup_playlist_entries):
            var = tk.BooleanVar(value=True)
            self._playlist_checkbox_vars.append((var, entry))
            
            row_frame = ctk.CTkFrame(scroll_frame, fg_color=("gray92", "gray20"))
            row_frame.grid(row=i, column=0, sticky="ew", pady=2, padx=4)
            row_frame.grid_columnconfigure(1, weight=1)
            
            cb = ctk.CTkCheckBox(
                row_frame,
                text="",
                variable=var,
                width=24,
                command=lambda: self._update_playlist_selection_count(dialog),
            )
            cb.grid(row=0, column=0, padx=(8, 4), pady=8, sticky="w")
            
            title_text = entry.get("title", f"Video {i+1}")
            duration = entry.get("duration")
            if duration:
                dur_str = f"{duration//60}:{duration%60:02d}"
                title_text += f"  [{dur_str}]"
            
            ctk.CTkLabel(
                row_frame,
                text=title_text,
                font=ctk.CTkFont(size=11),
                anchor="w",
                wraplength=380,
            ).grid(row=0, column=1, sticky="ew", padx=4, pady=8)
        
        # Select All / Deselect All buttons
        select_frame = ctk.CTkFrame(dialog, fg_color="transparent")
        select_frame.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 8))
        
        ctk.CTkButton(
            select_frame,
            text="✓ Tümünü Seç",
            width=110,
            command=lambda: self._toggle_all_playlist_selections(True),
        ).pack(side="left", padx=(0, 8))
        
        ctk.CTkButton(
            select_frame,
            text="✗ Seçimi Kaldır",
            width=110,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=lambda: self._toggle_all_playlist_selections(False),
        ).pack(side="left")
        
        # Action buttons
        btn_frame = ctk.CTkFrame(dialog, fg_color="transparent")
        btn_frame.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 16))
        btn_frame.grid_columnconfigure(0, weight=1)
        
        ctk.CTkButton(
            btn_frame,
            text="❌ İptal",
            width=100,
            fg_color=("gray75", "gray30"),
            hover_color=("gray65", "gray40"),
            command=dialog.destroy,
        ).grid(row=0, column=1, padx=(8, 0))
        
        ctk.CTkButton(
            btn_frame,
            text="📥 Seçilenleri İndir",
            width=140,
            fg_color="#27ae60",
            hover_color="#219a52",
            font=ctk.CTkFont(size=12, weight="bold"),
            command=lambda: self._confirm_playlist_selection_download(dialog),
        ).grid(row=0, column=2)

    def _update_playlist_selection_count(self, dialog):
        if hasattr(self, "_playlist_selection_count_label") and hasattr(self, "_playlist_checkbox_vars"):
            selected = sum(1 for var, _ in self._playlist_checkbox_vars if var.get())
            total = len(self._playlist_checkbox_vars)
            self._playlist_selection_count_label.configure(
                text=tr("playlist_selected_count", self._lang).format(count=selected, total=total)
            )

    def _toggle_all_playlist_selections(self, select_all: bool):
        if hasattr(self, "_playlist_checkbox_vars"):
            for var, _ in self._playlist_checkbox_vars:
                var.set(select_all)
            self._update_playlist_selection_count(self)

    def _confirm_playlist_selection_download(self, dialog):
        if not hasattr(self, "_playlist_checkbox_vars"):
            dialog.destroy()
            return
        
        selected_entries = [entry for var, entry in self._playlist_checkbox_vars if var.get()]
        if not selected_entries:
            dialog.destroy()
            return
        
        dialog.destroy()
        
        # Get download parameters from current popup state
        is_video = True  # Default to video for playlists
        quality = "best"
        audio_codec = "mp3"
        audio_language = None
        
        # Add each selected video to download queue
        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            return
        
        # Get subtitle settings from config for playlist downloads
        subtitles = self.config.get("video.subtitle_languages", ["tr", "en"]) if hasattr(self.config, "get") else ["tr", "en"]
        download_subs = self.config.get("video.download_subtitles", False) if hasattr(self.config, "get") else False
        embed_subtitles = self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else True
        save_subtitles_separate = self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else True
        if not download_subs:
            subtitles = []

        for entry in selected_entries:
            url = entry.get("url") or entry.get("webpage_url")
            if url:
                try:
                    queue.add_task(
                        url=url,
                        is_video=is_video,
                        quality=quality,
                        audio_only=False,
                        audio_codec=audio_codec,
                        audio_language=audio_language,
                        subtitles=subtitles,
                        embed_subtitles=embed_subtitles,
                        save_subtitles_separate=save_subtitles_separate,
                        auto_start=True,
                    )
                except Exception:
                    pass
        
        self.refresh_list()

    def _playlist_download_all(self):
        """Download all videos in the playlist."""
        if not getattr(self, "_popup_playlist_entries", None):
            return
        
        self._dismiss_popup()
        
        # Get download parameters
        is_video = True
        quality = "best"
        audio_codec = "mp3"
        audio_language = None
        
        # Get subtitle settings from config for playlist downloads
        subtitles = self.config.get("video.subtitle_languages", ["tr", "en"]) if hasattr(self.config, "get") else ["tr", "en"]
        download_subs = self.config.get("video.download_subtitles", False) if hasattr(self.config, "get") else False
        embed_subtitles = self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else True
        save_subtitles_separate = self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else True
        if not download_subs:
            subtitles = []

        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            return

        for entry in self._popup_playlist_entries:
            url = entry.get("url") or entry.get("webpage_url")
            if url:
                try:
                    queue.add_task(
                        url=url,
                        is_video=is_video,
                        quality=quality,
                        audio_only=False,
                        audio_codec=audio_codec,
                        audio_language=audio_language,
                        subtitles=subtitles,
                        embed_subtitles=embed_subtitles,
                        save_subtitles_separate=save_subtitles_separate,
                        auto_start=True,
                    )
                except Exception:
                    pass
        
        self.refresh_list()

    def _popup_open_details(self, url: str):
        """Open the full Add Download dialog, restoring the main window if hidden."""
        self._dismiss_popup()
        self.deiconify()
        self.lift()
        self.focus_force()
        self.clipboard_clear()
        self.clipboard_append(url)
        self.add_download_dialog()

    def _dismiss_popup(self):
        """Close and destroy the popup."""
        if hasattr(self, "_popup_dismiss_id") and self._popup_dismiss_id:
            try:
                self.after_cancel(self._popup_dismiss_id)
            except Exception:
                pass
            self._popup_dismiss_id = None
        if self._clipboard_popup is not None:
            try:
                self._clipboard_popup.destroy()
            except Exception:
                pass
            self._clipboard_popup = None
            self._popup_current_url = ""

    def _quick_download(
        self,
        url: str,
        audio_only: bool = False,
        is_video: bool = True,
        quality: str = "best",
        audio_codec: str = "mp3",
        audio_language: str = None,
        subtitles: list = None,
    ):
        """Start a download directly in the background queue."""
        queue = getattr(self.config, "download_queue", None)
        if queue is None:
            self._popup_open_details(url)
            return
        # Get subtitle settings from config if not provided
        embed_subtitles = self.config.get("video.embed_subtitles", True) if hasattr(self.config, "get") else True
        save_subtitles_separate = self.config.get("video.save_subtitles_separate", True) if hasattr(self.config, "get") else True
        if subtitles is None and is_video and not audio_only:
            subtitles = self.config.get("video.subtitle_languages", ["tr", "en"]) if hasattr(self.config, "get") else ["tr", "en"]
            download_subs = self.config.get("video.download_subtitles", False) if hasattr(self.config, "get") else False
            if not download_subs:
                subtitles = []
        try:
            queue.add_task(
                url=url,
                is_video=is_video,
                quality=quality,
                audio_only=audio_only,
                audio_codec=audio_codec,
                audio_language=audio_language,
                subtitles=subtitles,
                embed_subtitles=embed_subtitles,
                save_subtitles_separate=save_subtitles_separate,
                auto_start=True,
            )
            self.refresh_list()
        except Exception:
            self._popup_open_details(url)


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def _fmt_size(size_bytes: int) -> str:
    if size_bytes <= 0:
        return "-"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size_bytes < 1024:
            return f"{size_bytes:.1f} {unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f} PB"


def _fmt_speed(bps: float) -> str:
    if bps <= 0:
        return "0 KB/s"
    if bps < 1024:
        return f"{bps:.0f} B/s"
    kbps = bps / 1024
    if kbps < 1024:
        return f"{kbps:.1f} KB/s"
    return f"{kbps / 1024:.2f} MB/s"


def _fmt_eta(seconds) -> str:
    if seconds is None or seconds < 0:
        return "-"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60}s"
    h = seconds // 3600
    m = (seconds % 3600) // 60
    return f"{h}h {m}m"
