"""Approvals, the action log and the stop switch."""

import json
import os
import re
import time
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

# Never read or controlled. Terminals would let the model run any command, and
# answer its own approval prompts.
BLOCKED_APPS = (
    "konsole", "yakuake", "alacritty", "kitty", "ghostty", "wezterm", "xterm",
    "foot", "terminal", "terminator", "tilix", "ptyxis",
    "keepass", "bitwarden", "1password", "kwallet", "seahorse", "proton pass",
    "polkit", "pinentry", "ksshaskpass",
    "command prompt", "powershell", "pwsh", "cmd.exe", "conhost", "mintty", "wsl.exe",
    "regedit",
    "registry editor", "windows security", "credential", "consent.exe",
)

# Clicks that ask every time, even after "always". A safety net, not a guarantee:
# it can't recognise every wording or language.
RISKY_WORDS = (
    "delete", "remove", "erase", "discard", "trash", "overwrite", "replace",
    "format", "reset", "uninstall", "install", "send", "submit", "publish",
    "post", "share", "pay", "buy", "purchase", "order", "confirm", "accept",
    "agree", "upload", "don't save", "shut down", "restart", "log out",
    "মুছ", "সরান", "বাতিল", "পাঠান", "ইনস্টল", "কিনুন", "নিশ্চিত",
)


# Asks before reading in each task, even in a window the tool opened: the page
# showing may be someone's email or bank.
BROWSERS = ("firefox", "chrom", "brave", "vivaldi", "opera", "edge", "librewolf",
            "zen browser", "epiphany", "falkon", "konqueror", "browser")


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state"
    path = Path(base) / "desktop-agent"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    return path


def printable(text: str) -> str:
    """Drop control characters, so on-screen text can't fake a prompt."""
    return "".join(c if c.isprintable() or c == "\n" else " " for c in text)


def one_line(text: str, limit: int = 200) -> str:
    text = " ".join(printable(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Stopped(Exception):
    pass


class Declined(Exception):
    pass


class StopSwitch:
    def __init__(self) -> None:
        self.path = state_dir() / "stop"

    def press(self) -> None:
        self.path.touch()

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)

    def check(self) -> None:
        if self.path.exists():
            raise Stopped("Stopped by the stop switch.")


class Guard:
    """ask(question) returns "yes", "no" or "always". With approve_all, the user has
    chosen in the settings never to be asked."""

    def __init__(self, ask: Callable[[str], str], stop: StopSwitch | None = None,
                 approve_all: bool = False):
        self.ask = ask
        self.stop = stop or StopSwitch()
        self.approve_all = approve_all
        self.allowed: set[tuple[str, str]] = set()
        self.log_path = state_dir() / "actions.jsonl"

    def approve(self, action: str, scope: str, question: str,
                every_time: bool = False) -> None:
        """Raise Declined unless the user agrees. "always" lasts for this run
        and covers only the same action in the same app."""
        self.stop.check()
        if self.approve_all:
            return
        key = (action, scope)
        if every_time or key not in self.allowed:
            answer = self.ask(one_line(question, 1200))
            if answer == "always" and not every_time:
                self.allowed.add(key)
            elif answer not in ("yes", "always"):
                self.log(action, scope, "declined")
                raise Declined("The user said no.")
        # The question may have been on screen for a while.
        self.stop.check()

    def log(self, action: str, target: str, result: str) -> None:
        entry = {
            "time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "action": action,
            "target": one_line(target),
            "result": one_line(result),
        }
        fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def is_blocked(name: str, pid: int, own_pids: set[int]) -> bool:
    return pid in own_pids or any(b in name.casefold() for b in BLOCKED_APPS)


def named_site(address: str, task: str) -> bool:
    """Whether the user's own words name this site, as in "open YouTube". Only for
    plain names like youtube.com, so a lookalike such as youtube.example asks."""
    host = (urlsplit(address).hostname or "").removeprefix("www.")
    if not host:
        return False
    if host in re.findall(r"[\w.-]+\w", task.casefold().replace("www.", "")):
        return True
    name, _, ending = host.rpartition(".")
    words = re.findall(r"\w+", task.casefold())
    # Speech may split a name, as in "you tube".
    spoken = {"".join(words[i:i + n]) for i in range(len(words)) for n in (1, 2, 3)}
    return ending in ("com", "org", "net") and len(name) > 2 and name in spoken


RISKY_KEYS = {"enter", "delete", "backspace", "alt", "ctrl"}
SAFE_SHORTCUTS = ({"ctrl", "c"}, {"ctrl", "v"}, {"ctrl", "a"}, {"ctrl", "z"},
                  {"ctrl", "f"}, {"ctrl", "home"}, {"ctrl", "end"})


def risky_keys(keys: list[str]) -> bool:
    return set(keys) not in SAFE_SHORTCUTS and bool(RISKY_KEYS & set(keys))


def is_browser(name: str) -> bool:
    return any(b in name.casefold() for b in BROWSERS)


def is_risky(label: str) -> bool:
    return any(word in label.casefold() for word in RISKY_WORDS)
