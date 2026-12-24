"""Pictures, mouse and keyboard on KDE Plasma, for apps that hide their controls.

The desktop portal provides the picture and the input, and asks the user first.
KWin says which window is where, so nothing goes to a window by mistake."""

import json
import os
import secrets
import tempfile
import time

import gi

gi.require_version("Gst", "1.0")
gi.require_version("GstApp", "1.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib, Gst, GstApp  # noqa: E402, F401

from ..safety import state_dir  # noqa: E402
from .base import DesktopError, Screen, ScreenWindow  # noqa: E402

PORTAL = "org.freedesktop.portal.Desktop"
PORTAL_PATH = "/org/freedesktop/portal/desktop"
REMOTE = "org.freedesktop.portal.RemoteDesktop"
CAST = "org.freedesktop.portal.ScreenCast"
BUTTONS = {"left": 0x110, "right": 0x111}
KEYSYMS = {
    "enter": 0xFF0D, "tab": 0xFF09, "escape": 0xFF1B, "backspace": 0xFF08,
    "delete": 0xFFFF, "space": 0x20, "home": 0xFF50, "end": 0xFF57,
    "left": 0xFF51, "up": 0xFF52, "right": 0xFF53, "down": 0xFF54,
    "pageup": 0xFF55, "pagedown": 0xFF56,
    "ctrl": 0xFFE3, "shift": 0xFFE1, "alt": 0xFFE9,
} | {f"f{n}": 0xFFBD + n for n in range(1, 13)}

KWIN_LIST = """
const shown = workspace.stackingOrder.filter(w => !w.deleted
    && !w.desktopWindow && !w.dock && w.managed);
callDBus("%s", "/kwin", "local.DesktopAgent", "Reply", JSON.stringify(shown.map(w => ({
    id: String(w.internalId), title: w.caption, app: String(w.resourceClass),
    pid: w.pid, active: w === workspace.activeWindow,
    minimized: w.minimized, x: w.frameGeometry.x, y: w.frameGeometry.y, width: w.frameGeometry.width,
    height: w.frameGeometry.height}))));
"""
KWIN_FOCUS = """
const found = workspace.stackingOrder.find(w => String(w.internalId) === %s);
if (found) { found.minimized = false; workspace.activeWindow = found; }
callDBus("%s", "/kwin", "local.DesktopAgent", "Reply", "{}");
"""
KWIN_ARRANGE = """
const found = workspace.stackingOrder.find(w => String(w.internalId) === %s);
const half = side => {
    const area = workspace.clientArea(KWin.MaximizeArea, found);
    found.minimized = false;
    found.setMaximize(false, false);
    found.frameGeometry = {x: area.x + side * Math.floor(area.width / 2), y: area.y,
        width: Math.floor(area.width / 2), height: area.height};
};
const actions = {
    minimise: () => { found.minimized = true; },
    maximise: () => { found.minimized = false; found.setMaximize(true, true); },
    restore: () => { found.minimized = false; found.setMaximize(false, false); },
    close: () => found.closeWindow(),
    left_half: () => half(0),
    right_half: () => half(1),
};
if (found) actions[%s]();
callDBus("%s", "/kwin", "local.DesktopAgent", "Reply", "{}");
"""
REPLY_XML = """<node><interface name="local.DesktopAgent"><method name="Reply">
<arg type="s" direction="in"/></method></interface></node>"""


class LinuxScreen(Screen):
    """Use from one thread only. The desktop asks the user for permission on first
    use, and remembers it if they choose that."""

    def __init__(self) -> None:
        self.context = GLib.MainContext.new()
        self.session = None
        self.streams: list[tuple[int, dict, object]] = []
        self.reply: str | None = None
        self.context.push_thread_default()
        try:
            address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION)
            # A connection of our own, so replies arrive on this thread.
            self.bus = Gio.DBusConnection.new_for_address_sync(
                address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
                | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION)
            interface = Gio.DBusNodeInfo.new_for_xml(REPLY_XML).interfaces[0]
            self.bus.register_object("/kwin", interface, self._on_reply, None, None)
        except GLib.Error as e:
            raise DesktopError(f"Screen control isn't available: {e.message}") from e
        finally:
            self.context.pop_thread_default()

    # Windows, from KWin

    def windows(self) -> list[ScreenWindow]:
        found = json.loads(self._kwin(KWIN_LIST % self.bus.get_unique_name()))
        return [ScreenWindow(**{**w, **{k: round(w[k]) for k in
                                        ("x", "y", "width", "height")}}) for w in found]

    def focus(self, window: ScreenWindow) -> None:
        self._kwin(KWIN_FOCUS % (json.dumps(window.id), self.bus.get_unique_name()))
        time.sleep(0.3)

    def arrange(self, window: ScreenWindow, action: str) -> None:
        self._kwin(KWIN_ARRANGE % (json.dumps(window.id), json.dumps(action),
                                   self.bus.get_unique_name()))

    def _on_reply(self, bus, sender, path, interface, method, args, invocation) -> None:
        self.reply = args.unpack()[0]
        invocation.return_value(None)

    def _kwin(self, script: str) -> str:
        name = "desktop-agent-" + secrets.token_hex(8)
        fd, path = tempfile.mkstemp(suffix=".js")
        with os.fdopen(fd, "w") as f:
            f.write(script)
        self.reply = None
        try:
            number = self._call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                                "loadScript", "(ss)", path, name)[0]
            self._call("org.kde.KWin", f"/Scripting/Script{number}",
                       "org.kde.kwin.Script", "run")
            self._wait(lambda: self.reply is not None, 3)
        except GLib.Error as e:
            raise DesktopError("Screen control needs KDE Plasma 6, and couldn't reach "
                               f"it: {e.message}") from e
        finally:
            os.unlink(path)
            try:
                self._call("org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting",
                           "unloadScript", "(s)", name)
            except GLib.Error:
                pass
        if self.reply is None:
            raise DesktopError("KDE didn't say which windows are open.")
        return self.reply

    # Pictures and input, from the portal

    def picture(self, window: ScreenWindow, limit: int) -> tuple[bytes, float]:
        self._start()
        for _, info, sink in self.streams:
            left, top = info.get("position", (0, 0))
            width, height = info["size"]
            if left <= window.x + window.width / 2 < left + width \
                    and top <= window.y + window.height / 2 < top + height:
                break
        else:
            raise DesktopError("That window is on a screen that wasn't shared.")
        time.sleep(0.3)
        sample = None
        while (newer := sink.try_pull_sample(0 if sample else 3 * Gst.SECOND)):
            sample = newer
        sample = sample or sink.get_property("last-sample")
        if sample is None:
            raise DesktopError("No picture of the screen arrived.")
        shape = sample.get_caps().get_structure(0)
        full_width, full_height = (shape.get_int(k)[1] for k in ("width", "height"))
        ok, data = sample.get_buffer().map(Gst.MapFlags.READ)
        if not ok:
            raise DesktopError("The picture of the screen couldn't be read.")
        try:
            pixels = GLib.Bytes.new(data.data)
        finally:
            sample.get_buffer().unmap(data)
        image = GdkPixbuf.Pixbuf.new_from_bytes(
            pixels, GdkPixbuf.Colorspace.RGB, False, 8, full_width, full_height,
            (full_width * 3 + 3) & ~3)
        # The picture has physical pixels; window positions are in logical ones.
        density = full_width / width
        x0, y0 = max(window.x - left, 0), max(window.y - top, 0)
        x1 = min(window.x - left + window.width, width)
        y1 = min(window.y - top + window.height, height)
        # A window partly off the screen would shift the coordinates.
        if (x0, y0) != (window.x - left, window.y - top):
            raise DesktopError("That window is partly off the screen. Ask the user to "
                               "move it.")
        image = image.new_subpixbuf(round(x0 * density), round(y0 * density),
                                    round((x1 - x0) * density), round((y1 - y0) * density))
        shrink = min(1.0, limit / max(image.get_width(), image.get_height()))
        if shrink < 1:
            image = image.scale_simple(round(image.get_width() * shrink),
                                       round(image.get_height() * shrink),
                                       GdkPixbuf.InterpType.BILINEAR)
        ok, png = image.save_to_bufferv("png", [], [])
        return bytes(png), density * shrink

    def click(self, x: int, y: int, button: str, double: bool) -> None:
        self._move(x, y)
        for _ in range(2 if double else 1):
            for state in (1, 0):
                self._notify("NotifyPointerButton", "(oa{sv}iu)", BUTTONS[button], state)
            time.sleep(0.05)

    def scroll(self, x: int, y: int, steps: int) -> None:
        self._move(x, y)
        self._notify("NotifyPointerAxisDiscrete", "(oa{sv}ui)", 0, steps)

    def press(self, keys: list[str]) -> None:
        codes = [KEYSYMS.get(k) or _keysym(k) for k in keys]
        for code in codes:
            self._notify("NotifyKeyboardKeysym", "(oa{sv}iu)", code, 1)
        for code in reversed(codes):
            self._notify("NotifyKeyboardKeysym", "(oa{sv}iu)", code, 0)

    def write(self, text: str) -> None:
        for character in text:
            self.press(["enter" if character == "\n" else
                        "tab" if character == "\t" else character])
            time.sleep(0.01)

    def _move(self, x: int, y: int) -> None:
        self._start()
        for node, info, _ in self.streams:
            left, top = info.get("position", (0, 0))
            width, height = info["size"]
            if left <= x < left + width and top <= y < top + height:
                self._notify("NotifyPointerMotionAbsolute", "(oa{sv}udd)", node,
                             float(x - left), float(y - top))
                time.sleep(0.05)
                return
        raise DesktopError("That point isn't on a shared screen.")

    def _start(self) -> None:
        if self.session:
            return
        try:
            session = self._request(REMOTE, "CreateSession", "(a{sv})", (), {
                "session_handle_token": GLib.Variant("s", secrets.token_hex(8))},
                20)["session_handle"]
            saved = state_dir() / "screen-permission"
            options = {"types": GLib.Variant("u", 1 | 2),
                       "persist_mode": GLib.Variant("u", 2)}  # until it's taken back
            if saved.exists():
                options["restore_token"] = GLib.Variant("s", saved.read_text())
            self._request(REMOTE, "SelectDevices", "(oa{sv})", (session,), options, 20)
            self._request(CAST, "SelectSources", "(oa{sv})", (session,), {
                "types": GLib.Variant("u", 1), "multiple": GLib.Variant("b", True)}, 20)
            started = self._request(REMOTE, "Start", "(osa{sv})", (session, ""), {}, 120)
            if started.get("devices", 0) & 3 != 3 or not started.get("streams"):
                raise DesktopError("The user didn't allow screen, mouse and keyboard.")
            # Only there if the user agreed to it being remembered. Works once.
            saved.unlink(missing_ok=True)
            if token := started.get("restore_token"):
                with os.fdopen(os.open(saved, os.O_WRONLY | os.O_CREAT, 0o600),
                               "w") as f:
                    f.write(token)
            reply, fds = self.bus.call_with_unix_fd_list_sync(
                PORTAL, PORTAL_PATH, CAST, "OpenPipeWireRemote",
                GLib.Variant("(oa{sv})", (session, {})), None,
                Gio.DBusCallFlags.NONE, 5000, None, None)
            remote = fds.get(reply.unpack()[0])
        except GLib.Error as e:
            raise DesktopError(f"Screen control isn't available: {e.message}") from e
        Gst.init(None)
        for node, info in started["streams"]:
            pipeline = Gst.parse_launch(
                f"pipewiresrc fd={os.dup(remote)} path={node} ! videoconvert ! "
                "video/x-raw,format=RGB ! appsink name=sink max-buffers=1 drop=true "
                "sync=false")
            pipeline.set_state(Gst.State.PLAYING)
            sink = pipeline.get_by_name("sink")
            sink.pipeline = pipeline  # keeps it alive
            self.streams.append((node, info, sink))
        self.session = session

    def _notify(self, method: str, signature: str, *args) -> None:
        self._start()
        try:
            self._call(PORTAL, PORTAL_PATH, REMOTE, method, signature,
                       self.session, {}, *args)
        except GLib.Error as e:
            self.session, self.streams = None, []
            raise DesktopError("The desktop ended the permission to control the "
                               "screen.") from e

    def _request(self, interface: str, method: str, signature: str, args: tuple,
                 options: dict, seconds: float) -> dict:
        """A portal call whose answer arrives later, as a signal."""
        token = secrets.token_hex(8)
        sender = self.bus.get_unique_name()[1:].replace(".", "_")
        answers = []
        self.context.push_thread_default()
        try:
            watch = self.bus.signal_subscribe(
                PORTAL, "org.freedesktop.portal.Request", "Response",
                f"{PORTAL_PATH}/request/{sender}/{token}", None,
                Gio.DBusSignalFlags.NONE,
                lambda *signal: answers.append(signal[5].unpack()))
        finally:
            self.context.pop_thread_default()
        try:
            self._call(PORTAL, PORTAL_PATH, interface, method, signature, *args,
                       options | {"handle_token": GLib.Variant("s", token)})
            self._wait(lambda: answers, seconds)
        finally:
            self.bus.signal_unsubscribe(watch)
        if not answers:
            raise DesktopError("Nobody answered the desktop's permission question.")
        if answers[0][0] != 0:
            raise DesktopError("The user didn't allow screen control.")
        return answers[0][1]

    def _call(self, name: str, path: str, interface: str, method: str,
              signature: str | None = None, *args) -> tuple:
        body = GLib.Variant(signature, args) if signature else None
        return self.bus.call_sync(name, path, interface, method, body, None,
                                  Gio.DBusCallFlags.NONE, 5000, None).unpack()

    def _wait(self, done, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while not done() and time.monotonic() < deadline:
            if not self.context.iteration(False):
                time.sleep(0.02)


def _keysym(character: str) -> int:
    code = ord(character)
    return code if 0x20 <= code <= 0xFF else 0x01000000 + code
