"""
Host Installer - Installs/uninstalls browser native messaging host registration.
Registers FDM with Chrome and Firefox on Windows.
"""
import json
import subprocess
import winreg
import shutil
from pathlib import Path
import logging
import sys
import os

log = logging.getLogger("fdm.host_installer")

# Registry key roots for each browser
_CHROME_REG_KEY  = r"Software\Google\Chrome\NativeMessagingHosts\com.fdm.nativehost"
_EDGE_REG_KEY    = r"Software\Microsoft\Edge\NativeMessagingHosts\com.fdm.nativehost"
_FIREFOX_REG_KEY = r"Software\Mozilla\NativeMessagingHosts\com.fdm.nativehost"

_HOST_NAME = "com.fdm.nativehost"
_HOST_DESC = "Free Download Manager native messaging host"

# Chrome/Edge allowed origins (replace with your published extension IDs)
_CHROME_ALLOWED_ORIGINS = [
    "chrome-extension://your-chrome-extension-id-here/",
]
_EDGE_ALLOWED_ORIGINS = [
    "chrome-extension://your-edge-extension-id-here/",
]
_FIREFOX_ALLOWED_EXTENSIONS = [
    "fdm@freedownloadmanager.org",
]


class HostInstaller:
    """
    Handles installation and removal of the FDM native messaging host
    for Chrome, Edge and Firefox on Windows.
    """

    def __init__(self, config):
        self.config   = config
        self._app_dir = Path(getattr(config, "app_dir",
                                     Path(__file__).parent.parent.parent))

    # ------------------------------------------------------------------
    # Public – install
    # ------------------------------------------------------------------

    def install_chrome_host(self) -> None:
        """Install native messaging host for Google Chrome."""
        manifest_path = self._get_chrome_manifest_path()
        wrapper_path  = self._ensure_host_wrapper()

        manifest = {
            "name":        _HOST_NAME,
            "description": _HOST_DESC,
            "path":        str(wrapper_path),
            "type":        "stdio",
            "allowed_origins": _CHROME_ALLOWED_ORIGINS,
        }
        self._write_manifest(manifest_path, manifest)
        self._set_registry(winreg.HKEY_CURRENT_USER,
                           _CHROME_REG_KEY, str(manifest_path))
        log.info("Chrome host installed: %s", manifest_path)

    def install_edge_host(self) -> None:
        """Install native messaging host for Microsoft Edge."""
        manifest_path = self._get_edge_manifest_path()
        wrapper_path  = self._ensure_host_wrapper()

        manifest = {
            "name":        _HOST_NAME,
            "description": _HOST_DESC,
            "path":        str(wrapper_path),
            "type":        "stdio",
            "allowed_origins": _EDGE_ALLOWED_ORIGINS,
        }
        self._write_manifest(manifest_path, manifest)
        self._set_registry(winreg.HKEY_CURRENT_USER,
                           _EDGE_REG_KEY, str(manifest_path))
        log.info("Edge host installed: %s", manifest_path)

    def install_firefox_host(self) -> None:
        """Install native messaging host for Mozilla Firefox."""
        manifest_path = self._get_firefox_manifest_path()
        wrapper_path  = self._ensure_host_wrapper()

        manifest = {
            "name":        _HOST_NAME,
            "description": _HOST_DESC,
            "path":        str(wrapper_path),
            "type":        "stdio",
            "allowed_extensions": _FIREFOX_ALLOWED_EXTENSIONS,
        }
        self._write_manifest(manifest_path, manifest)
        self._set_registry(winreg.HKEY_CURRENT_USER,
                           _FIREFOX_REG_KEY, str(manifest_path))
        log.info("Firefox host installed: %s", manifest_path)

    # ------------------------------------------------------------------
    # Public – uninstall
    # ------------------------------------------------------------------

    def uninstall_chrome_host(self) -> None:
        """Remove Chrome native messaging host registration."""
        manifest_path = self._get_chrome_manifest_path()
        self._delete_manifest(manifest_path)
        self._del_registry(winreg.HKEY_CURRENT_USER, _CHROME_REG_KEY)
        log.info("Chrome host uninstalled.")

    def uninstall_edge_host(self) -> None:
        """Remove Edge native messaging host registration."""
        manifest_path = self._get_edge_manifest_path()
        self._delete_manifest(manifest_path)
        self._del_registry(winreg.HKEY_CURRENT_USER, _EDGE_REG_KEY)
        log.info("Edge host uninstalled.")

    def uninstall_firefox_host(self) -> None:
        """Remove Firefox native messaging host registration."""
        manifest_path = self._get_firefox_manifest_path()
        self._delete_manifest(manifest_path)
        self._del_registry(winreg.HKEY_CURRENT_USER, _FIREFOX_REG_KEY)
        log.info("Firefox host uninstalled.")

    # ------------------------------------------------------------------
    # Manifest paths
    # ------------------------------------------------------------------

    def _get_chrome_manifest_path(self) -> Path:
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        p = appdata / "FDM" / "NativeMessagingHosts" / "Chrome"
        p.mkdir(parents=True, exist_ok=True)
        return p / f"{_HOST_NAME}.json"

    def _get_edge_manifest_path(self) -> Path:
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        p = appdata / "FDM" / "NativeMessagingHosts" / "Edge"
        p.mkdir(parents=True, exist_ok=True)
        return p / f"{_HOST_NAME}.json"

    def _get_firefox_manifest_path(self) -> Path:
        appdata = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
        p = appdata / "Mozilla" / "NativeMessagingHosts"
        p.mkdir(parents=True, exist_ok=True)
        return p / f"{_HOST_NAME}.json"

    # ------------------------------------------------------------------
    # Manifest I/O
    # ------------------------------------------------------------------

    def _write_manifest(self, path: Path, manifest: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(manifest, fh, indent=2)
        log.debug("Written manifest: %s", path)

    def _delete_manifest(self, path: Path) -> None:
        if path.exists():
            path.unlink()
            log.debug("Deleted manifest: %s", path)

    # ------------------------------------------------------------------
    # Registry helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _set_registry(hive, subkey: str, value: str) -> None:
        try:
            key = winreg.CreateKeyEx(hive, subkey, 0,
                                     winreg.KEY_SET_VALUE)
            with key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, value)
            log.debug("Registry set: %s = %s", subkey, value)
        except OSError as exc:
            log.error("Failed to set registry key %s: %s", subkey, exc)
            raise

    @staticmethod
    def _del_registry(hive, subkey: str) -> None:
        try:
            winreg.DeleteKey(hive, subkey)
            log.debug("Registry deleted: %s", subkey)
        except FileNotFoundError:
            log.debug("Registry key not found (already removed): %s", subkey)
        except OSError as exc:
            log.warning("Could not delete registry key %s: %s", subkey, exc)

    # ------------------------------------------------------------------
    # Host executable
    # ------------------------------------------------------------------

    def _get_host_executable_path(self) -> str:
        """
        Return the path to native_host.py that should be invoked by the wrapper.
        """
        host_script = (self._app_dir / "src" / "browser_extension"
                       / "native_host.py")
        return str(host_script)

    def create_host_exe_wrapper(self) -> Path:
        """
        Create a .bat wrapper that launches native_host.py with pythonw.exe.
        Returns the path to the .bat file.
        """
        wrapper_dir  = self._app_dir / "bin"
        wrapper_dir.mkdir(parents=True, exist_ok=True)
        wrapper_path = wrapper_dir / "fdm_native_host.bat"

        pythonw = self._find_pythonw()
        host_py = self._get_host_executable_path()

        bat_content = (
            "@echo off\r\n"
            f'"{pythonw}" "{host_py}" %*\r\n'
        )
        with open(wrapper_path, "w", encoding="ascii") as fh:
            fh.write(bat_content)

        log.info("Created host wrapper: %s", wrapper_path)
        return wrapper_path

    def _ensure_host_wrapper(self) -> Path:
        """Return the wrapper path, creating it if necessary."""
        wrapper_path = self._app_dir / "bin" / "fdm_native_host.bat"
        if not wrapper_path.exists():
            wrapper_path = self.create_host_exe_wrapper()
        return wrapper_path

    @staticmethod
    def _find_pythonw() -> str:
        """
        Return the path to pythonw.exe (GUI Python, no console window).
        Falls back to plain python if pythonw is not found.
        """
        # Same directory as the running Python interpreter
        python_dir = Path(sys.executable).parent
        candidates = [
            python_dir / "pythonw.exe",
            Path(sys.executable).with_name("pythonw.exe"),
        ]
        # Also search PATH
        from_path = shutil.which("pythonw")
        if from_path:
            candidates.insert(0, Path(from_path))

        for candidate in candidates:
            if candidate.exists():
                return str(candidate)

        log.warning("pythonw.exe not found, falling back to: %s",
                    sys.executable)
        return sys.executable


# ---------------------------------------------------------------------------
# CLI helper
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import argparse

    class _FakeConfig:
        app_dir = Path(__file__).parent.parent.parent

    logging.basicConfig(level=logging.DEBUG)
    parser = argparse.ArgumentParser(
        description="FDM Browser Host Installer")
    parser.add_argument("action",
                        choices=["install", "uninstall"],
                        help="Install or uninstall all browser hosts")
    args = parser.parse_args()

    installer = HostInstaller(_FakeConfig())

    if args.action == "install":
        installer.install_chrome_host()
        installer.install_edge_host()
        installer.install_firefox_host()
        print("All browser hosts installed.")
    else:
        installer.uninstall_chrome_host()
        installer.uninstall_edge_host()
        installer.uninstall_firefox_host()
        print("All browser hosts uninstalled.")
