"""
Setup script for Free Download Manager.
Supports both pip install and PyInstaller builds.
"""

from setuptools import setup, find_packages
from pathlib import Path

# Read version from src/__init__.py
version = "1.0.0"

# Read README
readme = Path("README.md").read_text(encoding="utf-8")

# Read requirements
requirements = [
    line.strip()
    for line in Path("requirements.txt").read_text(encoding="utf-8").splitlines()
    if line.strip() and not line.startswith("#") and not line.startswith("-")
]

setup(
    name="FreeDownloadManager",
    version=version,
    author="FDM Project",
    description="Free, open-source download accelerator with video capture support",
    long_description=readme,
    long_description_content_type="text/markdown",
    url="https://github.com/fdm-project/FreeDownloadManager",
    license="GPLv3",
    python_requires=">=3.10",
    packages=find_packages(),
    install_requires=requirements,
    entry_points={
        "console_scripts": [
            "fdm=main:main",
        ],
        "gui_scripts": [
            "fdm-gui=main:main",
        ],
    },
    classifiers=[
        "Development Status :: 4 - Beta",
        "Environment :: Win32 (MS Windows)",
        "Intended Audience :: End Users/Desktop",
        "License :: OSI Approved :: GNU General Public License v3 (GPLv3)",
        "Operating System :: Microsoft :: Windows",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Topic :: Internet :: WWW/HTTP",
    ],
    include_package_data=True,
    package_data={
        "": ["*.json", "*.html", "*.js", "*.css", "*.png", "*.ico"],
    },
)
