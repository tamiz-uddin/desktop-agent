import os
import time

import pytest
from fake_model import fake_model

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402
from test_core import FakeBackend  # noqa: E402

from desktop_agent import app as ui  # noqa: E402
from desktop_agent.config import (  # noqa: E402
    config_path, load_agy, load_approve_all, load_claude)

pytestmark = pytest.mark.usefixtures("no_settle")


@pytest.fixture
def window(monkeypatch):
    application = QApplication.instance() or QApplication([])
    backend = FakeBackend()
    monkeypatch.setattr("desktop_agent.session.get_backend", lambda: backend)
    monkeypatch.setattr(ui, "GUARD_TIME", 0)
    monkeypatch.setenv("FAKE", "test")
    w = ui.Window(ui.Core())
    w.backend, w.application = backend, application
    yield w
    w.core.stop.press()
    w.tray = None
    w.deleteLater()


def until(window, done, seconds=5):
    end = time.monotonic() + seconds
    while not done():
        assert time.monotonic() < end, window.log.toPlainText()
        window.application.processEvents()
        time.sleep(0.01)


def use(url):
    config_path().parent.mkdir(parents=True, exist_ok=True)
    config_path().write_text(
        f'[action]\nbase_url = "{url}"\nmodel = "fake"\nkey_env = "FAKE"\n')


def line(text, part):
    return next(x.split()[0] for x in text.splitlines() if part in x)


SCRIPT = [
    lambda last: ("open_app", {"name": "Editor"}),
    lambda last: ("read_window", {"window": line(last, "New")}),
    lambda last: ("click", {"element": line(last, "Bold")}),
    lambda last: "Finished." if "Clicked" in last else f"Not done: {last}",
]


@pytest.mark.parametrize("answer,ending,clicked", [
    ("Yes", "Finished.", True), ("No", "Not done", False)])
def test_task_with_an_approval(window, answer, ending, clicked):
    with fake_model(SCRIPT) as (url, _):
        use(url)
        window.entry.setText("make it bold")
        window.send()
        until(window, lambda: window.question)
        assert "Bold" in window.approval_text.text()
        button = next(b for b in window.answers if b.text() == answer)
        until(window, button.isEnabled)
        button.click()
        until(window, lambda: not window.working)
    assert ending in window.log.toPlainText()
    assert (("click", "Bold") in window.backend.done) is clicked
    window.load_history()
    assert "Editor" in window.history.item(window.history.count() - 1).text()


def test_stop_withdraws_the_question(window):
    with fake_model(SCRIPT) as (url, _):
        use(url)
        window.entry.setText("make it bold")
        window.send()
        until(window, lambda: window.question)
        window.stop_task()
        until(window, lambda: not window.working)
    assert window.question is None and "stopped" in window.log.toPlainText()
    assert ("click", "Bold") not in window.backend.done


def test_missing_key_is_explained(window, monkeypatch):
    use("https://ai.example/v1")
    monkeypatch.delenv("FAKE")
    window.entry.setText("x")
    window.send()
    until(window, lambda: not window.working)
    assert "FAKE isn't set" in window.log.toPlainText()


def test_start_at_login(window, monkeypatch, tmp_path):
    monkeypatch.setattr(ui, "launcher", lambda: tmp_path / "desktop-agent-app")
    ui.set_login(True)
    assert ui.login_enabled() and "--hidden" in ui._login_file().read_text()
    ui.set_login(False)
    assert not ui.login_enabled()


def test_approving_everything_from_the_settings(window):
    with fake_model(SCRIPT) as (url, _):
        use(url)
        window.approve_box.setChecked(True)
        assert load_approve_all()
        window.entry.setText("make it bold")
        window.send()
        until(window, lambda: not window.working)
    assert "Finished." in window.log.toPlainText()
    assert ("click", "Bold") in window.backend.done
    window.approve_box.setChecked(False)
    assert not load_approve_all() and not window.core.agent.tools.guard.approve_all


def test_only_one_program_does_the_thinking(window, monkeypatch):
    monkeypatch.setattr(window.core, "prepare", lambda: None)
    window.claude_box.setChecked(True)
    window.agy_box.setChecked(True)
    assert not window.claude_box.isChecked()
    assert load_agy() and not load_claude()
    window.agy_box.setChecked(False)
    assert not load_agy() and not load_claude()
