"""The interface each operating system implements. Everything else is shared."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


class DesktopError(Exception):
    """A problem worth telling the model about, in plain words."""


@dataclass
class App:
    name: str
    id: str
    handle: Any = field(repr=False, default=None)


@dataclass
class Window:
    app: str
    title: str
    pid: int
    handle: Any = field(repr=False, default=None)
    readable: bool = True  # False if only the desktop knows about it


@dataclass
class Element:
    role: str
    name: str
    action: str | None = None  # what click() will do, e.g. "Press"
    editable: bool = False
    secret: bool = False  # password field: never read or typed into
    text: str | None = None
    states: tuple[str, ...] = ()
    handle: Any = field(repr=False, default=None)


class Backend(ABC):
    chooses_browser = True  # whether open_website can use a browser other than the default

    @abstractmethod
    def list_apps(self) -> list[App]:
        """Installed apps the user could start from their menu."""

    @abstractmethod
    def open_app(self, app: App) -> None:
        """Start an installed app. Must not accept a free-form command."""

    @abstractmethod
    def open_website(self, address: str, app: App | None) -> None:
        """Open an http(s) address in this browser, or in the default one."""

    @abstractmethod
    def list_windows(self) -> list[Window]:
        """Open windows that expose their controls."""

    @abstractmethod
    def read_window(self, window: Window, include_menus: bool) -> list[Element]:
        """Visible controls, plus closed-menu entries when include_menus is set."""

    @abstractmethod
    def refresh(self, element: Element) -> Element | None:
        """The same control as it is now, or None if it has gone."""

    @abstractmethod
    def click(self, element: Element) -> None: ...

    @abstractmethod
    def type_text(self, element: Element, text: str, replace: bool) -> str:
        """Type and return the control's text afterwards."""

    @abstractmethod
    def own_pids(self) -> set[int]:
        """This process and its ancestors, including the terminal it runs in."""

    def screen(self) -> "Screen":
        raise DesktopError("Screen control isn't available on this system.")


@dataclass
class ScreenWindow:
    """A window as the desktop draws it, in desktop coordinates."""

    id: str
    title: str
    app: str
    pid: int
    x: int
    y: int
    width: int
    height: int
    active: bool = False
    minimized: bool = False


class Screen(ABC):
    """Pictures, mouse and keyboard. Callers check what is at a point, and which
    window is active, before sending anything."""

    @abstractmethod
    def windows(self) -> list[ScreenWindow]:
        """Windows that are showing or minimised, the front one last."""

    @abstractmethod
    def focus(self, window: ScreenWindow) -> None: ...

    @abstractmethod
    def arrange(self, window: ScreenWindow, action: str) -> None:
        """Minimise, maximise, restore, close, left half or right half."""

    @abstractmethod
    def picture(self, window: ScreenWindow, limit: int) -> tuple[bytes, float]:
        """A PNG at most `limit` pixels on its longer side, and how many of its
        pixels make one desktop unit."""

    @abstractmethod
    def click(self, x: int, y: int, button: str, double: bool) -> None: ...

    @abstractmethod
    def scroll(self, x: int, y: int, steps: int) -> None:
        """Positive steps scroll down."""

    @abstractmethod
    def press(self, keys: list[str]) -> None:
        """Keys held together, such as ["ctrl", "s"]."""

    @abstractmethod
    def write(self, text: str) -> None: ...
