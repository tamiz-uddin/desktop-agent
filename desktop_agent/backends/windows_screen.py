"""Pictures, mouse and keyboard on Windows. Tested only with a stand-in."""

import ctypes
import io
import time
from ctypes import wintypes

import uiautomation as auto
from PIL import ImageGrab

from .base import DesktopError, Screen, ScreenWindow
from .windows import SHELL_CLASSES, identify

CLOAKED = 14  # DWMWA_CLOAKED: on another desktop, or a suspended store app
NAMES = {"pageup": "PageUp", "pagedown": "PageDown", "escape": "Esc",
         "backspace": "Back"}
WM_CLOSE = 0x10
GET_WORK_AREA = 0x30  # the main screen without the taskbar
SHOW = {"minimise": 6, "maximise": 3, "restore": 9}  # ShowWindow's SW_ values


class WindowsScreen(Screen):
    # Importing uiautomation makes this process use real pixels, so windows,
    # pictures and clicks all share the same coordinates.

    def windows(self) -> list[ScreenWindow]:
        front, found = auto.GetForegroundWindow(), []
        for handle in reversed(_handles()):
            control = auto.ControlFromHandle(handle)
            bounds = auto.DwmGetWindowExtendFrameBounds(handle)
            if control is None or bounds is None or control.ClassName in SHELL_CLASSES:
                continue
            app, pid = identify(control)
            found.append(ScreenWindow(
                str(handle), control.Name or "", app, pid, bounds.left, bounds.top,
                bounds.width(), bounds.height(), handle == front,
                bool(ctypes.windll.user32.IsIconic(handle))))
        return found

    def focus(self, window: ScreenWindow) -> None:
        if window.minimized:
            self.arrange(window, "restore")
        auto.SetForegroundWindow(int(window.id))
        time.sleep(0.3)

    def arrange(self, window: ScreenWindow, action: str) -> None:
        user, handle = ctypes.windll.user32, wintypes.HWND(int(window.id))
        if action == "close":
            user.PostMessageW(handle, WM_CLOSE, 0, 0)
        elif action in SHOW:
            user.ShowWindowAsync(handle, SHOW[action])
        else:
            area = wintypes.RECT()
            user.SystemParametersInfoW(GET_WORK_AREA, 0, ctypes.byref(area), 0)
            half = (area.right - area.left) // 2
            user.ShowWindow(handle, SHOW["restore"])
            user.MoveWindow(handle, area.left + (half if action == "right_half" else 0),
                            area.top, half, area.bottom - area.top, True)

    def picture(self, window: ScreenWindow, limit: int) -> tuple[bytes, float]:
        try:
            image = ImageGrab.grab(
                (window.x, window.y, window.x + window.width, window.y + window.height),
                all_screens=True)
        except OSError as e:
            raise DesktopError("Couldn't get a picture of the screen.") from e
        shrink = min(1.0, limit / max(image.size))
        if shrink < 1:
            image = image.resize([round(side * shrink) for side in image.size])
        data = io.BytesIO()
        image.save(data, "PNG")
        return data.getvalue(), shrink

    def click(self, x: int, y: int, button: str, double: bool) -> None:
        press = auto.RightClick if button == "right" else auto.Click
        for _ in range(2 if double else 1):
            press(x, y, waitTime=0.05)

    def scroll(self, x: int, y: int, steps: int) -> None:
        auto.SetCursorPos(x, y)
        (auto.WheelDown if steps > 0 else auto.WheelUp)(abs(steps), waitTime=0.05)

    def press(self, keys: list[str]) -> None:
        auto.SendKeys("".join("{" + NAMES.get(k, k) + "}" for k in keys), waitTime=0.05)

    def write(self, text: str) -> None:
        for character in text:
            if character in "\n\t":
                self.press(["enter" if character == "\n" else "tab"])
                continue
            units = character.encode("utf-16-le")
            for i in range(0, len(units), 2):
                auto.SendUnicodeChar(chr(int.from_bytes(units[i:i + 2], "little")))
            time.sleep(0.01)


def _handles() -> list[int]:
    """Visible or minimised top-level windows, the front one first."""
    user, dwm, found = ctypes.windll.user32, ctypes.windll.dwmapi, []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def add(handle, _):
        cloaked = wintypes.DWORD()
        dwm.DwmGetWindowAttribute(wintypes.HWND(handle), CLOAKED, ctypes.byref(cloaked),
                                  ctypes.sizeof(cloaked))
        if user.IsWindowVisible(handle) and not cloaked.value \
                and user.GetWindowTextLengthW(handle):
            found.append(handle)
        return True

    user.EnumWindows(add, 0)
    return found
