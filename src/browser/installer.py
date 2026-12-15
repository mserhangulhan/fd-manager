"""
Installer for the Chrome extension + native messaging host registration.

Copies the extension to %LOCALAPPDATA%\\FDManager\\extension, writes the
native host manifest, and registers it under:
  HKCU\\Software\\Google\\Chrome\\NativeMessagingHosts\\com.fdmanager.host
The extension manifest carries a fixed "key", so its ID is deterministic
and can be allow-listed in the native host manifest.
"""
import base64
import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

HOST_NAME = "com.fdmanager.host"


def _install_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / "FDManager"


def _extension_source() -> Path:
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass) / "extension"
    return Path(__file__).resolve().parent.parent.parent / "extension"


def _host_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable)
    dist_exe = (
        Path(__file__).resolve().parent.parent.parent
        / "dist" / "FD-Manager.exe"
    )
    if dist_exe.exists():
        return dist_exe
    return Path(sys.executable)


def extension_id_from_manifest(manifest_path: Path) -> str:
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    der = base64.b64decode(manifest["key"])
    digest = hashlib.sha256(der).hexdigest()[:32]
    return "".join(chr(ord("a") + int(c, 16)) for c in digest)


def build_manifest(host_path: Path, extension_id: str) -> dict:
    return {
        "name": HOST_NAME,
        "description": "FD-Manager browser capture host",
        "path": str(host_path),
        "type": "stdio",
        "allowed_origins": [f"chrome-extension://{extension_id}/"],
    }


def install() -> Path:
    """Install extension + register native host. Returns extension dir."""
    import winreg

    install_dir = _install_dir()
    ext_dest = install_dir / "extension"
    shutil.copytree(_extension_source(), ext_dest, dirs_exist_ok=True)

    ext_id = extension_id_from_manifest(ext_dest / "manifest.json")
    manifest_path = install_dir / "native_host.json"
    manifest_path.write_text(
        json.dumps(build_manifest(_host_path(), ext_id), indent=2),
        encoding="utf-8",
    )

    key_path = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))
    return ext_dest


def uninstall() -> None:
    import winreg

    key_path = rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}"
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE
        ):
            pass
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)
    except OSError:
        pass
    shutil.rmtree(_install_dir(), ignore_errors=True)
