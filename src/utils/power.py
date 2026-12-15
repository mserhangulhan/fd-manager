"""
Power actions on download completion + Windows theme detection.

Kept tiny and dependency-free so the behaviour can be unit-tested with a
fake process launcher (no real shutdown/sleep is triggered in tests).
"""
import subprocess
import sys
from typing import Callable, Optional

ACTIONS = ("none", "shutdown", "sleep", "hibernate")

# Delay for shutdown gives the user a chance to abort (shutdown /a).
_SHUTDOWN_DELAY_SECONDS = "60"


def _commands(action: str) -> list[str] | None:
    if action == "shutdown":
        return ["shutdown", "/s", "/t", _SHUTDOWN_DELAY_SECONDS]
    if action == "sleep":
        return ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]
    if action == "hibernate":
        return ["shutdown", "/h"]
    return None


def execute_completion_action(
    action: str,
    popen: Callable[..., object] = subprocess.Popen,
) -> bool:
    """Run the configured power action. Returns True if it was launched."""
    action = str(action or "none").strip().lower()
    cmd = _commands(action)
    if cmd is None or sys.platform != "win32":
        return False
    try:
        popen(cmd)
        return True
    except Exception:
        return False


def windows_is_light_theme() -> Optional[bool]:
    """True if Windows apps use light theme, False if dark, None if unknown."""
    if sys.platform != "win32":
        return None
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return bool(value)
    except Exception:
        return None
