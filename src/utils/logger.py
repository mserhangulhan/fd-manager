"""
src/utils/logger.py
===================
Logging configuration for the Free Download Manager.

Features
--------
* Centralised logging setup via setup_logging(level, log_dir).
* Rotating file handler for application logs (logs/fdm.log, 5MB x 3 backups).
* Dedicated download events logger (logs/downloads.log).
* ANSI-coloured console output (automatically enables Virtual Terminal
  processing on Windows 10+).
* Structured error reporting helper: report_error(logger, exc, context).
"""

from __future__ import annotations

import ctypes
import logging
import logging.handlers
import os
import sys
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# ANSI Colour Support for Windows
# ---------------------------------------------------------------------------

def _enable_windows_vt() -> bool:
    """Enable Virtual Terminal Processing on Windows console to support ANSI colors.

    Returns True if enabled or not on Windows, False on failure.
    """
    if sys.platform != "win32":
        return True

    try:
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        STD_OUTPUT_HANDLE = -11
        ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004

        handle = kernel32.GetStdHandle(STD_OUTPUT_HANDLE)
        if handle == -1:
            return False

        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False

        mode.value |= ENABLE_VIRTUAL_TERMINAL_PROCESSING
        return bool(kernel32.SetConsoleMode(handle, mode))
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------------------
# Coloured Console Formatter
# ---------------------------------------------------------------------------

class ColouredFormatter(logging.Formatter):
    """Logging formatter that prefixes console messages with ANSI color codes."""

    GREY = "\x1b[38;20m"
    BLUE = "\x1b[34;20m"
    GREEN = "\x1b[32;20m"
    YELLOW = "\x1b[33;20m"
    RED = "\x1b[31;20m"
    BOLD_RED = "\x1b[31;1m"
    RESET = "\x1b[0m"

    FORMATS = {
        logging.DEBUG: GREY + "%(asctime)s [%(levelname)s] %(name)s: %(message)s" + RESET,
        logging.INFO: GREEN + "%(asctime)s [%(levelname)s] %(name)s: %(message)s" + RESET,
        logging.WARNING: YELLOW + "%(asctime)s [%(levelname)s] %(name)s: %(message)s" + RESET,
        logging.ERROR: RED + "%(asctime)s [%(levelname)s] %(name)s: %(message)s" + RESET,
        logging.CRITICAL: BOLD_RED + "%(asctime)s [%(levelname)s] %(name)s: %(message)s" + RESET,
    }

    def format(self, record: logging.LogRecord) -> str:
        log_fmt = self.FORMATS.get(record.levelno, self.GREY)
        formatter = logging.Formatter(log_fmt, datefmt="%Y-%m-%d %H:%M:%S")
        return formatter.format(record)


# ---------------------------------------------------------------------------
# Logging Setup
# ---------------------------------------------------------------------------

def setup_logging(
    level: int = logging.INFO,
    log_dir: Path | None = None,
) -> None:
    """Set up application-wide logging handlers.

    Configures:
    1. Rotating file handler for `logs/fdm.log` (5 MB, 3 backups).
    2. Coloured console handler with VT processing enabled on Windows.

    Parameters
    ----------
    level:
        Root logging level. Defaults to logging.INFO.
    log_dir:
        Directory to place log files. Defaults to `<project_root>/logs`.
    """
    if log_dir is None:
        project_root = Path(__file__).resolve().parent.parent.parent
        log_dir = project_root / "logs"

    log_dir.mkdir(parents=True, exist_ok=True)
    app_log_file = log_dir / "fdm.log"

    root_logger = logging.getLogger()
    root_logger.setLevel(level)

    # Prevent duplicate handlers on repeated setup_logging calls
    if root_logger.handlers:
        for handler in root_logger.handlers[:]:
            root_logger.removeHandler(handler)

    # 1. Rotating File Handler
    file_handler = logging.handlers.RotatingFileHandler(
        filename=app_log_file,
        maxBytes=5 * 1024 * 1024,  # 5 MB
        backupCount=3,
        encoding="utf-8",
    )
    file_formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] (%(threadName)s) %(name)s:%(lineno)d: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler.setFormatter(file_formatter)
    file_handler.setLevel(level)
    root_logger.addHandler(file_handler)

    # 2. Console Handler with ANSI Colours
    _enable_windows_vt()
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(ColouredFormatter())
    console_handler.setLevel(level)
    root_logger.addHandler(console_handler)

    # Quiet overly verbose third-party loggers
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)
    logging.getLogger("asyncio").setLevel(logging.WARNING)

    root_logger.info("Logging initialized. Output directory: %s", log_dir)


def get_download_logger(log_dir: Path | None = None) -> logging.Logger:
    """Return a dedicated logger for download lifecycle events.

    Writes to `logs/downloads.log` with a rotating file handler.

    Parameters
    ----------
    log_dir:
        Directory for the downloads log file. Defaults to `<project_root>/logs`.

    Returns
    -------
    logging.Logger
    """
    logger_name = "fdm.downloads"
    dl_logger = logging.getLogger(logger_name)

    # If already configured with handlers, return it
    if dl_logger.handlers:
        return dl_logger

    if log_dir is None:
        project_root = Path(__file__).resolve().parent.parent.parent
        log_dir = project_root / "logs"

    log_dir.mkdir(parents=True, exist_ok=True)
    dl_log_file = log_dir / "downloads.log"

    dl_logger.setLevel(logging.INFO)
    dl_logger.propagate = True  # Also forward to root logger / console

    handler = logging.handlers.RotatingFileHandler(
        filename=dl_log_file,
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
        encoding="utf-8",
    )
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler.setFormatter(formatter)
    dl_logger.addHandler(handler)

    return dl_logger


def report_error(
    logger_: logging.Logger,
    exc: Exception,
    context: dict[str, Any] | None = None,
) -> None:
    """Log structured error details including exception information and context.

    Parameters
    ----------
    logger_:
        The logger instance to record the error.
    exc:
        The caught exception instance.
    context:
        Optional dictionary containing relevant operational state/variables.
    """
    context_str = ""
    if context:
        items = [f"{k}={v!r}" for k, v in context.items()]
        context_str = " | Context: " + ", ".join(items)

    logger_.error(
        "Exception occurred: %s: %s%s",
        type(exc).__name__,
        exc,
        context_str,
        exc_info=True,
    )
