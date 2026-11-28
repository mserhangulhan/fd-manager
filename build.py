"""
Build script to create a standalone executable using PyInstaller.
Packages FDM into a single .exe file with all dependencies.
"""

import PyInstaller.__main__
import shutil
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent
DIST_DIR = PROJECT_ROOT / "dist"
BUILD_DIR = PROJECT_ROOT / "build"


def clean():
    """Clean previous build artifacts."""
    for d in [DIST_DIR, BUILD_DIR]:
        if d.exists():
            shutil.rmtree(d)
    spec_file = PROJECT_ROOT / "FreeDownloadManager.spec"
    if spec_file.exists():
        spec_file.unlink()


def build():
    """Build standalone executable."""
    clean()

    PyInstaller.__main__.run([
        str(PROJECT_ROOT / "main.py"),
        "--name=FreeDownloadManager",
        "--onedir",
        "--windowed",
        "--icon=assets/fdm_icon.ico",
        # Include data files
        f"--add-data={PROJECT_ROOT / 'config'};config",
        f"--add-data={PROJECT_ROOT / 'extensions'};extensions",
        f"--add-data={PROJECT_ROOT / 'assets'};assets",
        # Hidden imports
        "--hidden-import=customtkinter",
        "--hidden-import=yt_dlp",
        "--hidden-import=aiohttp",
        "--hidden-import=aiofiles",
        "--hidden-import=pystray",
        "--hidden-import=PIL",
        "--hidden-import=certifi",
        "--hidden-import=brotli",
        # Optimization
        "--noupx",
        "--noconfirm",
        f"--distpath={DIST_DIR}",
        f"--workpath={BUILD_DIR}",
    ])

    print(f"\n✅ Build complete!")
    print(f"   Output: {DIST_DIR / 'FreeDownloadManager'}")


if __name__ == "__main__":
    build()
