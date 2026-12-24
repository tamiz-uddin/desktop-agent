import sys

from .base import (
    App, Backend, DesktopError, Element, Screen, ScreenWindow, Window)

__all__ = ["App", "Backend", "DesktopError", "Element", "Screen", "ScreenWindow",
           "Window", "get_backend", "show_open_apps"]


def get_backend() -> Backend:
    if sys.platform.startswith("linux"):
        from .linux import LinuxBackend

        return LinuxBackend()
    if sys.platform == "win32":
        from .windows import WindowsBackend

        return WindowsBackend()
    raise DesktopError(f"Unsupported system: {sys.platform}")


def show_open_apps(on: bool) -> None:
    """Whether apps that are already open expose their controls. The desktop keeps
    this setting, and it applies to every program. Windows has no such setting."""
    if sys.platform.startswith("linux"):
        from .linux import show_open_apps

        show_open_apps(on)
