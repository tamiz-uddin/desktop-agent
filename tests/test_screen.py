import pytest
from test_core import Asker, FakeBackend

from desktop_agent.backends import Screen, ScreenWindow
from desktop_agent.config import (
    ConfigError, config_path, keys_path, load_action_model, load_key,
    load_screen_control, save_key, save_screen_control)
from desktop_agent.safety import Guard, risky_keys
from desktop_agent.tools import Picture, Toolbox

pytestmark = pytest.mark.usefixtures("no_settle")


class FakeScreen(Screen):
    def __init__(self):
        self.shown = [ScreenWindow("t", "sh", "org.kde.konsole", 11, 0, 0, 900, 900),
                      ScreenWindow("g", "Game", "game", 40, 100, 50, 400, 300)]
        self.done, self.stuck = [], False
        self.active = "t"

    def windows(self):
        for w in self.shown:
            w.active = w.id == self.active
        return [ScreenWindow(**vars(w)) for w in self.shown]

    def focus(self, window):
        if not self.stuck:
            self.active = window.id

    def arrange(self, window, action):
        target = next(w for w in self.shown if w.id == window.id)
        if action == "close" and not self.stuck:
            self.shown.remove(target)
        target.minimized = action == "minimise"

    def picture(self, window, limit):
        return b"png", 0.5

    def click(self, x, y, button, double):
        self.done.append(("click", x, y, button, double))

    def scroll(self, x, y, steps):
        self.done.append(("scroll", x, y, steps))

    def press(self, keys):
        self.done.append(("press", keys))

    def write(self, text):
        self.done.append(("write", text))


def make(*answers, on=True):
    backend, asker, screen = FakeBackend(), Asker(*answers), FakeScreen()
    backend.screen = lambda: screen
    box = Toolbox(backend, Guard(asker), "ai.example", on)
    listing = box.run("list_windows", {})
    return box, screen, asker, listing


def looked(*answers):
    box, screen, asker, _ = make("yes", *answers)
    assert isinstance(box.run("look", {"window": "w1"}), Picture)
    return box, screen, asker


CLICK = {"window": "w1", "x": 10, "y": 20, "what": "Start"}


def test_off_unless_turned_on():
    box, _, _, listing = make(on=False)
    assert "Game" in listing and "turned off" in box.run("look", {"window": "w1"})
    assert "look" not in str(box.definitions())


def test_terminals_are_hidden_and_pictures_ask():
    box, _, asker, listing = make("no")
    assert "Game" in listing and "konsole" not in listing
    assert "declined" in box.run("look", {"window": "w1"})
    assert "ai.example" in asker.questions[0]


def test_click_lands_where_the_picture_showed_it():
    box, screen, asker = looked("yes")
    assert "Clicked" in box.run("click_at", CLICK)
    assert screen.done == [("click", 120, 90, "left", False)]
    assert "Start" in asker.questions[-1]


@pytest.mark.parametrize("change,reason", [
    (lambda s: setattr(s.shown[1], "x", 300), "moved"),
    (lambda s: s.shown.pop(), "gone"),
    (lambda s: (setattr(s, "active", "t"), setattr(s, "stuck", True)), "front"),
    (lambda s: s.shown.append(ScreenWindow("p", "Pop", "p", 50, 0, 0, 900, 900)),
     "covering"),
])
def test_nothing_is_clicked_if_the_screen_changed_during_the_question(change, reason):
    box, screen, asker = looked()

    def answer(question):
        change(screen)
        return "yes"

    box.guard.ask = answer
    assert reason in box.run("click_at", CLICK)
    assert screen.done == []


def test_clicking_needs_a_picture_and_a_point_inside_the_window():
    box, screen, _, _ = make()
    assert "Look at" in box.run("click_at", CLICK)
    box, screen, _ = looked()
    assert "outside" in box.run("click_at", CLICK | {"x": 5000})
    assert screen.done == []


def test_windows_can_be_managed_by_name_without_screen_control():
    box, screen, asker, _ = make("yes", on=False)
    run = lambda window, action: box.run(
        "manage_window", {"window": window, "action": action})
    assert "Done" in run("game", "minimise") and screen.shown[1].minimized
    assert "minimised" in box.run("list_windows", {})
    assert "Done" in run("w1", "focus") and screen.active == "g"
    assert asker.questions == []  # nothing is lost by these
    assert "Done" in run("Game", "close") and len(screen.shown) == 1
    assert "Close" in asker.questions[0]
    assert "off limits" in run("konsole", "close")  # terminals stay hidden


def test_closing_a_window_with_unsaved_work_is_not_forced():
    box, screen, asker, _ = make("yes", "no", on=False)
    screen.stuck = True
    close = {"window": "Game", "action": "close"}
    assert "Still open" in box.run("manage_window", close)
    assert "declined" in box.run("manage_window", close)
    assert "Only minimise" in box.run("manage_window", close | {"window": "all"})


def test_a_window_without_readable_controls_says_so():
    box, *_ = make(on=False)
    assert "not readable" in box.run("list_windows", {})
    assert "Settings" in box.run("read_window", {"window": "Game"})


def test_typing_refocuses_after_the_question_and_risky_keys_always_ask():
    box, screen, asker = looked("always", "yes", "always", "yes", "always")
    box.run("type_keys", {"window": "w1", "text": "hello"})
    box.run("type_keys", {"window": "w1", "text": "send\n"})  # Enter can send it
    box.run("press_keys", {"window": "w1", "keys": "enter"})
    box.run("press_keys", {"window": "w1", "keys": "Enter"})
    box.run("press_keys", {"window": "w1", "keys": "tab"})
    box.run("press_keys", {"window": "w1", "keys": "down"})
    assert asker.answers == [] and len(screen.done) == 6
    assert "Error" in box.run("press_keys", {"window": "w1", "keys": "super+x"})
    assert risky_keys(["alt", "f4"]) and not risky_keys(["ctrl", "c"])


def test_settings_change_only_their_own_line():
    path = config_path()
    path.parent.mkdir(parents=True)
    path.write_text('# mine\n[action]\nprovider = "gemini"\n')
    for on in (True, False, True):
        save_screen_control(on)
        assert load_screen_control() is on
    assert path.read_text().count("[screen]") == 1 and "# mine" in path.read_text()
    assert load_action_model().model == "gemini-3.5-flash-lite"
    path.write_text("[screen]\nenabled = 3\n")
    with pytest.raises(ConfigError):
        load_screen_control()


def test_saving_a_key_keeps_the_others_private():
    save_key("ONE", "first")
    save_key("TWO", "second")
    save_key("ONE", "changed")
    assert (load_key("ONE"), load_key("TWO")) == ("changed", "second")
    assert keys_path().stat().st_mode & 0o777 == 0o600
