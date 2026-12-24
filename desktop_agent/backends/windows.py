"""Windows: UI Automation for controls, the Start menu for apps.

Written on Linux from the uiautomation 2.0.29 source, and only tested with a
stand-in for that library."""

import ctypes
import json
import os
import subprocess
import time
from ctypes import wintypes
from pathlib import PureWindowsPath

import uiautomation as auto
from comtypes import COMError

from .base import App, Backend, DesktopError, Element, Screen, Window

P = auto.PatternId
MAX_NODES = 3000
MAX_SECONDS = 10
SHELL_CLASSES = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}
# Store apps all run their frame in this one process.
STORE_FRAME = "applicationframehost.exe"


class WindowsBackend(Backend):
    """Use from the thread that made it."""

    chooses_browser = False

    def __init__(self) -> None:
        auto.InitializeUIAutomationInCurrentThread()

    def accessibility_enabled(self) -> bool:
        return True

    def list_apps(self) -> list[App]:
        try:
            done = subprocess.run(
                ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                 "[Console]::OutputEncoding = [Text.Encoding]::UTF8; "
                 "ConvertTo-Json @(Get-StartApps)"],
                capture_output=True, timeout=30, check=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            found = json.loads(done.stdout.decode("utf-8-sig") or "[]")
        except (OSError, subprocess.SubprocessError, ValueError) as e:
            raise DesktopError("Couldn't read the Start menu.") from e
        apps = [App(a["Name"], a["AppID"], a["AppID"]) for a in found
                # The Start menu also lists uninstallers and web links.
                if "uninstall" not in a["Name"].casefold() and "://" not in a["AppID"]]
        return sorted(apps, key=lambda a: a.name.casefold())

    def open_app(self, app: App) -> None:
        try:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app.handle}"])
        except OSError as e:
            raise DesktopError(f"Couldn't open {app.name}.") from e

    def open_website(self, address: str, app: App | None) -> None:
        if app:
            raise DesktopError("On Windows, websites open in the default browser. "
                               "Leave the browser out.")
        try:
            os.startfile(address)
        except OSError as e:
            raise DesktopError("Couldn't open the website.") from e

    def list_windows(self) -> list[Window]:
        windows = []
        for control in auto.GetRootControl().GetChildren():
            try:
                handle = control.NativeWindowHandle
                if (not control.Name or control.ClassName in SHELL_CLASSES
                        or not auto.IsWindowVisible(handle) or auto.IsIconic(handle)):
                    continue
                app, pid = identify(control)
                windows.append(Window(app, control.Name, pid, control))
            except COMError:
                continue  # closed while we were looking
        return windows

    def read_window(self, window: Window, include_menus: bool) -> list[Element]:
        found: list[Element] = []
        visited, deadline = 0, time.monotonic() + MAX_SECONDS
        stack = list(reversed(_children(window.handle)))
        while stack and visited < MAX_NODES and time.monotonic() < deadline:
            control = stack.pop()
            visited += 1
            try:
                if control.IsOffscreen:
                    continue
                element = _describe(control)
            except COMError:
                continue
            if element.action or element.editable or element.name or element.text:
                found.append(element)
            stack += reversed(_children(control))
        return found

    def refresh(self, element: Element) -> Element | None:
        try:
            return _describe(element.handle)
        except COMError:
            return None

    def click(self, element: Element) -> None:
        action = _action(element.handle)
        if action is None:
            raise DesktopError("That control can't be clicked.")
        try:
            ok = action[1]()
        except COMError as e:
            raise DesktopError(
                "The app didn't confirm the click. It may have worked. List and read "
                "the windows again before deciding what to do; don't just repeat the "
                "click.") from e
        if not ok:
            raise DesktopError("The app refused the click.")

    def type_text(self, element: Element, text: str, replace: bool) -> str:
        try:
            value = element.handle.GetPattern(P.ValuePattern)
            if value is None or value.IsReadOnly:
                raise DesktopError("That control isn't editable.")
            if not value.SetValue(text if replace else (value.Value or "") + text):
                raise DesktopError("The app refused the text.")
            return (value.Value or "").replace("\r\n", "\n").replace("\r", "\n")
        except COMError as e:
            raise DesktopError("Typing failed.") from e

    def screen(self) -> Screen:
        try:
            from .windows_screen import WindowsScreen
        except ImportError as e:
            raise DesktopError(f"Screen control needs Pillow: {e}") from e
        return WindowsScreen()

    def own_pids(self) -> set[int]:
        parents = _parents()
        pids, pid = set(), os.getpid()
        while pid and pid not in pids:
            pids.add(pid)
            pid = parents.get(pid, 0)
        return pids


def identify(control) -> tuple[str, int]:
    """The app's program name and process, seeing through the store apps' frame."""
    pid = control.ProcessId
    name = program(pid)
    if name.casefold() == STORE_FRAME:
        for child in _children(control):
            if child.ProcessId != pid:
                return f"{control.Name} ({program(child.ProcessId)})", child.ProcessId
        return control.Name, pid
    return name, pid


def program(pid: int) -> str:
    kernel = ctypes.windll.kernel32
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return "unknown"
    try:
        size = wintypes.DWORD(1024)
        path = ctypes.create_unicode_buffer(size.value)
        if not kernel.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            return "unknown"
        return PureWindowsPath(path.value).name
    finally:
        kernel.CloseHandle(handle)


class _ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]


def _parents() -> dict[int, int]:
    kernel = ctypes.windll.kernel32
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = kernel.Process32NextW.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(_ProcessEntry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    snapshot = kernel.CreateToolhelp32Snapshot(0x2, 0)  # processes
    entry, parents = _ProcessEntry(dwSize=ctypes.sizeof(_ProcessEntry)), {}
    try:
        more = kernel.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            parents[entry.th32ProcessID] = entry.th32ParentProcessID
            more = kernel.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel.CloseHandle(snapshot)
    return parents


def _children(control) -> list:
    try:
        return control.GetChildren()
    except COMError:
        return []


def _action(control):
    """(name, function) for the control's main action, or None."""
    if not control.IsEnabled:
        return None
    if pattern := control.GetPattern(P.InvokePattern):
        return "Press", pattern.Invoke
    if pattern := control.GetPattern(P.TogglePattern):
        return "Toggle", pattern.Toggle
    if pattern := control.GetPattern(P.SelectionItemPattern):
        return "Select", pattern.Select
    if pattern := control.GetPattern(P.ExpandCollapsePattern):
        closed = pattern.ExpandCollapseState == auto.ExpandCollapseState.Collapsed
        return ("Expand", pattern.Expand) if closed else ("Collapse", pattern.Collapse)
    return None


def _describe(control) -> Element:
    role = control.ControlTypeName.removesuffix("Control").lower()
    secret = bool(control.IsPassword)
    value = None if secret else control.GetPattern(P.ValuePattern)
    text = (value.Value or None) if value else None
    name = control.Name or ""
    action = _action(control)
    states = []
    if (toggle := control.GetPattern(P.TogglePattern)) \
            and toggle.ToggleState == auto.ToggleState.On:
        states.append("checked")
    if (item := control.GetPattern(P.SelectionItemPattern)) and item.IsSelected:
        states.append("selected")
    if control.HasKeyboardFocus:
        states.append("focused")
    return Element(
        role=role, name=name, action=action and action[0],
        editable=secret or bool(value and not value.IsReadOnly and control.IsEnabled),
        secret=secret, text=None if text == name else text, states=tuple(states),
        handle=control)
