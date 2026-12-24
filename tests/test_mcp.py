import sys
import threading
from pathlib import Path

import pytest
from test_core import Asker, FakeBackend

from desktop_agent.config import ConfigError, load_mcp_servers, save_key
from desktop_agent.mcp_tools import McpTools
from desktop_agent.safety import Guard, Stopped
from desktop_agent.tools import Picture, Toolbox

SERVER = str(Path(__file__).with_name("mcp_server.py"))


def connect(tmp_path, *answers):
    path = tmp_path / "servers.toml"
    path.write_text(f"[mcp.web]\ncommand = '{sys.executable}'\nargs = ['{SERVER}']\n"
                    "pass_keys = ['PAGE_TOKEN']\n"
                    "[mcp.broken]\ncommand = '/no/such/program'\n")
    asker = Asker(*answers)
    mcp = McpTools(load_mcp_servers(path))
    return Toolbox(FakeBackend(), Guard(asker), "ai.example", mcp=mcp), asker


def test_using_a_server(tmp_path):
    save_key("PAGE_TOKEN", "given")
    save_key("OTHER", "private")
    box, asker = connect(tmp_path, "always", "always", "always", "no")
    assert "web__navigate" in str(box.definitions())
    assert len(box.mcp.problems) == 1 and "broken" in box.mcp.problems[0]
    for _ in range(2):  # "always" covers the second one
        result = box.run("web__navigate", {"url": "https://example.com"})
    assert result == "Opened https://example.com. Key: given, None"
    assert "ai.example" in asker.questions[0] and "example.com" in asker.questions[0]
    picture = box.run("web__screenshot", {})
    assert isinstance(picture, Picture) and picture.urls[0].startswith("data:image/png")
    assert "Error" in box.run("web__delete_page", {})
    assert "declined" in box.run("web__delete_page", {})  # asks every time


def test_numbered_items_are_named_and_risky_ones_always_ask(tmp_path):
    box, asker = connect(tmp_path, *["always"] * 8)

    def asks(step):
        before = len(asker.questions)
        box.run("web__act", {"steps": [step]})
        return len(asker.questions) > before

    box.run("web__snapshot", {})
    box.run("web__extract", {})  # a page's own words can't rename an item
    box.run("web__open_with_text", {})
    assert asks({"action": "click", "ref": 1})
    assert '[1] is link "Home"' in asker.questions[-1]
    assert not asks({"action": "click", "ref": 1})  # "always" covers it
    assert asks({"action": "click", "ref": 2})
    assert "Delete account" in asker.questions[-1]
    assert asks({"action": "click", "ref": 9}) and "unknown" in asker.questions[-1]
    assert asks({"action": "click", "selector": "#x"})
    assert asks({"action": "upload", "ref": 1, "filePath": "/home/a"})


def test_servers_end_with_the_program(tmp_path):
    path = tmp_path / "servers.toml"
    path.write_text(f"[mcp.web]\ncommand = '{sys.executable}'\nargs = ['{SERVER}']\n")
    mcp = McpTools(load_mcp_servers(path))
    mcp.close()
    assert all(held.done() for held in mcp.held) and not mcp.clients


def test_stop_interrupts_a_slow_tool(tmp_path):
    box, _ = connect(tmp_path, "yes")
    threading.Timer(0.5, box.guard.stop.press).start()
    with pytest.raises(Stopped):
        box.run("web__slow", {})


@pytest.mark.parametrize("text", [
    "[mcp.a]\nargs = []", "[mcp.a]\nurl = 'http://example.com/mcp'",
    "[mcp.a]\ncommand = 'x'\nurl = 'https://x.example'", "[mcp.a]\ntoken = 'x'"])
def test_bad_settings(tmp_path, text):
    path = tmp_path / "servers.toml"
    path.write_text(text)
    with pytest.raises(ConfigError):
        load_mcp_servers(path)
