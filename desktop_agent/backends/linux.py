"""Linux: AT-SPI accessibility for controls, desktop files for apps."""

import os
import time
from pathlib import Path

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib  # noqa: E402

from .base import App, Backend, DesktopError, Element, Screen, Window  # noqa: E402

WINDOW_ROLES = {"frame", "window", "dialog", "alert", "file chooser"}
MENU_ROLES = {"menu bar", "menu", "popup menu", "menu item", "check menu item",
              "radio menu item", "tearoff menu item"}
# Preferred first. Names come from the toolkits: Qt, then GTK and browsers.
CLICK_ACTIONS = ("press", "click", "activate", "toggle", "jump", "open",
                 "show menu", "showmenu", "expand or contract")
STATES = {
    Atspi.StateType.CHECKED: "checked",
    Atspi.StateType.SELECTED: "selected",
    Atspi.StateType.EXPANDED: "expanded",
    Atspi.StateType.FOCUSED: "focused",
}
MAX_NODES = 5000
MAX_TEXT = 20000

ENABLE_COMMAND = (
    "busctl --user set-property org.a11y.Bus /org/a11y/bus "
    "org.a11y.Status IsEnabled b true"
)
# Files in a folder view, for example, can be selected but have no action.
SELECT_ROLES = {"list item", "table cell", "tree item", "icon"}
RESTART_COMMAND = "systemctl --user restart at-spi-dbus-bus.service"


def show_open_apps(on: bool) -> None:
    try:
        Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties", "Set",
            GLib.Variant("(ssv)", ("org.a11y.Status", "IsEnabled",
                                   GLib.Variant("b", on))),
            None, Gio.DBusCallFlags.NONE, 3000, None)
    except GLib.Error as e:
        raise DesktopError(f"Couldn't change that setting: {e.message}") from e


class LinuxBackend(Backend):
    def __init__(self) -> None:
        # Atspi aborts the whole process if it can't connect, so try first.
        try:
            _connect_to_accessibility_bus()
        except GLib.Error as e:
            raise DesktopError(
                "Can't reach the desktop's accessibility service. Log out and in "
                f"again, or run:\n  {RESTART_COMMAND}\n({e.message})") from e
        # Direct connections to apps hang forever, ignoring the timeout below, when
        # caching is off (seen with at-spi2-core 2.62.2 and a GTK app).
        os.environ["ATSPI_DISABLE_P2P"] = "1"
        Atspi.init()
        # A hung app must not hang the agent for the default 15+ seconds.
        Atspi.set_timeout(3000, 10000)
        self.desktop = Atspi.get_desktop(0)
        # We don't run an event loop, so cached values would go stale.
        self.desktop.set_cache_mask(Atspi.Cache.NONE)

    def accessibility_enabled(self) -> bool:
        try:
            bus = Gio.bus_get_sync(Gio.BusType.SESSION)
            reply = bus.call_sync(
                "org.a11y.Bus", "/org/a11y/bus", "org.freedesktop.DBus.Properties",
                "Get", GLib.Variant("(ss)", ("org.a11y.Status", "IsEnabled")),
                None, Gio.DBusCallFlags.NONE, 3000, None)
            return reply.unpack()[0]
        except GLib.Error:
            return False

    def list_apps(self) -> list[App]:
        apps = [
            App(info.get_display_name(), info.get_id() or "", info)
            for info in Gio.AppInfo.get_all()
            if info.should_show()
        ]
        return sorted(apps, key=lambda a: a.name.casefold())

    def open_app(self, app: App) -> None:
        self._launch(app, [])

    def open_website(self, address: str, app: App | None) -> None:
        if app:
            self._launch(app, [address])
            return
        try:
            Gio.AppInfo.launch_default_for_uri(address, None)
        except GLib.Error as e:
            raise DesktopError(f"Couldn't open the website: {e.message}") from e

    def _launch(self, app: App, addresses: list[str]) -> None:
        context = Gio.AppLaunchContext()
        # Makes a Qt app expose its controls even when the desktop-wide
        # accessibility setting is off.
        context.setenv("QT_LINUX_ACCESSIBILITY_ALWAYS_ON", "1")
        context.setenv("GNOME_ACCESSIBILITY", "1")  # the same for Firefox
        try:
            app.handle.launch_uris(addresses, context)
        except GLib.Error as e:
            raise DesktopError(f"Couldn't open {app.name}: {e.message}") from e

    def list_windows(self) -> list[Window]:
        windows = []
        for application in _children(self.desktop):
            for node in _children(application):
                try:
                    if node.get_role_name() not in WINDOW_ROLES:
                        continue
                    # KDE file dialogs come with an empty helper window.
                    if (not _has(node, Atspi.StateType.SHOWING)
                            or node.get_child_count() == 0):
                        continue
                    windows.append(Window(application.get_name() or "unknown",
                                          node.get_name() or "",
                                          node.get_process_id(), node))
                except GLib.Error:
                    continue  # closed while we were looking
        return windows

    def read_window(self, window: Window, include_menus: bool) -> list[Element]:
        found: list[Element] = []
        visited = 0
        stack = [(node, "", False) for node in reversed(_children(window.handle))]
        while stack and visited < MAX_NODES:
            node, menu_path, in_page = stack.pop()
            visited += 1
            try:
                role = node.get_role_name()
                in_menu = role in MENU_ROLES
                states = node.get_state_set()  # one call to the app, not one per state
                if not states.contains(Atspi.StateType.SHOWING) and not (
                    in_menu and include_menus
                ):
                    # Websites such as YouTube put visible content inside boxes
                    # with no size, which count as not showing.
                    if in_page and states.contains(Atspi.StateType.VISIBLE):
                        stack += [(child, menu_path, True)
                                  for child in reversed(_children(node))]
                    continue
                in_page = in_page or role == "document web"
                element = _describe(node, role, states)
                if in_menu and element.name and menu_path:
                    element.name = f"{menu_path} > {element.name}"
                if element.action or element.editable or element.name or element.text:
                    found.append(element)
                path = element.name if in_menu and element.name else menu_path
                stack += [(child, path, in_page) for child in reversed(_children(node))]
            except GLib.Error:
                continue
        return found

    def refresh(self, element: Element) -> Element | None:
        try:
            if _has(element.handle, Atspi.StateType.DEFUNCT):
                return None
            now = _describe(element.handle, element.handle.get_role_name(),
                            element.handle.get_state_set())
        except GLib.Error:
            return None
        # read_window adds the menu path; compare on the control's own name.
        if element.name.endswith(f" > {now.name}"):
            now.name = element.name
        return now

    def click(self, element: Element) -> None:
        found = _click_action(element.handle, element.handle.get_interfaces())
        if found is None and element.action != "select":
            raise DesktopError("That control can't be clicked.")
        try:
            if found is None:
                ok = Atspi.Selection.select_child(
                    element.handle.get_parent(), element.handle.get_index_in_parent())
            else:
                ok = Atspi.Action.do_action(element.handle, found[0])
        except GLib.Error as e:
            # An app that opens a dialog may not answer until it closes, so no
            # reply doesn't mean the click failed. Repeating it could do it twice.
            raise DesktopError(
                "The app didn't confirm the click. It may have worked. List and "
                "read the windows again before deciding what to do; don't just "
                "repeat the click."
            ) from e
        if not ok:
            raise DesktopError("The app refused the click.")

    def type_text(self, element: Element, text: str, replace: bool) -> str:
        node = element.handle
        try:
            if replace:
                ok = Atspi.EditableText.set_text_contents(node, text)
            else:
                end = Atspi.Text.get_character_count(node)
                ok = Atspi.EditableText.insert_text(node, end, text, len(text))
            if not ok:
                raise DesktopError("The app refused the text.")
            # Firefox shows the new text a moment later.
            for _ in range(10):
                if text in (after := _text(node)):
                    break
                time.sleep(0.1)
            return after
        except GLib.Error as e:
            raise DesktopError(f"Typing failed: {e.message}") from e

    def screen(self) -> Screen:
        try:
            from .linux_screen import LinuxScreen
        except (ImportError, ValueError) as e:
            raise DesktopError("Screen control needs GStreamer's PipeWire plugin "
                               f"and GdkPixbuf: {e}") from e
        return LinuxScreen()

    def own_pids(self) -> set[int]:
        pids, pid = set(), os.getpid()
        while pid > 1:
            pids.add(pid)
            try:
                stat = Path(f"/proc/{pid}/stat").read_text()
            except OSError:
                break
            pid = int(stat.rpartition(")")[2].split()[1])
        return pids


def _connect_to_accessibility_bus() -> None:
    address = os.environ.get("AT_SPI_BUS_ADDRESS")
    if not address:
        address = Gio.bus_get_sync(Gio.BusType.SESSION).call_sync(
            "org.a11y.Bus", "/org/a11y/bus", "org.a11y.Bus", "GetAddress",
            None, None, Gio.DBusCallFlags.NONE, 3000, None).unpack()[0]
    flags = (Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
             | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION)
    Gio.DBusConnection.new_for_address_sync(address, flags).close_sync()


def _children(node) -> list:
    try:
        children = [node.get_child_at_index(i) for i in range(node.get_child_count())]
    except GLib.Error:
        return []
    return [c for c in children if c is not None]


def _has(node, state) -> bool:
    return node.get_state_set().contains(state)


def _text(node) -> str:
    count = min(Atspi.Text.get_character_count(node), MAX_TEXT)
    # Browsers put this character wherever another control sits inside the text.
    return (Atspi.Text.get_text(node, 0, count) or "").replace("\ufffc", "")


def _click_action(node, interfaces) -> tuple[int, str] | None:
    """The number and name of the action that clicks this control."""
    if "Action" not in interfaces:
        return None
    names = []
    for i in range(Atspi.Action.get_n_actions(node)):
        names.append(Atspi.Action.get_action_name(node, i) or "")
        if names[-1].casefold() == CLICK_ACTIONS[0]:
            break  # nothing is preferred to it, so don't ask about the rest
    plain = [name.casefold() for name in names]
    for wanted in CLICK_ACTIONS:
        if wanted in plain:
            return plain.index(wanted), names[plain.index(wanted)]
    return None


def _label(node) -> str:
    """The text of the label beside a control, for fields without a name."""
    for relation in node.get_relation_set() or []:
        if relation.get_relation_type() == Atspi.RelationType.LABELLED_BY:
            for i in range(relation.get_n_targets()):
                if name := relation.get_target(i).get_name():
                    return name
    return ""


def _selectable(node, role: str) -> bool:
    if role not in SELECT_ROLES:
        return False
    parent = node.get_parent()
    return parent is not None and "Selection" in parent.get_interfaces()


def _describe(node, role: str, now) -> Element:
    interfaces = node.get_interfaces()
    name = node.get_name() or node.get_description() or _label(node)
    secret = role == "password text"
    text = None
    if "Text" in interfaces and not secret:
        text = _text(node)
        if text == name or not text:
            text = None
    if found := _click_action(node, interfaces):
        action = found[1]
    else:
        action = "select" if _selectable(node, role) else None
    return Element(
        role=role,
        name=name,
        action=action,
        editable="EditableText" in interfaces and now.contains(Atspi.StateType.EDITABLE),
        secret=secret,
        text=text,
        states=tuple(label for state, label in STATES.items() if now.contains(state)),
        handle=node,
    )
