"""On a real Windows desktop: opens Notepad and works it, then closes it. Run by
hand or by the Windows workflow, never on a PC with unsaved work in Notepad."""

import re
import sys
import time

import pytest

if sys.platform != "win32":
    pytest.skip("needs Windows", allow_module_level=True)

from desktop_agent.backends import get_backend
from desktop_agent.safety import Guard
from desktop_agent.tools import Toolbox


@pytest.fixture(scope="module")
def backend():
    return get_backend()


def notepad(box):
    return next((w for w in box.screen.windows() if "notepad" in w.app.casefold()), None)


def test_notepad(backend):
    box = Toolbox(backend, Guard(lambda question: "yes", approve_all=True), "test")
    box.begin("write in Notepad")
    print(box.run("list_apps", {"search": "note"}))
    opened = box.run("open_app", {"name": "Notepad"})
    print(opened)
    assert "Error" not in opened and notepad(box)
    text = box.run("read_window", {"window": "Notepad"})
    print(text)
    field = re.search(r"(e\d+) (?:document|edit)\b", text)[1]
    print(box.run("type_text", {"element": field, "text": "বাংলা and English",
                                "mode": "replace"}))
    assert "বাংলা and English" in box.run("read_window", {"window": "Notepad"})
    for action, right in (
            ("minimise", lambda w: w.minimized), ("focus", lambda w: w.active),
            ("left_half", lambda w: not w.minimized),
            ("maximise", lambda w: not w.minimized)):
        print(action, box.run("manage_window", {"window": "Notepad", "action": action}))
        assert right(notepad(box)), action
    box.run("type_text", {"element": re.search(
        r"(e\d+) (?:document|edit)\b", box.run("read_window", {"window": "Notepad"}))[1],
        "text": "", "mode": "replace"})
    print(box.run("manage_window", {"window": "Notepad", "action": "close"}))
    time.sleep(1)
    print(box.run("list_windows", {}))


def test_the_window_opens(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    from PyQt6.QtWidgets import QApplication

    from desktop_agent import app

    application = QApplication.instance() or QApplication([])
    window = app.Window(app.Core())
    window.show()
    application.processEvents()
    assert window.isVisible()
    window.tray = None
    window.deleteLater()
