import json
import os
import sys
import time
from pathlib import Path

import pytest
from test_core import Asker, FakeBackend

from desktop_agent.agy_cli import MAX_BYTES, AgyAgent
from desktop_agent.config import AgyConfig, load_agy, save_agy
from desktop_agent.safety import Guard
from desktop_agent.tools import Toolbox

TALK = "1fe83bb9-ee99-4749-a301-000000000001"
pytestmark = pytest.mark.usefixtures("no_settle")


@pytest.fixture
def agent(tmp_path, monkeypatch):
    command = tmp_path / "agy"
    command.write_text(f'#!/bin/sh\nexec "{sys.executable}" '
                       f'"{Path(__file__).with_name("fake_agy.py")}" "$@"\n')
    command.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("CLEANED", str(tmp_path / "cleaned"))
    agent = AgyAgent(AgyConfig(True), Toolbox(FakeBackend(), Guard(Asker()), "ai.example"))
    yield agent
    agent.close()


def test_long_results_arrive_whole_in_parts(agent, monkeypatch):
    page = "\n".join(f"{n} বাংলা লেখা" for n in range(900))
    run = agent.tools.run
    monkeypatch.setattr(agent.tools, "run", lambda name, args: page
                        if name == "read_window" else run(name, args))
    whole, largest = json.loads(agent.do_task("read it"))
    assert whole == page
    assert largest < MAX_BYTES + 100
    assert (agent.tokens_in, agent.tokens_out) == (8, 2)


def test_only_this_user_can_read_the_connection_and_nothing_is_kept(agent, tmp_path):
    folder = Path(agent.folder.name)
    assert folder.stat().st_mode & 0o077 == 0
    saved = tmp_path / ".gemini/antigravity-cli/brain"
    (saved / TALK).mkdir(parents=True)
    (saved / "someone-elses").mkdir()
    assert "Quota is used up" in agent.do_task("limit")  # which also ends it
    for _ in range(50):
        if (tmp_path / "cleaned").exists() and (tmp_path / "cleaned").read_text():
            break
        time.sleep(0.1)
    assert (tmp_path / "cleaned").read_text() == f"--yes {TALK}"
    assert [p.name for p in saved.iterdir()] == ["someone-elses"]


def test_closing_before_any_task_leaves_nothing(agent, tmp_path):
    for _ in range(100):
        if not agent.events.empty():
            break
        time.sleep(0.1)
    agent.close()
    assert not agent.conversation
    for _ in range(50):
        if (tmp_path / "cleaned").exists() and (tmp_path / "cleaned").read_text():
            break
        time.sleep(0.1)
    assert TALK in (tmp_path / "cleaned").read_text()


def test_found_where_windows_installs_it(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(AgyAgent, "_start", lambda self: None)
    program = tmp_path / "agy/bin/agy.exe"
    program.parent.mkdir(parents=True)
    program.touch()
    tools = Toolbox(FakeBackend(), Guard(Asker()), "ai.example")
    assert AgyAgent(AgyConfig(True), tools).command == str(program)


def test_setting():
    assert load_agy() is None
    save_agy(True)
    assert load_agy().model
