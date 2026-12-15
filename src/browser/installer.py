"""
Installer for the browser extensions + native messaging host registration.

Copies the extensions to %LOCALAPPDATA%\\FDManager, writes the native host
manifests, and registers them for Chrome, Opera and Firefox:
  Chrome : HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts\\com.fdmanager.host
  Opera  : HKCU\\Software\\Opera Software\\Opera\\NativeMessagingHosts\\com.fdmanager.host
  Firefox: HKCU\\Software\\Mozilla\\NativeMessagingHosts\\com.fdmanager.host
The Chrome/Opera extension manifest carries a fixed "key", so its ID is
deterministic and can be allow-listed in the native host manifest.
"""
import base64
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HOST_NAME = "com.fdmanager.host"
FIREFOX_EXTENSION_ID = "fdmanager@fdmanager.local"

_CHROME_KEY = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}"
_OPERA_KEY = rf"Software\Opera Software\Opera\NativeMessagingHosts\{HOST_NAME}"
_FIREFOX_KEY = rf"Software\Mozilla\NativeMessagingHosts\{HOST_NAME}"


def _install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "FDManager"


def _repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def _extension_source(*parts: str) -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    base = Path(meipass) if meipass else _repo_root()
    return base.joinpath(*parts)


def _host_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    dist_exe = _repo_root() / "dist" / "FD-Manager.exe"
    if dist_exe.exists():
        return dist_exe
    return Path(sys.executable)


def extension_id_from_manifest(manifest_path: Path) -> str:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    der = base64.b64decode(manifest["key"])
    digest = hashlib.sha256(der).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def build_manifest(host_path: Path, extension_id: str) -> dict:
    """Chrome/Opera native host manifest."""
    return {
        "name": HOST_NAME,
        "description": "FD-Manager browser capture host",
        "path": str(host_path),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }


def build_manifest_firefox(host_path: Path) -> dict:
    """Firefox native host manifest (allowed_extensions, not origins)."""
    return {
        "name": HOST_NAME,
        "description": "FD-Manager browser capture host",
        "path": str(host_path),
        "type": "stdio",
        "allowed_extensions": [FIREFOX_EXTENSION_ID],
    }


def _register(winreg, key_path: str, manifest_path: Path) -> None:
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))


def install() -> Path:
    """Install extensions + register native hosts. Returns extension dir."""
    import winreg

    install_dir = _install_dir()
    ext_dest = install_dir / "extension"
    shutil.copytree(_extension_source("extension"), ext_dest, dirs_exist_ok=True)

    # Firefox variant: its own MV2 manifest plus the shared content script.
    ff_dest = install_dir / "extension-firefox"
    shutil.copytree(
        _extension_source("extension", "firefox"), ff_dest, dirs_exist_ok=True
    )
    shared_content = _extension_source("extension", "content.js")
    if shared_content.exists():
        shutil.copy2(shared_content, ff_dest / "content.js")

    host_path = _host_path()
    ext_id = extension_id_from_manifest(ext_dest / "manifest.json")

    manifest_path = install_dir / "native_host.json"
    manifest_path.write_text(
        json.dumps(build_manifest(host_path, ext_id), indent=2),
        encoding="utf-8",
    )
    ff_manifest_path = install_dir / "native_host_firefox.json"
    ff_manifest_path.write_text(
        json.dumps(build_manifest_firefox(host_path), indent=2),
        encoding="utf-8",
    )

    _register(winreg, _CHROME_KEY, manifest_path)
    _register(winreg, _OPERA_KEY, manifest_path)
    _register(winreg, _FIREFOX_KEY, ff_manifest_path)
    return ext_dest


def uninstall() -> None:
    import winreg

    for key_path in (_CHROME_KEY, _OPERA_KEY, _FIREFOX_KEY):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
        except OSError:
            pass
    shutil.rmtree(_install_dir(), ignore_errors=True)
