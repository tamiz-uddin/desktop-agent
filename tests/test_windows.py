"""The Windows part against a stand-in for its library. This checks the logic
only: nothing here has run on Windows."""

import importlib
import sys
import types

import pytest


class COMError(Exception):
    pass


class Value:
    def __init__(self, text, read_only=False):
        self.Value, self.IsReadOnly = text, read_only

    def SetValue(self, text):
        self.Value = text.replace("\n", "\r\n")
        return True


class Invoke:
    def __init__(self, fails=False):
        self.count, self.fails = 0, fails

    def Invoke(self):
        self.count += 1
        if self.fails:
            raise COMError
        return True


class Control:
    def __init__(self, kind, name="", children=(), pid=1, patterns=None, **extra):
        self.ControlTypeName, self.Name, self.ProcessId = kind + "Control", name, pid
        self.children, self.patterns = list(children), patterns or {}
        self.IsPassword = self.IsOffscreen = self.HasKeyboardFocus = False
        self.IsEnabled, self.ClassName, self.NativeWindowHandle = True, "", 7
        vars(self).update(extra)

    def GetChildren(self):
        return self.children

    def GetPattern(self, number):
        return self.patterns.get(number)


@pytest.fixture
def win(monkeypatch):
    auto = types.ModuleType("uiautomation")
    auto.PatternId = types.SimpleNamespace(
        InvokePattern=1, TogglePattern=2, SelectionItemPattern=3,
        ExpandCollapsePattern=4, ValuePattern=5)
    auto.ToggleState = types.SimpleNamespace(On=1)
    auto.ExpandCollapseState = types.SimpleNamespace(Collapsed=0)
    auto.InitializeUIAutomationInCurrentThread = lambda: None
    auto.IsWindowVisible, auto.IsIconic = lambda h: True, lambda h: False
    comtypes = types.ModuleType("comtypes")
    comtypes.COMError = COMError
    monkeypatch.setitem(sys.modules, "uiautomation", auto)
    monkeypatch.setitem(sys.modules, "comtypes", comtypes)
    monkeypatch.delitem(sys.modules, "desktop_agent.backends.windows", raising=False)
    module = importlib.import_module("desktop_agent.backends.windows")
    monkeypatch.setattr(module, "program", {
        1: "notepad.exe", 2: "ApplicationFrameHost.exe", 3: "Calculator.exe"}.get)
    yield module
    sys.modules.pop("desktop_agent.backends.windows", None)


def test_windows_controls(win):
    save, field = Invoke(), Value("old")
    window = Control("Window", "Note", [
        Control("Edit", "Text", patterns={5: field}),
        Control("Button", "Save", patterns={1: save}),
        Control("Edit", "PIN", patterns={5: Value("1234")}, IsPassword=True),
        Control("Button", "Hidden", IsOffscreen=True),
        Control("Button", "Broken", patterns={1: Invoke(fails=True)}),
    ])
    store = Control("Window", "Calculator", [Control("Window", pid=3)], pid=2)
    taskbar = Control("Pane", "Taskbar", ClassName="Shell_TrayWnd")
    win.auto.GetRootControl = lambda: Control("Pane", children=[window, store, taskbar])
    backend = win.WindowsBackend()
    found = backend.list_windows()
    assert [(w.app, w.pid) for w in found] == [("notepad.exe", 1),
                                               ("Calculator (Calculator.exe)", 3)]
    text, button, pin, broken = backend.read_window(found[0], False)
    assert (text.role, text.text, text.editable) == ("edit", "old", True)
    assert pin.secret and pin.text is None
    assert backend.type_text(text, " new\nline", False) == "old new\nline"
    backend.click(button)
    assert save.count == 1
    with pytest.raises(win.DesktopError, match="may have worked"):
        backend.click(broken)


def test_start_menu(win, monkeypatch):
    listing = (b'\xef\xbb\xbf[{"Name":"Notepad","AppID":"n"},'
               b'{"Name":"Uninstall X","AppID":"u"},{"Name":"Web","AppID":"https://x"}]')
    monkeypatch.setattr(win.subprocess, "run",
                        lambda *a, **k: types.SimpleNamespace(stdout=listing))
    started = []
    monkeypatch.setattr(win.subprocess, "Popen", started.append)
    backend = win.WindowsBackend()
    apps = backend.list_apps()
    assert [a.name for a in apps] == ["Notepad"]
    backend.open_app(apps[0])
    assert started == [["explorer.exe", "shell:AppsFolder\\n"]]
