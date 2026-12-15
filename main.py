#!/usr/bin/env python3
"""
Free Download Manager (FDM)
============================
A free, open-source download accelerator with multi-segment parallel
downloading and video capture support for YouTube and 1000+ sites.

Architecture (mirrors IDM's layered design):
  Layer 1 - UI:              customtkinter GUI + system tray
  Layer 2 - Network:         Traffic monitor, clipboard watcher, URL resolver
  Layer 3 - Core Engine:     Multi-segment async download engine (aiohttp)
  Layer 4 - Video:           yt-dlp integration + FFmpeg wrapper
  Layer 5 - Crypto/SSL:      Python ssl + certifi (HTTPS support)

Usage:
  python main.py              - Launch GUI
  python main.py --url URL    - Download a URL directly
  python main.py --video URL  - Download video from URL
  python main.py --daemon     - Run as background service only
"""

import sys
import os
import asyncio
import argparse
import signal
import logging
from pathlib import Path

# Add project root to path
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

from src import __version__
from src.utils.logger import setup_logging
from src.utils.config import ConfigManager


def parse_arguments() -> argparse.Namespace:
    """Parse command-line arguments."""
    parser = argparse.ArgumentParser(
        prog="FreeDownloadManager",
        description="Free Download Manager - Fast download accelerator with video support",
    )
    parser.add_argument(
        "--version", action="version", version=f"FDM v{__version__}"
    )
    parser.add_argument(
        "--url", type=str, help="Download a file from URL directly"
    )
    parser.add_argument(
        "--native-host", action="store_true",
        help="Run as Chrome native messaging host (browser extension)"
    )
    parser.add_argument(
        "--browser-url", type=str,
        help="Launch GUI and open video dialog for URL (browser capture)"
    )
    parser.add_argument(
        "--install-browser-extension", action="store_true",
        help="Install Chrome extension and register native host"
    )
    parser.add_argument(
        "--uninstall-browser-extension", action="store_true",
        help="Remove Chrome extension registration"
    )
    parser.add_argument(
        "--video", type=str, help="Download video from URL"
    )
    parser.add_argument(
        "--daemon", action="store_true",
        help="Run as background service without GUI"
    )
    parser.add_argument(
        "--portable", action="store_true",
        help="Run in portable mode (config stored alongside executable)"
    )
    parser.add_argument(
        "--output", "-o", type=str,
        help="Output directory for downloads"
    )
    parser.add_argument(
        "--segments", "-s", type=int, default=None,
        help="Number of segments for parallel download (1-32)"
    )
    parser.add_argument(
        "--quality", "-q", type=str, default=None,
        help="Video quality: best, worst, 720p, 1080p, 4k, audio-only"
    )
    parser.add_argument(
        "--debug", action="store_true",
        help="Enable debug logging"
    )
    return parser.parse_args()


async def download_url_cli(url: str, config: ConfigManager, args: argparse.Namespace):
    """Download a file from URL in CLI mode."""
    from src.core.download_engine import DownloadEngine
    from src.network.url_resolver import URLResolver
    from src.utils.helpers import format_size, format_speed, format_eta

    logger = logging.getLogger("fdm.cli")
    logger.info(f"Starting download: {url}")

    resolver = URLResolver()
    file_info = await resolver.resolve(url)

    print(f"\n📥 Free Download Manager v{__version__}")
    print(f"{'─' * 60}")
    print(f"  File:     {file_info.filename}")
    print(f"  Size:     {format_size(file_info.size) if file_info.size else 'Unknown'}")
    print(f"  Resumable: {'✅ Yes' if file_info.supports_range else '❌ No'}")
    print(f"{'─' * 60}")

    output_dir = args.output or config.get("default_download_dir")
    segments = args.segments or config.get("max_segments_per_download", 16)

    engine = DownloadEngine(config)

    def on_progress(task):
        bar_len = 40
        filled = int(bar_len * task.progress / 100)
        bar = "█" * filled + "░" * (bar_len - filled)
        speed = format_speed(task.speed)
        eta = format_eta(task.eta)
        print(f"\r  [{bar}] {task.progress:.1f}% | {speed} | ETA: {eta}  ", end="", flush=True)

    task = await engine.add_download(
        url=url,
        output_dir=output_dir,
        filename=file_info.filename,
        segments=segments,
        on_progress=on_progress,
    )

    await engine.start_download(task.id)
    await task.wait_complete()

    print(f"\n\n  ✅ Download complete: {task.output_path}")
    print(f"{'─' * 60}\n")

    await engine.shutdown()


async def download_video_cli(url: str, config: ConfigManager, args: argparse.Namespace):
    """Download video from URL in CLI mode."""
    from src.video.video_detector import VideoDetector
    from src.video.video_downloader import VideoDownloader
    from src.utils.helpers import format_size

    logger = logging.getLogger("fdm.cli")
    logger.info(f"Detecting video: {url}")

    detector = VideoDetector()
    video_info = await detector.detect(url)

    print(f"\n🎬 Free Download Manager v{__version__} - Video Download")
    print(f"{'─' * 60}")
    print(f"  Title:    {video_info.title}")
    print(f"  Duration: {video_info.duration_str}")
    print(f"  Site:     {video_info.extractor}")
    print(f"{'─' * 60}")

    # Show available formats
    formats = await detector.get_formats(url)
    print(f"\n  Available formats:")
    for i, fmt in enumerate(formats[:15], 1):
        size_str = format_size(fmt.filesize) if fmt.filesize else "?"
        print(f"    {i:2d}. {fmt.format_id:>10s} | {fmt.resolution:>10s} | "
              f"{fmt.vcodec:>8s} + {fmt.acodec:>8s} | {size_str:>10s}")

    quality = args.quality or config.get("video_quality", "best")
    output_dir = args.output or config.get("default_download_dir")

    downloader = VideoDownloader(config)

    print(f"\n  Downloading ({quality})...")
    result = await downloader.download(
        url=url,
        output_dir=output_dir,
        quality=quality,
    )

    print(f"\n  ✅ Video saved: {result.output_path}")
    print(f"{'─' * 60}\n")


def launch_gui(config: ConfigManager, initial_url: str = None):
    """Launch the GUI application."""
    from src.ui.main_window import MainWindow

    app = MainWindow(config)
    if initial_url:
        app.after(300, lambda: app.open_video_download_dialog(initial_url))
    app.mainloop()


def _invoked_as_native_host() -> bool:
    """Browsers launch the native host with no arguments over stdio pipes."""
    if len(sys.argv) > 1:
        return False
    try:
        import ctypes

        kernel32 = ctypes.windll.kernel32
        file_type_pipe = 3
        return (
            kernel32.GetFileType(kernel32.GetStdHandle(-10)) == file_type_pipe
            and kernel32.GetFileType(kernel32.GetStdHandle(-11)) == file_type_pipe
        )
    except Exception:
        return False


async def run_daemon(config: ConfigManager):
    """Run as background daemon service (traffic monitor only)."""
    from src.network.traffic_monitor import TrafficMonitor
    from src.core.download_engine import DownloadEngine

    logger = logging.getLogger("fdm.daemon")
    logger.info("Starting FDM daemon...")

    engine = DownloadEngine(config)
    monitor = TrafficMonitor(config, engine)

    # Start traffic monitor
    await monitor.start()


def main():
    """Application entry point."""
    args = parse_arguments()

    # Native host must run before logging setup: stdout is the protocol pipe.
    # Browsers launch the host with no arguments, so also detect stdio pipes.
    if args.native_host or _invoked_as_native_host():
        from src.browser.host import run as host_run
        sys.exit(host_run())

    if args.install_browser_extension:
        from src.browser.installer import install
        ext_dir = install()
        print("Chrome extension installed to: " + str(ext_dir))
        print("Open chrome://extensions, enable Developer mode, "
              "choose 'Load unpacked' and select that folder.")
        return

    if args.uninstall_browser_extension:
        from src.browser.installer import uninstall
        uninstall()
        print("Browser extension registration removed.")
        return

    # Setup logging
    log_level = logging.DEBUG if args.debug else logging.INFO
    setup_logging(level=log_level)
    logger = logging.getLogger("fdm")

    # Load configuration
    config_dir = PROJECT_ROOT / "config" if args.portable else None
    config = ConfigManager(config_dir=config_dir)

    # Override config with CLI args
    if args.output:
        config.set("default_download_dir", args.output)

    logger.info(f"Free Download Manager v{__version__} starting...")

    # Handle signal for graceful shutdown
    def signal_handler(sig, frame):
        logger.info("Shutting down...")
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)

    # Route to appropriate mode
    try:
        if args.url:
            asyncio.run(download_url_cli(args.url, config, args))

        elif args.video:
            asyncio.run(download_video_cli(args.video, config, args))

        elif args.daemon:
            asyncio.run(run_daemon(config))

        elif args.browser_url:
            launch_gui(config, initial_url=args.browser_url)

        else:
            # Default: launch GUI
            launch_gui(config)

    except KeyboardInterrupt:
        logger.info("Interrupted by user")
        sys.exit(0)
    except Exception as e:
        logger.critical(f"Fatal error: {e}", exc_info=True)
        print(f"\n❌ Error: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
