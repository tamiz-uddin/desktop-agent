"""The actions the model can take. Shared by every operating system."""

import base64
import json
import re
import time
from collections import Counter
from dataclasses import dataclass
from itertools import count
from typing import Any
from urllib.parse import urlsplit

from .backends import (
    App, Backend, DesktopError, Element, Screen, ScreenWindow, Window)
from .safety import (
    Declined, Guard, is_blocked, is_browser, is_risky, named_site, one_line,
    risky_keys)

MAX_ELEMENTS = 200
MAX_TEXT = 4000
OPEN_WAIT = 10
REOPEN_WAIT = 2  # when no new window is likely, or it could not be read
MANAGE_WAIT = 2  # for a window to minimise, close and so on
PAGE_CONTROLS = 40  # an empty browser window has about 25
MAX_PICTURE = 1280  # pixels on the longer side
SETTLE = 0.6  # lets the window update, so the model's next read isn't too early


@dataclass
class Picture:
    text: str
    urls: list[str]


def _png(data: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(data).decode()


def _tool(name: str, description: str, /, **properties: dict) -> dict:
    required = [k for k, v in properties.items() if not v.pop("optional", False)]
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties,
                "required": required,
                "additionalProperties": False,
            },
        },
    }


# How to tell that each action worked, given the window as it is now.
_ARRANGED = {
    "focus": lambda w: w.active, "minimise": lambda w: w.minimized,
    "maximise": lambda w: not w.minimized, "restore": lambda w: not w.minimized,
    "close": lambda w: False, "left_half": lambda w: not w.minimized,
    "right_half": lambda w: not w.minimized,
}


def _arranged(window: ScreenWindow | None, action: str) -> bool:
    return action == "close" if window is None else _ARRANGED[action](window)


def tool_definitions() -> list[dict]:
    return [
        _tool("list_apps", "List installed apps that can be opened.",
              search={"type": "string", "optional": True,
                      "description": "Only names containing this."}),
        _tool("open_app", "Open an installed app by its name from list_apps.",
              name={"type": "string"}),
        _tool("open_website",
              "Open a website in a browser and read it. Always use this instead of typing "
              "in the address bar. To search a site, put the search in the address, such "
              "as https://www.youtube.com/results?search_query=calm+music.",
              address={"type": "string"},
              browser={"type": "string", "optional": True,
                       "description": "A browser's name from list_apps, only if the user "
                                      "named one."}),
        _tool("list_windows", "List open windows and their IDs."),
        _tool("manage_window",
              "Bring a window to the front, minimise, maximise, restore or close it, or "
              "put it on one half of the screen. Works for every listed window.",
              window={"type": "string", "description": "Window ID or the app's name, or "
                                                       "all to minimise everything."},
              action={"type": "string", "enum": list(_ARRANGED)}),
        _tool("read_window",
              "Read a window's controls and text, with an ID for each control. "
              "IDs from an earlier read of the same window stop working.",
              window={"type": "string",
                      "description": "Window ID, such as w1, or the app's name."},
              search={"type": "string", "optional": True,
                      "description": "Only controls whose name or text contains this."},
              menus={"type": "boolean", "optional": True,
                     "description": "Include entries inside closed menus. These can "
                                    "be clicked directly, without opening the menu."}),
        _tool("click", "Click a control marked clickable, or select one marked "
              "selectable. Give several at once when you know them all, such as the "
              "keys of a calculator.",
              element={"type": "string",
                       "description": "Control ID, such as e12, or several in order, "
                                      "such as e12 e15 e12."}),
        _tool("type_text", "Type into an editable control.",
              element={"type": "string", "description": "Control ID, such as e12."},
              text={"type": "string"},
              mode={"type": "string", "enum": ["append", "replace"],
                    "description": "append keeps the existing text; replace "
                                   "removes it first."}),
        _tool("wait", "Wait for something to load.",
              seconds={"type": "number", "description": "At most 10."}),
    ]


_WINDOW = {"type": "string", "description": "Window ID, such as w1."}
_X = {"type": "number", "description": "Pixels from the left of the latest picture."}
_Y = {"type": "number", "description": "Pixels from the top of the latest picture."}


def screen_definitions() -> list[dict]:
    return [
        _tool("look", "Bring a window to the front and get a picture of it. Use "
              "this and the tools below only when read_window doesn't show what you need.",
              window=_WINDOW),
        _tool("click_at", "Click a point in the latest picture. Look again afterwards.",
              window=_WINDOW, x=_X, y=_Y,
              what={"type": "string", "description": "What is at that point, for the "
                                                     "user to approve."},
              kind={"type": "string", "enum": ["left", "right", "double"],
                    "optional": True}),
        _tool("scroll_at", "Scroll at a point in the latest picture.",
              window=_WINDOW, x=_X, y=_Y,
              steps={"type": "number", "description": "Positive is down, negative up."}),
        _tool("type_keys", "Type text where the cursor is in a window, as if on the "
              "keyboard. Click the right place first.",
              window=_WINDOW, text={"type": "string"}),
        _tool("press_keys", "Press one key or shortcut in a window.",
              window=_WINDOW,
              keys={"type": "string", "description": "Such as enter, tab, down or "
                                                     "ctrl+s."}),
    ]


_SCHEMAS = {t["function"]["name"]: t["function"]["parameters"]
            for t in tool_definitions() + screen_definitions()}
EMPTY_ROLES = {"section", "panel", "filler", "landmark", "article", "list", "list item",
               "paragraph", "static", "form", "grouping", "scroll pane", "group", "pane",
               "internal frame", "notification", "image", "separator"}
_SCREEN_TOOLS = tuple(t["function"]["name"] for t in screen_definitions())
KEYS = {"enter", "tab", "escape", "backspace", "delete", "space", "home", "end", "left",
        "up", "right", "down", "pageup", "pagedown", "ctrl", "shift", "alt",
        *(f"f{n}" for n in range(1, 13))}
_TYPES = {"string": str, "boolean": bool, "number": (int, float)}


def _validate(name: str, args: Any) -> None:
    schema = _SCHEMAS.get(name)
    if schema is None:
        raise DesktopError(f"There is no tool called {name}.")
    if not isinstance(args, dict):
        raise DesktopError("Tool arguments must be a JSON object.")
    if missing := [k for k in schema["required"] if k not in args]:
        raise DesktopError(f"Missing: {', '.join(missing)}.")
    for key, value in args.items():
        spec = schema["properties"].get(key)
        if spec is None:
            raise DesktopError(f"{name} doesn't take {key}.")
        wrong_type = not isinstance(value, _TYPES[spec["type"]]) or (
            spec["type"] == "number" and isinstance(value, bool))
        if wrong_type or value not in spec.get("enum", [value]):
            raise DesktopError(f"{key} has the wrong kind of value.")


def _quote(text: str, limit: int = 200) -> str:
    return json.dumps(one_line(text, limit), ensure_ascii=False)


class Toolbox:
    def __init__(self, backend: Backend, guard: Guard, provider: str,
                 screen_control: bool = False, mcp=None):
        self.backend = backend
        self.guard = guard
        self.provider = provider  # named when asking to share a window's contents
        self.windows: dict[str, Window] = {}
        self.elements: dict[str, tuple[Window, Element]] = {}
        self.readable_pids: set[int] = set()
        self.task = ""
        self.task_browsers: set[int] = set()  # may be read until the task ends
        self.screen_control = screen_control
        self.mcp = mcp
        self._screen: Screen | None = None
        self.shown: dict[str, ScreenWindow] = {}  # by the same IDs as windows
        self._known: dict[str, str] = {}
        # The window as it was in its latest picture, and picture pixels per unit.
        self.looked: dict[str, tuple[ScreenWindow, float]] = {}
        self._window_ids = count(1)
        self._element_ids = count(1)

    def begin(self, task: str) -> None:
        self.task = task
        self.task_browsers = set()

    def definitions(self) -> list[dict]:
        return (tool_definitions()
                + (screen_definitions() if self.screen_control else [])
                + ([t.definition for t in self.mcp.tools.values()] if self.mcp else []))

    def run(self, name: str, args: Any) -> str | Picture:
        """Run one tool call. Problems come back as text for the model;
        only Stopped is raised."""
        self.guard.stop.check()
        try:
            if self.mcp and name in self.mcp.tools:
                return self._use_mcp(name, args)
            _validate(name, args)
            if name in _SCREEN_TOOLS and not self.screen_control:
                raise DesktopError("Screen control is turned off.")
            return getattr(self, name)(**args)
        except Declined:
            return ("The user declined this. Don't try it again or work around "
                    "it. Do something else, or stop and explain.")
        except DesktopError as e:
            if name in ("open_app", "open_website", "manage_window", "click",
                        "type_text") + _SCREEN_TOOLS:
                self.guard.log(name, str(args.get("element") or args.get("name")
                                   or args.get("address")
                                   or args.get("window", ""))
                               if isinstance(args, dict) else "", f"error: {e}")
            return f"Error: {e}"

    def _use_mcp(self, name: str, args: Any) -> str | Picture:
        if not isinstance(args, dict):
            raise DesktopError("Tool arguments must be a JSON object.")
        tool = self.mcp.tools[name]
        given = json.dumps(args, ensure_ascii=False)
        names, unknown = self.mcp.describe(name, args)
        details = f"{names}. {given}" if names else given
        self.guard.approve(
            "mcp", f"{tool.server}: {tool.name}",
            f"Use {_quote(tool.name)} from {tool.server}"
            f"{' with ' + one_line(details, 1000) if args else ''}? "
            f"The result goes to {self.provider}.",
            every_time=unknown or len(details) > 1000
            or is_risky(f"{tool.name} {details}"))
        try:
            text, pictures = self.mcp.call(name, args, self.guard.stop)
        except DesktopError as e:
            self.guard.log("mcp", f"{tool.server}: {tool.name}", f"error: {e}")
            raise
        self.guard.log("mcp", f"{tool.server}: {tool.name}",
                       "error" if text.startswith("Error: ") else "ok")
        return Picture(text, pictures) if pictures else text

    def app_names(self) -> list[str]:
        return [a.name for a in self._apps()]

    def list_apps(self, search: str = "") -> str:
        names = [a.name for a in self._apps() if search.casefold() in a.name.casefold()]
        return "\n".join(_quote(n) for n in names) or "No matching apps."

    def open_app(self, name: str) -> str:
        matches = [a for a in self._apps() if a.name.casefold() == name.casefold()]
        if not matches:
            raise DesktopError("No app with exactly that name. Use list_apps.")
        app = matches[0]
        return self._open(lambda: self.backend.open_app(app), "open_app", app.name)

    def open_website(self, address: str, browser: str = "") -> str:
        if "://" not in address:
            address = "https://" + address
        try:
            parts = urlsplit(address)
            valid = parts.scheme in ("http", "https") and parts.hostname \
                and not parts.username and (parts.port or True)  # a bad port raises
        except ValueError:
            valid = False
        if not valid or not address.isprintable() or " " in address:
            raise DesktopError("That isn't a website address.")
        apps = {a.name.casefold(): a for a in self._apps()}
        # Firefox by default: it lets the tool see pages, which the others may not.
        wanted = browser.casefold() or "firefox"
        app = apps.get(wanted) or next(
            (a for name, a in apps.items() if wanted in name and is_browser(name)), None)
        if browser and not (app and is_browser(app.name)):
            raise DesktopError("No browser with that name. Use list_apps.")
        if not browser and not self.backend.chooses_browser:
            app = None
        # An address can carry information out, so only sites the user named are free.
        if not named_site(address, self.task):
            self.guard.approve("open_website", parts.hostname,
                               f"Open {_quote(address, 300)}?")
        return self._open(lambda: self.backend.open_website(address, app),
                          "open_website", parts.hostname)

    def _open(self, start, action: str, target: str) -> str:
        windows = [w for w in self.backend.list_windows() if not self._blocked(w)]
        before = Counter((w.pid, w.title) for w in windows)
        desktop = self._desktop()
        shown_before = {w.id for w in desktop}
        pids_before = {w.pid for w in windows + desktop}
        appeared = None
        name = target.casefold()
        already = [w for w in windows if action == "open_app" and w.app
                   and (w.app.casefold() in name or name in w.app.casefold())]
        # Firefox is the only browser that shows its windows to this tool.
        hidden = action == "open_app" and is_browser(name) and "firefox" not in name
        start()
        self.guard.log(action, target, "ok")
        deadline = time.monotonic() + (REOPEN_WAIT if already or hidden else OPEN_WAIT)
        while time.monotonic() < deadline:
            self.guard.stop.check()
            windows = [w for w in self.backend.list_windows() if not self._blocked(w)]
            counts = Counter((w.pid, w.title) for w in windows)
            new = [w for w in windows
                   if counts[w.pid, w.title] > before[w.pid, w.title]]
            if new:
                # Only an app that wasn't running: another window of an app the
                # user already had open may show their own work.
                self.readable_pids |= {w.pid for w in new} - pids_before
                time.sleep(SETTLE)
                return "Opened.\n" + self.list_windows() + self._contents(new[0])
            if any(w.id not in shown_before for w in self._desktop()):
                appeared = appeared or time.monotonic()
                if time.monotonic() - appeared > REOPEN_WAIT:
                    return "Opened.\n" + self.list_windows()
            time.sleep(0.3)
        if already:
            return ("It was already open.\n" + self.list_windows()
                    + self._contents(already[-1]))
        if action == "open_website":  # it may have replaced a page of the same title
            return "Opened.\n" + self.list_windows()
        return ("Started, but no readable window appeared. It may still be "
                "loading, or may not expose its controls.")

    def list_windows(self) -> str:
        readable = [w for w in self.backend.list_windows() if not self._blocked(w)]
        windows, shown = {}, {}
        for d in self._desktop():
            same = [w for w in readable if w.pid == d.pid]
            match = next((w for w in same if one_line(w.title) == one_line(d.title)),
                         same[0] if len(same) == 1 else None)
            if match:
                readable.remove(match)
            if d.id not in self._known:  # keeps its ID for as long as it's open
                self._known[d.id] = f"w{next(self._window_ids)}"
            i = self._known[d.id]
            windows[i] = match or Window(d.app, d.title, d.pid, readable=False)
            shown[i] = d
        for w in readable:
            windows[f"w{next(self._window_ids)}"] = w
        self.windows, self.shown = windows, shown
        return "\n".join(self._window_line(i) for i in windows) or "No windows."

    def _window_line(self, i: str) -> str:
        w, d = self.windows[i], self.shown.get(i)
        notes = [f"app: {_quote(w.app)}"]
        if d and d.active:
            notes.append("in front")
        if d and d.minimized:
            notes.append("minimised")
        if not w.readable:
            notes.append("controls not readable")
        return f"{i} {_quote(w.title)} ({', '.join(notes)})"

    def _desktop(self) -> list[ScreenWindow]:
        """Every window as the desktop knows it, if the desktop can say."""
        try:
            return [w for w in self.screen.windows() if not self._screen_blocked(w)]
        except DesktopError:
            return []

    def _find(self, window: str) -> str:
        """The ID of the window with this ID, or of this app or title."""
        if window in self.windows:
            return window
        self.list_windows()
        name = window.strip().casefold()
        if not name or window in self.windows:
            return window
        found = [i for i, w in self.windows.items() if name in w.app.casefold()] \
            or [i for i, w in self.windows.items() if name in w.title.casefold()]
        if len(found) == 1:
            return found[0]
        which = "\n".join(map(self._window_line, found or self.windows))
        raise DesktopError(("Several windows match. Use an ID:\n" if found else
                            "No such window, or it's off limits. Open now:\n") + which)

    def manage_window(self, window: str, action: str) -> str:
        self.list_windows()
        if window.casefold() == "all":
            if action != "minimise":
                raise DesktopError("Only minimise works on all windows at once.")
            targets = [i for i, d in self.shown.items() if not d.minimized]
        else:
            targets = [self._find(window)]
        for i in targets:
            target = self.shown.get(i)
            if target is None:
                raise DesktopError("This desktop doesn't let that window be managed.")
            if action == "close":
                self.guard.approve(
                    "close", self._scope(target),
                    f"Close {_quote(target.title)} ({target.app})?", every_time=True)
            if action == "focus":
                self.screen.focus(target)
            else:
                self.screen.arrange(target, action)
            self.guard.log("manage_window", target.app, action)
        waiting = set(targets)
        deadline = time.monotonic() + MANAGE_WAIT
        while waiting and time.monotonic() < deadline:
            self.guard.stop.check()
            now = {w.id: w for w in self._desktop()}
            waiting = {i for i in waiting
                       if not _arranged(now.get(self.shown[i].id), action)}
            time.sleep(0.05 if waiting else 0)
        stuck = [self.windows[i].title for i in waiting]
        listing = self.list_windows()
        if stuck and action == "close":
            return ("Still open. It may be asking whether to save; read it, and ask the "
                    "user rather than discarding their work.\n" + listing)
        if stuck:
            return f"{', '.join(map(_quote, stuck))} didn't {action}.\n" + listing
        return "Done.\n" + listing

    def read_window(self, window: str, search: str = "", menus: bool = False) -> str:
        target = self.windows[self._find(window)]
        if not target.readable:
            raise DesktopError(
                "This window doesn't expose its controls. " + (
                    "Use look instead." if self.screen_control else
                    "Tell the user that Settings has two options for this: controlling "
                    "apps that are already open, and using pictures."))
        self._approve_reading(target)
        return self._read(target, search, menus)

    def _contents(self, window: Window) -> str:
        """What a window shows now, to save the model a step. The user is asked, if
        needed, as for any other read."""
        now = [w for w in self.windows.values() if w.pid == window.pid and w.readable]
        # The same window if its title is unchanged, or else the app's only one.
        match = next((w for w in now if w.title == window.title), None) \
            or (now[0] if len(now) == 1 else None)
        if match is None:
            return "\nRead the window to see it."
        try:
            self._approve_reading(match)
        except Declined:
            return "\nThe user doesn't want this window read."
        if is_browser(match.app):
            self._wait_for_page(match)
        name = next(i for i, w in self.windows.items() if w is match)
        return f"\n{name} now shows:\n" + self._read(match)

    def _wait_for_page(self, window: Window) -> None:
        """Until the page stops growing, so the model doesn't read half of it."""
        before, deadline = -1, time.monotonic() + SETTLE * 8
        while time.monotonic() < deadline:
            self.guard.stop.check()
            now = len(self.backend.read_window(window, False))
            # Pages with ads or video never stop changing completely.
            if now > PAGE_CONTROLS and now - before <= now // 20:
                return
            before = now
            time.sleep(SETTLE)

    def _read(self, target: Window, search: str = "", menus: bool = False) -> str:
        self.elements = {i: (w, e) for i, (w, e) in self.elements.items()
                         if w.pid != target.pid}
        wanted = search.casefold()
        found = [e for e in self.backend.read_window(target, menus)
                 if wanted in f"{e.name}\n{e.text or ''}".casefold()
                 # Web pages are full of boxes that say nothing.
                 and (e.name.strip() or (e.text or "").strip() or e.editable
                      or e.role not in EMPTY_ROLES)]
        lines = []
        for element in found[:MAX_ELEMENTS]:
            i = f"e{next(self._element_ids)}"
            self.elements[i] = (target, element)
            lines.append(self._line(i, element))
        if len(found) > MAX_ELEMENTS:
            lines.append(f"({len(found) - MAX_ELEMENTS} more not shown; use search)")
        return "\n".join(lines) or "Nothing found."

    def _approve_reading(self, window: Window) -> None:
        browser = is_browser(window.app)
        if window.pid in (self.task_browsers if browser else self.readable_pids):
            return
        pages = ", and any other page it opens during this task," if browser else ""
        self.guard.approve(
            "read", self._scope(window),
            f"Send the contents of {_quote(window.title)} ({window.app}){pages} "
            f"to {self.provider}?")
        (self.task_browsers if browser else self.readable_pids).add(window.pid)

    def click(self, element: str) -> str:
        done, window = 0, None
        for i in element.replace(",", " ").split():
            try:
                window = self._click_one(i)
            except (DesktopError, Declined) as e:
                if not done:
                    raise
                why = "the user declined the next" if isinstance(e, Declined) else e
                return f"Clicked only the first {done}, then: {why}\n" \
                    + self.list_windows() + self._contents(window)
            done += 1
            time.sleep(SETTLE / 4)
        if window is None:
            raise DesktopError("Give a control ID.")
        time.sleep(SETTLE * 3 / 4)
        return "Clicked.\n" + self.list_windows() + self._contents(window)

    def _click_one(self, i: str) -> Window:
        window, target = self._element(i)
        if not target.action:
            raise DesktopError("That control can't be clicked. It may be disabled.")
        self.guard.approve(
            "click", self._scope(window),
            f"Click {target.role} {_quote(target.name)} in {_quote(window.title)} "
            f"({window.app})?",
            every_time=is_risky(target.name))
        self._still_same(target)
        self.backend.click(target)
        self.guard.log("click", f"{window.app}: {target.role} {target.name}", "ok")
        return window

    def type_text(self, element: str, text: str, mode: str) -> str:
        window, target = self._element(element)
        if target.secret:
            raise DesktopError("That's a password field. Ask the user to fill it in.")
        if not target.editable:
            raise DesktopError("That control isn't editable.")
        existing = target.text or ""
        replaces = mode == "replace" and bool(existing)
        verb = f"Replace {len(existing)} characters with" if replaces else "Type"
        self.guard.approve(
            "type", self._scope(window),
            f"{verb} {_quote(text)} in {_quote(target.name or target.role)}, "
            f"{_quote(window.title)} ({window.app})?",
            every_time=replaces)
        self._still_same(target)
        after = self.backend.type_text(target, text, mode == "replace")
        # The text itself may be private, so only its length is logged.
        self.guard.log("type_text", f"{window.app}: {target.name}",
                       f"{mode}, {len(text)} characters")
        if text not in after:
            return f"The control now contains something else: {_quote(after, 500)}"
        return "Typed, and checked that the text is there."

    def wait(self, seconds: float) -> str:
        end = time.monotonic() + min(max(seconds, 0), 10)
        while (left := end - time.monotonic()) > 0:
            self.guard.stop.check()
            time.sleep(min(left, 0.3))
        return "Done waiting."

    # Screen control: pictures, mouse and keyboard

    def look(self, window: str) -> Picture:
        window = self._find(window)
        target = self._front(window)
        self.guard.approve(
            "look", self._scope(target),
            f"Send a picture of {_quote(target.title)} ({target.app}) to "
            f"{self.provider}?")
        target = self._front(window)
        # Anything on top would be in the picture too.
        for other in self._above(target):
            if self._overlaps(other, target):
                raise DesktopError(f"{_quote(other.title)} is covering that window. Ask "
                                   "the user to move it.")
        png, scale = self.screen.picture(target, MAX_PICTURE)
        self.looked = {window: (target, scale)}
        self.guard.log("look", target.app, "ok")
        return Picture(f"Picture of {window} follows, "
                       f"{round(target.width * scale)} by {round(target.height * scale)} "
                       "pixels.", [_png(png)])

    def click_at(self, window: str, x: float, y: float, what: str,
                 kind: str = "left") -> str:
        self._point(window, x, y)
        target = self._front(window)
        self.guard.approve(
            "click_at", self._scope(target),
            f"{'Click' if kind == 'left' else kind.capitalize() + '-click'} what the AI "
            f"says is {_quote(what)} in {_quote(target.title)} ({target.app})?",
            every_time=is_risky(what))
        place = self._point(window, x, y)
        self.screen.click(*place, "right" if kind == "right" else "left",
                          kind == "double")
        self.guard.log("click_at", f"{target.app}: {what}", "ok")
        time.sleep(SETTLE)
        return "Clicked. Look again to see the result."

    def scroll_at(self, window: str, x: float, y: float, steps: float) -> str:
        self.screen.scroll(*self._point(window, x, y),
                           round(min(max(steps, -20), 20)))
        time.sleep(SETTLE)
        return "Scrolled. Look again to see the result."

    def type_keys(self, window: str, text: str) -> str:
        if len(text) > MAX_TEXT:
            raise DesktopError("That's too much text for one go.")
        window = self._find(window)
        target = self._front(window)
        self.guard.approve(
            "type_keys", self._scope(target),
            f"Type {_quote(text)} in {_quote(target.title)} ({target.app})?",
            # Enter can send a message or run something.
            every_time="\n" in text)
        # A few characters at a time, so a window that pops up doesn't get the rest.
        for part in re.findall(r"(?s).{1,20}", text):
            self._front(window)
            self.screen.write(part)
        self.guard.log("type_keys", target.app, f"{len(text)} characters")
        time.sleep(SETTLE)
        return "Typed. Look again to check it."

    def press_keys(self, window: str, keys: str) -> str:
        wanted = [k.strip() for k in keys.casefold().split("+")]
        if not all(len(k) == 1 or k in KEYS for k in wanted):
            raise DesktopError(f"Use single characters or: {', '.join(sorted(KEYS))}.")
        window = self._find(window)
        target = self._front(window)
        self.guard.approve(
            "press_keys", self._scope(target),
            f"Press {_quote('+'.join(wanted))} in {_quote(target.title)} ({target.app})?",
            every_time=risky_keys(wanted))
        self._front(window)
        self.screen.press(wanted)
        self.guard.log("press_keys", target.app, "+".join(wanted) if len(wanted) > 1
                       or wanted[0] in KEYS else "1 character")
        time.sleep(SETTLE)
        return "Pressed. Look again to see the result."

    @property
    def screen(self) -> Screen:
        if self._screen is None:
            self._screen = self.backend.screen()
        return self._screen

    def _front(self, window: str) -> ScreenWindow:
        """The window as it is now, active and in front. Approving something puts
        the approval window in front, so this runs again just before acting."""
        known = self.shown.get(window)
        if known is None:
            raise DesktopError("Unknown window ID. Use list_windows.")
        for attempt in range(2):
            now = next((w for w in self.screen.windows() if w.id == known.id), None)
            if now is None:
                raise DesktopError("That window has gone. Use list_windows.")
            if self._screen_blocked(now):
                raise DesktopError("That window is off limits.")
            if now.active:
                return now
            if attempt == 0:
                self.screen.focus(now)
        raise DesktopError("That window wouldn't come to the front.")

    def _above(self, target: ScreenWindow) -> list[ScreenWindow]:
        windows = self.screen.windows()
        index = next((i for i, w in enumerate(windows) if w.id == target.id), None)
        if index is None:
            raise DesktopError("That window has gone. Use list_windows.")
        return [w for w in windows[index + 1:]
                if w.pid != target.pid and not w.minimized]

    @staticmethod
    def _overlaps(a: ScreenWindow, b: ScreenWindow) -> bool:
        return (a.x < b.x + b.width and b.x < a.x + a.width
                and a.y < b.y + b.height and b.y < a.y + a.height)

    def _point(self, window: str, x: float, y: float) -> tuple[int, int]:
        """Where a point in the latest picture is on the desktop."""
        if window not in self.looked:
            raise DesktopError("Look at the window first.")
        pictured, scale = self.looked[window]
        now = self._front(window)
        if (now.x, now.y, now.width, now.height) != (
                pictured.x, pictured.y, pictured.width, pictured.height):
            raise DesktopError("The window has moved. Look at it again.")
        place = round(now.x + x / scale), round(now.y + y / scale)
        spot = ScreenWindow("", "", "", 0, *place, 1, 1)
        if not self._overlaps(spot, now):
            raise DesktopError("That point is outside the window.")
        if any(self._overlaps(spot, w) for w in self._above(now)):
            raise DesktopError("Another window is covering that point.")
        return place

    def _screen_blocked(self, window: ScreenWindow) -> bool:
        return is_blocked(window.app, window.pid, self.backend.own_pids())

    def _apps(self) -> list[App]:
        return [a for a in self.backend.list_apps()
                if not is_blocked(f"{a.name} {a.id}", -1, set())]

    def _blocked(self, window: Window) -> bool:
        return is_blocked(window.app, window.pid, self.backend.own_pids())

    def _scope(self, window: Window | ScreenWindow) -> str:
        return f"{window.app}:{window.pid}"

    def _element(self, element_id: str) -> tuple[Window, Element]:
        if element_id not in self.elements:
            raise DesktopError("Unknown or old control ID. Read the window again.")
        window, element = self.elements[element_id]
        return window, self._still_same(element)

    def _still_same(self, element: Element) -> Element:
        """The screen can change after a read, or while an approval waits."""
        now = self.backend.refresh(element)
        if now is None or (now.role, now.name, now.action, now.editable) != (
            element.role, element.name, element.action, element.editable
        ):
            raise DesktopError("That control has changed or gone. Read the window again.")
        return now

    def _line(self, element_id: str, e: Element) -> str:
        parts = [element_id, e.role, _quote(e.name)]
        if e.action:
            parts.append("[selectable]" if e.action == "select" else "[clickable]")
        if e.secret:
            parts.append("[password, off limits]")
        elif e.editable:
            parts.append("[editable]")
        parts += [f"[{s}]" for s in e.states]
        if e.text:
            text = e.text if len(e.text) <= MAX_TEXT else e.text[:MAX_TEXT] + "…"
            parts.append("text=" + json.dumps(text, ensure_ascii=False))
        return " ".join(parts)
