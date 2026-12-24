import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from test_core import Asker, FakeBackend

from desktop_agent.claude_cli import ClaudeAgent
from desktop_agent.config import ClaudeConfig, ConfigError, load_claude, save_claude
from desktop_agent.safety import Guard, Stopped
from desktop_agent.tools import Toolbox

pytestmark = pytest.mark.usefixtures("no_settle")


@pytest.fixture
def make(tmp_path, monkeypatch):
    command = tmp_path / "claude"
    command.write_text(f'#!/bin/sh\nexec "{sys.executable}" '
                       f'"{Path(__file__).with_name("fake_claude.py")}" "$@"\n')
    command.chmod(0o700)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not passed on")
    made = []

    def make(*answers):
        tools = Toolbox(FakeBackend(), Guard(Asker(*answers)), "ai.example")
        made.append(ClaudeAgent(ClaudeConfig(True), tools))
        return made[-1]

    yield make
    for agent in made:
        agent.close()


def test_every_step_goes_through_the_usual_checks(make):
    agent = make("yes", "no")
    count = len(agent.tools.definitions())
    process = agent.process
    assert agent.do_task("make it bold") == f"{count} tools; Clicked."
    assert "declined" in agent.do_task("again")
    assert agent.process is process  # kept, so it's quick and remembers
    assert agent.tools.backend.done.count(("click", "Bold")) == 1


def test_stop_ends_it_and_the_next_task_starts_again(make):
    agent = make("yes")
    agent.tools.guard.ask = lambda question: agent.tools.guard.stop.press() or "yes"
    with pytest.raises(Stopped):
        agent.do_task("make it bold")
    assert agent.process is None and ("click", "Bold") not in agent.tools.backend.done
    agent.tools.guard.stop.clear()
    agent.tools.guard.ask = lambda question: "yes"
    assert "Clicked" in agent.do_task("make it bold")


def test_failures_are_explained(make):
    agent = make()
    assert "stopped unexpectedly" in agent.do_task("crash")
    assert "hit your limit" in agent.do_task("limit")


def test_other_programs_cannot_use_the_tools(make):
    agent = make()
    with pytest.raises(urllib.error.HTTPError, match="401"):
        urllib.request.urlopen(f"http://127.0.0.1:{agent.port}/mcp", timeout=5)


def test_settings(monkeypatch, tmp_path):
    assert load_claude() is None
    save_claude(True)
    assert load_claude().model
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(ConfigError, match="isn't installed"):
        ClaudeAgent(load_claude(), None)
