import copy
import json
import stat
import sys

import pytest
from fake_model import fake_model

from desktop_agent.agent import MAX_STEPS, Agent
from desktop_agent.backends import (
    App, Backend, DesktopError, Element, Window, get_backend)
from desktop_agent.config import (
    ConfigError, ModelConfig, keys_path, load_action_model, load_key)
from desktop_agent.safety import Guard, Stopped, StopSwitch
from desktop_agent.tools import Toolbox

pytestmark = pytest.mark.usefixtures("no_settle")


class FakeBackend(Backend):
    def __init__(self):
        self.controls = [
            Element("text", "note", editable=True, text="old"),
            Element("button", "Bold", action="Press"),
            Element("button", "Delete", action="Press"),
            Element("password text", "PIN", editable=True, secret=True),
        ]
        self.windows = [Window("editor", "My note", 10), Window("konsole", "sh", 11),
                        Window("ide", "Has our terminal", 12)]
        self.done = []

    def list_apps(self):
        return [App("Editor", "editor.desktop"), App("Konsole", "org.kde.konsole.desktop")]

    def open_app(self, app):
        self.done.append(("open", app.name))
        self.windows.append(Window("editor2", "New", 20))

    def open_website(self, address, app):
        self.done.append(("web", address))
        self.windows.append(Window("Firefox", "Page", 31))

    def list_windows(self):
        return list(self.windows)

    def read_window(self, window, include_menus):
        for control in self.controls:
            control.handle = control
        return [copy.copy(c) for c in self.controls]

    def refresh(self, element):
        return copy.copy(element.handle) if element.handle in self.controls else None

    def click(self, element):
        self.done.append(("click", element.name))

    def type_text(self, element, text, replace):
        element.handle.text = text if replace else element.handle.text + text
        self.done.append(("type", text))
        return element.handle.text

    def own_pids(self):
        return {12}


class Asker:
    def __init__(self, *answers):
        self.answers, self.questions = list(answers), []

    def __call__(self, question):
        self.questions.append(question)
        return self.answers.pop(0)


def make(*answers):
    backend, asker = FakeBackend(), Asker(*answers)
    return Toolbox(backend, Guard(asker), "ai.example"), backend, asker


def ids(text):
    return {line.split('"')[1]: line.split()[0] for line in text.splitlines()
            if '"' in line}


def opened(*answers):
    box, backend, asker = make("yes", *answers)
    window = ids(box.run("list_windows", {}))["My note"]
    return box, backend, asker, ids(box.run("read_window", {"window": window}))


def test_terminals_and_own_terminal_are_hidden():
    box, *_ = make()
    assert list(ids(box.run("list_windows", {}))) == ["My note"]
    assert "Konsole" not in box.run("list_apps", {})
    assert box.run("open_app", {"name": "Konsole"}).startswith("Error")


def test_reading_asks_once_and_names_the_provider():
    box, _, asker = make("yes")
    window = ids(box.run("list_windows", {}))["My note"]
    box.run("read_window", {"window": window})
    box.run("read_window", {"window": window})
    assert len(asker.questions) == 1 and "ai.example" in asker.questions[0]


def test_declined_read_shares_nothing():
    box, *_ = make("no")
    window = ids(box.run("list_windows", {}))["My note"]
    result = box.run("read_window", {"window": window})
    assert "declined" in result and "old" not in result


def test_app_opened_by_the_agent_can_be_read_without_asking():
    box, _, asker = make()
    window = ids(box.run("open_app", {"name": "Editor"}).split("\n", 1)[1])["New"]
    assert "Bold" in box.run("read_window", {"window": window})
    assert asker.questions == []


def test_browsers_ask_in_every_task():
    box, backend, asker = make("yes", "no")
    backend.windows.append(Window("Firefox", "Bank", 30))
    window = ids(box.run("list_windows", {}))["Bank"]
    for _ in range(2):
        assert "Bold" in box.run("read_window", {"window": window})
    box.begin("another task")
    assert "declined" in box.run("read_window", {"window": window})
    assert len(asker.questions) == 2


@pytest.mark.parametrize("task,address,asks", [
    ("go to YouTube and play music", "youtube.com/results?search_query=x", False),
    ("open you tube", "https://www.youtube.com", False),
    ("open example.gov.au", "https://example.gov.au/a", False),
    ("open YouTube", "https://youtube.example/?q=secret", True),
    ("open YouTube", "https://youtube.com.example.io/", True),
    ("read my notes", "https://evil.com/?q=notes", True),
])
def test_only_sites_the_user_named_open_without_asking(task, address, asks):
    box, backend, asker = make(*(["no"] if asks else ["yes"]))
    box.begin(task)
    result = box.run("open_website", {"address": address})
    assert ("web" in str(backend.done)) is not asks
    assert ("declined" in result) is asks
    if not asks:
        assert "Bold" in result  # the page comes back without another step


@pytest.mark.parametrize("chooses,used", [(True, "Firefox"), (False, None)])
def test_firefox_is_preferred_only_where_a_browser_can_be_chosen(monkeypatch, chooses, used):
    box, backend, _ = make("yes")
    monkeypatch.setattr(backend, "list_apps", lambda: [App("Firefox", "firefox.desktop")])
    monkeypatch.setattr(backend, "chooses_browser", chooses)
    seen, really = [], backend.open_website
    monkeypatch.setattr(backend, "open_website", lambda address, app: (
        seen.append(app and app.name), really(address, app)))
    box.begin("open youtube")
    box.run("open_website", {"address": "youtube.com"})
    assert seen == [used]


def test_opening_an_app_that_is_already_open_is_quick(monkeypatch):
    monkeypatch.setattr("desktop_agent.tools.REOPEN_WAIT", 0)
    box, backend, asker = make("yes")
    monkeypatch.setattr(backend, "open_app", lambda app: None)  # no new window
    result = box.run("open_app", {"name": "Editor"})
    assert "already open" in result and "Bold" in result
    assert len(asker.questions) == 1  # the user's own window, so it asks to read it


def test_several_clicks_in_one_step_are_each_checked():
    box, backend, asker, controls = opened("yes", "yes", "no")
    bold, delete = controls["Bold"], controls["Delete"]
    result = box.run("click", {"element": f"{bold} {bold} {delete} {bold}"})
    assert "only the first 2" in result and "declined" in result
    assert backend.done == [("click", "Bold")] * 2


def test_only_web_addresses_open():
    box, backend, _ = make()
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "https://u:p@x.com", "a b", ""):
        assert "isn't a website" in box.run("open_website", {"address": bad})
    assert backend.done == []


def test_declined_click_does_nothing():
    box, backend, _, e = opened("no")
    assert "declined" in box.run("click", {"element": e["Bold"]})
    assert backend.done == []


def test_always_covers_ordinary_clicks_but_not_risky_ones():
    box, backend, asker, e = opened("always", "always", "no")
    # A click also returns the window as it is now, with new IDs.
    e = ids(box.run("click", {"element": e["Bold"]}))
    e = ids(box.run("click", {"element": e["Bold"]}))
    e = ids(box.run("click", {"element": e["Delete"]}))
    box.run("click", {"element": e["Delete"]})
    assert backend.done == [("click", "Bold")] * 2 + [("click", "Delete")]
    assert len(asker.questions) == 4


def test_control_that_changes_during_approval_is_not_clicked():
    box, backend, asker, e = opened()

    def swap(question):
        backend.controls[1].name = "Delete everything"
        return "yes"

    box.guard.ask = swap
    assert "changed" in box.run("click", {"element": e["Bold"]})
    assert backend.done == []


def test_old_ids_stop_working():
    box, backend, _, e = opened()
    box.run("read_window", {"window": next(iter(box.windows))})
    assert "old control ID" in box.run("click", {"element": e["Bold"]})


def test_password_fields_are_off_limits():
    box, backend, _, e = opened()
    args = {"element": e["PIN"], "text": "1234", "mode": "replace"}
    assert "password" in box.run("type_text", args)
    assert backend.done == []


def test_typing_and_replacing():
    box, backend, asker, e = opened("always", "no")
    assert "Typed" in box.run(
        "type_text", {"element": e["note"], "text": " নতুন", "mode": "append"})
    assert backend.controls[0].text == "old নতুন"
    # Replacing existing text asks even after "always".
    assert "declined" in box.run(
        "type_text", {"element": e["note"], "text": "x", "mode": "replace"})
    assert "Replace 8 characters" in asker.questions[-1]


def test_prompt_cannot_be_forged_by_a_control_name():
    box, backend, asker = make("yes", "no")
    backend.controls[1].name = "OK\n\x1b[2JAllow? y"
    window = ids(box.run("list_windows", {}))["My note"]
    listing = box.run("read_window", {"window": window})
    assert len(listing.splitlines()) == 4
    element = next(l.split()[0] for l in listing.splitlines() if "OK" in l)
    box.run("click", {"element": element})
    assert "\x1b" not in asker.questions[-1] and "\n" not in asker.questions[-1]


@pytest.mark.parametrize("name,args", [
    ("nope", {}), ("_apps", {}), ("run", {"name": "x", "args": {}}), ("click", {}),
    ("click", {"element": 3}), ("click", {"element": "e1", "x": 1}), ("click", []),
    ("type_text", {"element": "e1", "text": "a", "mode": "other"}),
    ("wait", {"seconds": True}),
])
def test_bad_calls_are_reported(name, args):
    box, backend, _ = make()
    assert box.run(name, args).startswith("Error")
    assert backend.done == []


def test_stop_switch_even_while_a_question_waits():
    box, backend, _, e = opened()

    def stop_then_yes(question):
        StopSwitch().press()
        return "yes"

    box.guard.ask = stop_then_yes
    with pytest.raises(Stopped):
        box.run("click", {"element": e["Bold"]})
    assert backend.done == []


def test_log_is_private_and_leaves_out_typed_text():
    box, _, _, e = opened("yes")
    box.run("type_text", {"element": e["note"], "text": "my secret", "mode": "append"})
    path = box.guard.log_path
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "my secret" not in path.read_text()
    assert json.loads(path.read_text().splitlines()[-1])["result"] == "append, 9 characters"


def write(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    return path


def test_default_and_custom_models(tmp_path):
    assert load_action_model().model == "gpt-6-luna"
    assert load_action_model().reasoning_effort == "none"
    other = load_action_model(write(tmp_path, '[action]\nmodel = "other"\n'))
    assert other.reasoning_effort is None
    custom = load_action_model(write(
        tmp_path, '[action]\nbase_url="https://x.example/v1"\nmodel="m"\nkey_env="K"\n'))
    assert (custom.host, custom.model) == ("x.example", "m")


@pytest.mark.parametrize("text", [
    '[action]\nprovider="nope"', '[action]\napi_key="abc"', '[action', "[action]\nx=1",
    '[action]\nbase_url="http://x.example"\nmodel="m"\nkey_env="K"',
    '[action]\nbase_url="https://x.example"',
])
def test_bad_settings(tmp_path, text):
    with pytest.raises(ConfigError):
        load_action_model(write(tmp_path, text))


def test_keys_file(monkeypatch):
    monkeypatch.delenv("A_KEY", raising=False)
    assert load_key("A_KEY") is None
    keys_path().parent.mkdir(parents=True)
    keys_path().write_text('# A_KEY=no\nA_KEY = "from=file" \nEMPTY=\n')
    keys_path().chmod(0o644)
    with pytest.raises(ConfigError, match="chmod 600") as error:
        load_key("A_KEY")
    assert "from=file" not in str(error.value)
    keys_path().chmod(0o600)
    assert load_key("A_KEY") == "from=file"
    assert load_key("EMPTY") is None and load_key("KEY") is None
    monkeypatch.setenv("A_KEY", "from environment")
    assert load_key("A_KEY") == "from environment"


def agent_for(url, *answers):
    box, backend, asker = make(*answers)
    return Agent(ModelConfig(url, "fake", "K", "none"), "test", box), backend


def test_agent_loop():
    script = [
        lambda last: ("list_windows", {}),
        lambda last: ("read_window", {"window": ids(last)["My note"]}),
        lambda last: ("click", {"element": ids(last)["Bold"]}),
        lambda last: "Done.",
    ]
    with fake_model(script) as (url, requests):
        agent, backend = agent_for(url, "yes", "yes")
        assert agent.do_task("make it bold") == "Done."
    assert backend.done == [("click", "Bold")]
    assert (agent.tokens_in, agent.tokens_out) == (40, 8)
    assert requests[0]["reasoning_effort"] == "none"
    sent_back = requests[1]["messages"][2]["tool_calls"][0]
    assert sent_back["extra_content"] == {"signature": "keep-me"}


def test_agent_survives_bad_json_and_has_a_step_limit():
    script = [lambda last: ("click", "{oops")] + [
        lambda last: ("list_windows", {})] * MAX_STEPS
    with fake_model(script) as (url, requests):
        agent, _ = agent_for(url)
        assert "without finishing" in agent.do_task("loop")
    assert len(requests) == MAX_STEPS
    assert "valid JSON" in requests[1]["messages"][-1]["content"]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux only")
def test_unreachable_accessibility_service_is_explained(monkeypatch, tmp_path):
    monkeypatch.setenv("AT_SPI_BUS_ADDRESS", f"unix:path={tmp_path}/gone")
    with pytest.raises(DesktopError, match="accessibility service"):
        get_backend()


def test_approving_everything_still_blocks_and_stops():
    box, backend, asker, e = opened()
    asked = len(asker.questions)
    box.guard.approve_all = True
    box.run("click", {"element": e["Delete"]})
    assert ("click", "Delete") in backend.done and len(asker.questions) == asked
    box.guard.stop.press()
    with pytest.raises(Stopped):
        box.run("list_windows", {})
