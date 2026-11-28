"""
src/utils/config.py
===================
Thread-safe configuration manager for the Free Download Manager.

Features
--------
* Singleton pattern — access via ``ConfigManager.get_instance()`` or ``Config()``.
* Backed by ``config/settings.json``.
* Embedded default configuration covering all categories:
  ``general``, ``downloads``, ``network``, ``browser_integration``,
  ``video``, ``ui``, and ``scheduler``.
* Deep merge of user overrides on top of defaults.
* Dot-notation access: ``cfg.get("downloads.speed_limit")``,
  ``cfg.set("network.proxy.enabled", True)``.
* Thread-safe reads and writes using :class:`threading.RLock`.
* Automatic directory creation on save.
* Full Python 3.10+ type annotations.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Default Configuration
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: dict[str, Any] = {
    "general": {
        "auto_start_on_boot": False,
        "minimize_to_tray": True,
        "close_to_tray": True,
        "language": "en",
        "check_updates": True,
        "notification_on_complete": True,
        "notification_on_error": True,
        "play_sound_on_complete": False,
        "sound_file": "",
    },
    "downloads": {
        "default_save_path": str(Path.home() / "Downloads"),
        "categorize_downloads": True,
        "category_folders": {
            "compressed": "Archives",
            "documents": "Documents",
            "music": "Music",
            "programs": "Programs",
            "video": "Videos",
            "images": "Images",
            "other": "Other",
        },
        "max_concurrent_downloads": 4,
        "segments_per_download": 8,
        "min_segment_size_bytes": 1_048_576,  # 1 MiB
        "speed_limit_enabled": False,
        "speed_limit_bytes_per_sec": 0,       # 0 = unlimited
        "auto_resume_interrupted": True,
        "temp_extension": ".fdmdownload",
        "overwrite_existing": False,
        "delete_temp_on_cancel": True,
        "auto_delete_completed_from_list": False,
    },
    "network": {
        "user_agent_mode": "browser_random",  # "custom" | "browser_random" | "fdm"
        "custom_user_agent": "",
        "connect_timeout_seconds": 15,
        "read_timeout_seconds": 30,
        "max_retries": 5,
        "retry_backoff_base_seconds": 1.0,
        "rate_limit_requests_per_sec": 0,    # 0 = disabled
        "tcp_connector_limit": 200,
        "proxy": {
            "enabled": False,
            "type": "http",                  # "http" | "https" | "socks5"
            "host": "",
            "port": 8080,
            "username": "",
            "password": "",
            "use_system_proxy": True,
        },
    },
    "browser_integration": {
        "native_messaging_host_enabled": True,
        "clipboard_monitor_enabled": True,
        "clipboard_poll_interval_seconds": 0.5,
        "capture_file_extensions": [
            "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "iso", "dmg",
            "exe", "msi", "deb", "apk",
            "mp4", "mkv", "avi", "mov", "flv", "webm",
            "mp3", "flac", "wav", "aac", "ogg",
            "pdf", "epub", "doc", "docx", "xls", "xlsx", "ppt", "pptx",
        ],
        "excluded_url_patterns": [
            "*tracker*",
            "*.google.com/recaptcha/*",
            "*.cloudflare.com/*",
        ],
    },
    "video": {
        "enable_video_sniffer": True,
        "preferred_quality": "best",          # "best" | "1080p" | "720p" | "480p" | "audio_only"
        "download_subtitles": False,
        "subtitle_languages": ["en"],
        "merge_video_audio": True,
        "output_format": "mp4",               # "mp4" | "mkv"
    },
    "ui": {
        "theme": "dark",                     # "dark" | "light" | "system"
        "accent_color": "#0078D4",
        "window_width": 1000,
        "window_height": 650,
        "window_maximized": False,
        "column_widths": {
            "name": 280,
            "size": 90,
            "progress": 160,
            "speed": 100,
            "eta": 90,
            "status": 110,
        },
        "show_category_sidebar": True,
        "show_details_panel": True,
    },
    "scheduler": {
        "enabled": False,
        "start_time": "02:00",
        "stop_time": "06:00",
        "days_of_week": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "limit_speed_during_active": False,
        "active_speed_limit_bytes_per_sec": 512_000,  # 500 KB/s
    },
    "smart_resume": {
        "enabled": True,
        "auto_save_interval_seconds": 10,
        "verify_integrity": True,
        "auto_resume_on_startup": True,
        "cleanup_stale_partials": True,
        "max_partial_age_days": 7,
        "retry_base_delay_seconds": 2.0,
        "max_retries_per_segment": 5,
    },
}


# ---------------------------------------------------------------------------
# Deep merge helper
# ---------------------------------------------------------------------------

def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge *override* on top of *base*, returning a new dict."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


# ---------------------------------------------------------------------------
# ConfigManager Singleton
# ---------------------------------------------------------------------------

class ConfigManager:
    """Thread-safe, singleton configuration manager backed by JSON.

    Usage
    -----
    ::

        cfg = ConfigManager.get_instance()
        speed = cfg.get("downloads.speed_limit_bytes_per_sec", 0)
        cfg.set("downloads.speed_limit_enabled", True)
        cfg.save()
    """

    _instance: ConfigManager | None = None
    _instance_lock = threading.Lock()

    def __init__(
        self,
        config_file: Path | str | None = None,
        config_dir: Path | str | None = None,
    ) -> None:
        """Internal constructor.  Use :meth:`get_instance` instead."""
        self._lock = threading.RLock()

        if config_file is not None:
            self._config_file = Path(config_file)
        elif config_dir is not None:
            self._config_file = Path(config_dir) / "settings.json"
        else:
            # Default location: <project_root>/config/settings.json
            project_root = Path(__file__).resolve().parent.parent.parent
            self._config_file = project_root / "config" / "settings.json"

        self._data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
        self.reload()

    # ------------------------------------------------------------------
    # Singleton access
    # ------------------------------------------------------------------

    @classmethod
    def get_instance(cls, config_file: Path | str | None = None) -> ConfigManager:
        """Return the global :class:`ConfigManager` singleton."""
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    cls._instance = cls(config_file)
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        """Reset the singleton instance (useful in unit tests)."""
        with cls._instance_lock:
            cls._instance = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get(self, key: str, default: Any = None) -> Any:
        """Retrieve a configuration value using dot notation.

        Example
        -------
        >>> cfg.get("downloads.speed_limit_bytes_per_sec", 0)
        0
        >>> cfg.get("general.nonexistent", "fallback")
        'fallback'

        Parameters
        ----------
        key:
            Dot-separated path, e.g. ``"network.proxy.enabled"``.
        default:
            Value returned when the key path does not exist.

        Returns
        -------
        Any
            The configuration value, or *default*.
        """
        with self._lock:
            parts = key.split(".")
            node: Any = self._data
            for part in parts:
                if not isinstance(node, dict) or part not in node:
                    return default
                node = node[part]
            return copy.deepcopy(node)

    def set(self, key: str, value: Any) -> None:
        """Set a configuration value using dot notation.

        Creates intermediate dictionaries as needed.

        Parameters
        ----------
        key:
            Dot-separated path, e.g. ``"network.proxy.host"``.
        value:
            Value to store.
        """
        with self._lock:
            parts = key.split(".")
            node = self._data
            for part in parts[:-1]:
                if part not in node or not isinstance(node[part], dict):
                    node[part] = {}
                node = node[part]
            node[parts[-1]] = copy.deepcopy(value)
            logger.debug("Config set %r = %r", key, value)

    def save(self) -> None:
        """Persist current configuration to the JSON file on disk.

        Creates parent directories automatically if they do not exist.
        """
        with self._lock:
            try:
                self._config_file.parent.mkdir(parents=True, exist_ok=True)
                with open(self._config_file, "w", encoding="utf-8") as fh:
                    json.dump(self._data, fh, indent=4, ensure_ascii=False)
                logger.info("Configuration saved to %s", self._config_file)
            except OSError as exc:
                logger.error("Failed to save configuration to %s: %s", self._config_file, exc)
                raise

    def reload(self) -> None:
        """Reload configuration from disk and deep-merge over default settings.

        If the file does not exist, defaults are used and no error is raised.
        """
        with self._lock:
            if not self._config_file.exists():
                logger.info(
                    "Config file %s does not exist; using defaults.",
                    self._config_file,
                )
                self._data = copy.deepcopy(DEFAULT_CONFIG)
                return

            try:
                with open(self._config_file, "r", encoding="utf-8") as fh:
                    user_data = json.load(fh)
                if not isinstance(user_data, dict):
                    logger.warning(
                        "Config file %s does not contain a JSON object; ignoring.",
                        self._config_file,
                    )
                    self._data = copy.deepcopy(DEFAULT_CONFIG)
                    return

                self._data = _deep_merge(DEFAULT_CONFIG, user_data)
                logger.info("Configuration loaded from %s", self._config_file)
            except (json.JSONDecodeError, OSError) as exc:
                logger.error(
                    "Error loading %s: %s; falling back to defaults.",
                    self._config_file, exc,
                )
                self._data = copy.deepcopy(DEFAULT_CONFIG)

    def as_dict(self) -> dict[str, Any]:
        """Return a deep copy of the complete configuration tree as a dict."""
        with self._lock:
            return copy.deepcopy(self._data)

    @property
    def config_file_path(self) -> Path:
        """Path to the backing JSON file."""
        return self._config_file


# ---------------------------------------------------------------------------
# Convenient shorthand
# ---------------------------------------------------------------------------

def Config() -> ConfigManager:
    """Convenience alias for :meth:`ConfigManager.get_instance`."""
    return ConfigManager.get_instance()
