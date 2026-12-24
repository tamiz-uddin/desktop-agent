"""The window and tray icon."""

import asyncio
import json
import signal
import sys
import threading
from collections import deque
from pathlib import Path

from PyQt6.QtCore import QObject, QSettings, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QAction, QCloseEvent, QIcon
from PyQt6.QtNetwork import QLocalServer, QLocalSocket
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QMainWindow, QMenu, QPlainTextEdit, QPushButton, QSystemTrayIcon,
    QTabWidget, QVBoxLayout, QWidget)

from .backends import DesktopError
from .config import (
    ConfigError, load_action_model, load_agy, load_approve_all, load_claude, load_key,
    load_open_apps, load_screen_control, load_voice_model, save_agy, save_approve_all,
    save_claude,
    save_key, save_open_apps, save_screen_control)
from .safety import StopSwitch, printable, state_dir
from .session import make_agent, make_worker, thinker
from .worker import Worker

NAME = "Desktop Agent"
ID = "desktop-agent"
ICON = Path(__file__).with_name("icon.svg")
HISTORY = 200
GUARD_TIME = 600  # ms before approval buttons work, so a stray click can't answer
STEPS = {
    "list_apps": "Looking for the app", "open_app": "Opening the app",
    "open_website": "Opening the website",
    "list_windows": "Looking at the open windows", "read_window": "Reading the window",
    "click": "Clicking", "type_text": "Typing", "wait": "Waiting",
    "manage_window": "Arranging windows", "look": "Looking at the window",
    "click_at": "Clicking", "scroll_at": "Scrolling", "type_keys": "Typing",
    "press_keys": "Pressing keys", "mcp": "Used",
}


class Question:
    def __init__(self, text: str):
        self.text = text
        self.answer: str | None = None
        self.answered = threading.Event()

    def reply(self, answer: str) -> None:
        self.answer = answer
        self.answered.set()


class Core(QObject):
    """Runs tasks and the conversation on their own threads. Signals carry
    everything back to the window."""

    said = pyqtSignal(str)
    asked = pyqtSignal(object)
    withdrawn = pyqtSignal()
    task_ended = pyqtSignal()
    voice_ended = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.preparing = threading.Lock()
        self.stop = StopSwitch()
        self.worker: Worker | None = None
        self.agent = None
        self.loop: asyncio.AbstractEventLoop | None = None
        self.talking: asyncio.Task | None = None

    def start_task(self, task: str) -> None:
        self.stop.clear()

        def run() -> None:
            try:
                self._ready_worker()
            except (ConfigError, DesktopError) as e:
                self._finish(f"Error: {e}")
                return
            self.worker.submit(task, self._finish)

        threading.Thread(target=run, daemon=True).start()

    def _finish(self, result: str) -> None:
        self.said.emit(f"Agent: {printable(result)}")
        self.task_ended.emit()

    def prepare(self) -> None:
        """Get ready before the first task. MCP servers can need a while to connect."""
        def run() -> None:
            try:
                self._ready_worker()
            except (ConfigError, DesktopError):
                pass  # shown when a task starts

        threading.Thread(target=run, daemon=True).start()

    def _ready_worker(self) -> None:
        with self.preparing:
            if not self.worker:
                self._make_worker()

    def _make_worker(self) -> None:
        key_name = thinker()[2]
        key = _key(key_name) if key_name else ""

        def make():
            self.agent = make_agent(
                self.stop, key, self._ask,
                lambda name: self.said.emit(f"  {STEPS.get(name, printable(name))}…"))
            return self.agent

        self.worker = make_worker(make)

    def _ask(self, text: str) -> str:
        """Called on the worker's thread. Waits for a button, or for Stop."""
        question = Question(text)
        self.asked.emit(question)
        while not question.answered.wait(0.2):
            if self.stop.path.exists():
                self.withdrawn.emit()
                return "no"
        return question.answer

    def reset(self) -> None:
        """Use new settings from the next task."""
        if self.worker and not self.worker.busy and hasattr(self.agent, "close"):
            self.agent.close()
        self.worker = self.agent = None

    def start_voice(self, headphones: bool) -> None:
        threading.Thread(target=self._voice, args=(headphones,), daemon=True).start()

    def _voice(self, headphones: bool) -> None:
        try:
            from google.genai.errors import APIError
            from websockets.exceptions import ConnectionClosed

            from .audio import AudioError
            from .voice import talk

            config = load_voice_model()
            key = _key(config.key_env)
            self._ready_worker()

            async def run() -> None:
                self.loop = asyncio.get_running_loop()
                self.talking = asyncio.current_task()
                await talk(config, key, self.worker, self.stop, headphones,
                           self.said.emit)

            asyncio.run(run())
        except asyncio.CancelledError:
            pass
        except (ConfigError, DesktopError) as e:
            self.said.emit(f"Error: {e}")
        except (AudioError, APIError, ConnectionClosed, OSError) as e:
            reason = printable(str(e))[:300]
            if "quota" in reason:
                reason = (f"you've reached Google's limit for {config.model}. "
                          "See https://aistudio.google.com/rate-limit")
            self.said.emit(f"Error: the conversation ended: {reason}")
        finally:
            self.talking = None
            self.voice_ended.emit()

    def stop_voice(self) -> None:
        if (talking := self.talking) and self.loop:
            self.loop.call_soon_threadsafe(talking.cancel)


def _key(name: str) -> str:
    if key := load_key(name):
        return key
    raise ConfigError(f"{name} isn't set. Add it under Settings.")


class Window(QMainWindow):
    def __init__(self, core: Core):
        super().__init__()
        self.core = core
        self.question: Question | None = None
        self.working = self.listening = False
        self.setWindowTitle(NAME)
        self.resize(560, 620)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._chat_tab(), "Chat")
        self.tabs.addTab(self._history_tab(), "History")
        self.tabs.addTab(self._settings_tab(), "Settings")
        self.tabs.currentChanged.connect(lambda index: index == 1 and self.load_history())
        self.setCentralWidget(self.tabs)
        self.tray = self._tray()
        core.said.connect(self.show_line)
        core.asked.connect(self.show_question)
        core.withdrawn.connect(self.hide_question)
        core.task_ended.connect(lambda: self.set_state(working=False))
        core.voice_ended.connect(lambda: self.set_state(listening=False))
        self.set_state()
        self.entry.setFocus()

    def _chat_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setAccessibleName("Conversation")
        self.log.setMaximumBlockCount(2000)
        self.log.setPlaceholderText("Type a task below, such as “open KWrite and type a "
                                    "shopping list”, or press Talk.")
        layout.addWidget(self.log, 1)

        self.approval = QFrame(frameShape=QFrame.Shape.StyledPanel)
        box = QVBoxLayout(self.approval)
        self.approval_text = QLabel(wordWrap=True)
        # Plain, so text from an app can't dress itself up as part of this window.
        self.approval_text.setTextFormat(Qt.TextFormat.PlainText)
        font = self.approval_text.font()
        font.setBold(True)
        self.approval_text.setFont(font)
        box.addWidget(self.approval_text)
        row = QHBoxLayout()
        self.answers = []
        for label, answer in (("Yes", "yes"), ("Always for this app", "always"),
                              ("No", "no")):
            button = QPushButton(label)
            button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
            button.clicked.connect(lambda _, a=answer: self.answer(a))
            row.addWidget(button)
            self.answers.append(button)
        row.addStretch()
        box.addLayout(row)
        self.approval.hide()
        layout.addWidget(self.approval)

        row = QHBoxLayout()
        self.entry = QLineEdit(placeholderText="What should I do?")
        self.entry.setAccessibleName("Task")
        self.entry.returnPressed.connect(self.send)
        self.send_button = QPushButton("Do it", clicked=self.send)
        self.talk_button = QPushButton("Talk", clicked=self.toggle_voice)
        self.stop_button = QPushButton("Stop", clicked=self.stop_task)
        for widget in (self.entry, self.send_button, self.talk_button, self.stop_button):
            row.addWidget(widget)
        layout.addLayout(row)
        self.status = QLabel()
        layout.addWidget(self.status)
        return page

    def _history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.addWidget(QLabel("What the agent did on this computer, newest first. "
                                "Typed text isn't kept.", wordWrap=True))
        self.history = QListWidget()
        layout.addWidget(self.history)
        return page

    def _settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.models = QLabel(wordWrap=True)
        layout.addWidget(self.models)
        form = QFormLayout()
        self.key_fields: dict[str, QLineEdit] = {}
        try:
            action, voice = load_action_model(), load_voice_model()
            self.show_models()
            agy = load_agy() is not None
            claude = not agy and load_claude() is not None
            for name in dict.fromkeys((action.key_env, voice.key_env)):
                field = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
                field.setPlaceholderText("Saved. Type a new key to replace it."
                                         if load_key(name) else "Not set")
                form.addRow(name, field)
                self.key_fields[name] = field
            screen, approve_all = load_screen_control(), load_approve_all()
            open_apps = load_open_apps()
        except ConfigError as e:
            self.models.setText(f"Error: {e}")
            screen = approve_all = agy = claude = open_apps = False
        layout.addLayout(form)
        save = QPushButton("Save keys", clicked=self.save_keys)
        layout.addWidget(save, 0, Qt.AlignmentFlag.AlignLeft)
        self.headphones = QCheckBox("I'm wearing headphones (lets me talk over the agent)")
        self.approve_box = QCheckBox("Work without asking permission (approve everything)")
        self.approve_box.setToolTip("Includes deleting, sending and buying, in any app or "
                                    "website it can use.")
        self.approve_box.setChecked(approve_all)
        self.approve_box.toggled.connect(self.change_approve_all)
        self.claude_box = QCheckBox("Think with Claude Code on this computer, not the API")
        self.claude_box.setToolTip("Uses the account Claude Code is signed in to, and "
                                   "counts towards its limits.")
        self.claude_box.setChecked(claude)
        self.claude_box.toggled.connect(lambda on: self.change_engine(self.claude_box, on))
        self.agy_box = QCheckBox("Think with Antigravity CLI (agy) on this computer, not "
                                 "the API")
        self.agy_box.setToolTip("Uses the Google account agy is signed in to, and counts "
                                "towards its limits.")
        self.agy_box.setChecked(agy)
        self.agy_box.toggled.connect(lambda on: self.change_engine(self.agy_box, on))
        self.open_box = QCheckBox("Control apps that are already open")
        self.open_box.setToolTip("Turns on the desktop's accessibility setting, which "
                                 "lets programs read and use each other's windows.")
        self.open_box.setChecked(open_apps)
        self.open_box.toggled.connect(self.change_open_apps)
        self.screen_box = QCheckBox("Let it use pictures of windows, the mouse and the "
                                    "keyboard")
        self.screen_box.setToolTip("For apps that hide their buttons. Pictures go to the "
                                   "action model, which must accept images.")
        self.screen_box.setChecked(screen)
        self.screen_box.toggled.connect(self.change_screen)
        self.login_box = QCheckBox("Start when I log in")
        self.login_box.setChecked(login_enabled())
        self.login_box.setEnabled(launcher() is not None)
        if launcher() is None:
            self.login_box.setToolTip("Install the app first.")
        self.login_box.toggled.connect(self.change_login)
        for box in (self.claude_box, self.agy_box, self.approve_box, self.headphones, self.open_box,
                    self.screen_box, self.login_box):
            layout.addWidget(box)
        self.settings_note = QLabel(wordWrap=True)
        layout.addWidget(self.settings_note)
        layout.addStretch()
        return page

    def _tray(self) -> QSystemTrayIcon | None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(self.windowIcon() or QIcon(str(ICON)), self)
        tray.setIcon(QIcon(str(ICON)))
        tray.setToolTip(NAME)
        menu = QMenu(self)
        self.tray_talk = QAction("Talk", self, triggered=self.toggle_voice)
        for action in (QAction("Open", self, triggered=self.bring_up), self.tray_talk,
                       QAction("Stop the task", self, triggered=self.stop_task),
                       QAction("Quit", self, triggered=self.quit)):
            menu.addAction(action)
        tray.setContextMenu(menu)
        tray.activated.connect(
            lambda why: why == QSystemTrayIcon.ActivationReason.Trigger and self.bring_up())
        tray.messageClicked.connect(self.bring_up)
        tray.show()
        return tray

    # Tasks and voice

    def set_state(self, working: bool | None = None, listening: bool | None = None) -> None:
        self.working = self.working if working is None else working
        self.listening = self.listening if listening is None else listening
        self.send_button.setEnabled(not self.working and not self.listening)
        self.entry.setEnabled(not self.working and not self.listening)
        self.talk_button.setEnabled(self.listening or not self.working)
        self.talk_button.setText("Stop talking" if self.listening else "Talk")
        self.stop_button.setEnabled(self.working or self.listening)
        self.status.setText(
            "Listening. The microphone is on and goes to Google." if self.listening
            else "Working…" if self.working else "Ready")
        if self.tray:
            self.tray_talk.setText(self.talk_button.text())
            self.tray_talk.setEnabled(self.talk_button.isEnabled())

    def send(self) -> None:
        task = self.entry.text().strip()
        if not task or self.working or self.listening:
            return
        self.entry.clear()
        self.show_line(f"You: {task}")
        self.set_state(working=True)
        self.core.start_task(task)

    def toggle_voice(self) -> None:
        if self.listening:
            self.core.stop_voice()
        elif not self.working:
            self.set_state(listening=True)
            self.core.start_voice(self.headphones.isChecked())

    def stop_task(self) -> None:
        self.core.stop.press()
        self.show_line("Stopping before the next step.")

    def show_line(self, line: str) -> None:
        self.log.appendPlainText(line)

    # Approvals

    def show_question(self, question: Question) -> None:
        self.question = question
        self.approval_text.setText(question.text)
        for button in self.answers:
            button.setEnabled(False)
        QTimer.singleShot(GUARD_TIME, lambda: self.question is question and [
            button.setEnabled(True) for button in self.answers])
        self.approval.show()
        self.tabs.setCurrentIndex(0)
        self.bring_up()
        if self.tray and not self.isActiveWindow():
            self.tray.showMessage(NAME, question.text)

    def answer(self, answer: str) -> None:
        question = self.question
        self.hide_question()
        if question:
            self.show_line(f"  {question.text} — {answer}")
            question.reply(answer)

    def hide_question(self) -> None:
        self.question = None
        self.approval.hide()

    # Other tabs

    def load_history(self) -> None:
        self.history.clear()
        path = state_dir() / "actions.jsonl"
        if not path.exists():
            return
        with path.open(encoding="utf-8") as f:
            for line in reversed(deque(f, HISTORY)):
                try:
                    e = json.loads(line)
                    when = e["time"][:16].replace("T", " ")
                    self.history.addItem(f"{when}  {STEPS.get(e['action'], e['action'])}: "
                                         f"{e['target']} ({e['result']})")
                except (ValueError, KeyError, TypeError):
                    continue

    def save_keys(self) -> None:
        saved = []
        try:
            for name, field in self.key_fields.items():
                if value := field.text().strip():
                    save_key(name, value)
                    field.clear()
                    field.setPlaceholderText("Saved. Type a new key to replace it.")
                    saved.append(name)
        except (ConfigError, OSError) as e:
            self.settings_note.setText(f"Error: {e}")
            return
        self.core.reset()
        self.settings_note.setText(f"Saved {', '.join(saved)}." if saved
                                   else "Nothing to save.")

    def show_models(self) -> None:
        (model, host, _), voice = thinker(), load_voice_model()
        self.models.setText(
            f"Actions: {model} at {host}\nVoice: {voice.model} at Google\n"
            "What you say, and what the agent reads, is sent to them.")

    def change_engine(self, box: QCheckBox, on: bool) -> None:
        """Only one of the two can be on."""
        other = self.agy_box if box is self.claude_box else self.claude_box
        try:
            save_claude(on and box is self.claude_box)
            save_agy(on and box is self.agy_box)
            self.show_models()
        except (ConfigError, OSError) as e:
            self.settings_note.setText(f"Error: {e}")
            return
        other.blockSignals(True)
        other.setChecked(False)
        other.blockSignals(False)
        self.core.reset()
        self.core.prepare()
        name = "Claude Code" if box is self.claude_box else "Antigravity CLI"
        self.settings_note.setText(f"The next task uses {name if on else 'the API'}.")

    def change_approve_all(self, on: bool) -> None:
        try:
            save_approve_all(on)
        except OSError as e:
            self.settings_note.setText(f"Error: {e}")
            return
        if self.core.agent:
            self.core.agent.tools.guard.approve_all = on
        self.settings_note.setText(
            "It now does everything without asking, including deleting, sending and "
            "buying. Use Stop if it goes wrong." if on else "It asks before it acts.")

    def change_screen(self, on: bool) -> None:
        try:
            save_screen_control(on)
        except OSError as e:
            self.settings_note.setText(f"Error: {e}")
            return
        if self.core.agent:
            self.core.agent.tools.screen_control = on
        self.settings_note.setText("Screen control is on." if on
                                   else "Screen control is off.")

    def change_open_apps(self, on: bool) -> None:
        try:
            show_open_apps(on)
            save_open_apps(on)
        except (DesktopError, OSError) as e:
            self.settings_note.setText(f"Error: {e}")
            return
        self.settings_note.setText("It can now control apps that are already open. Some "
                                   "need to be closed and opened once first." if on else
                                   "It can only control apps opened from now on.")

    def change_login(self, on: bool) -> None:
        try:
            set_login(on)
        except OSError as e:
            self.settings_note.setText(f"Error: {e}")

    # Window

    def bring_up(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.tray:
            event.ignore()
            self.hide()
        else:
            self.quit()

    def quit(self) -> None:
        self.core.stop.press()
        self.core.stop_voice()
        QTimer.singleShot(300, QApplication.quit)


# Start at login

def launcher() -> Path | None:
    """The installed command, or None when run from the project folder."""
    path = Path(sys.executable).with_name(
        ID + "-app" + (".exe" if sys.platform == "win32" else ""))
    return path if path.exists() else None


def _login_file() -> Path:
    from .config import config_path

    return config_path().parent.with_name("autostart") / f"{ID}.desktop"


def _login_registry() -> QSettings:
    return QSettings("HKEY_CURRENT_USER\\Software\\Microsoft\\Windows\\CurrentVersion\\Run",
                     QSettings.Format.NativeFormat)


def login_enabled() -> bool:
    if sys.platform == "win32":
        return _login_registry().contains(ID)
    return _login_file().exists()


def set_login(on: bool) -> None:
    if sys.platform == "win32":
        registry = _login_registry()
        registry.setValue(ID, f'"{launcher()}" --hidden') if on else registry.remove(ID)
        return
    path = _login_file()
    if on:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'[Desktop Entry]\nType=Application\nName={NAME}\n'
                        f'Exec="{launcher()}" --hidden\nIcon={ID}\n', "utf-8")
    else:
        path.unlink(missing_ok=True)


def run_app(hidden: bool = False) -> int:
    app = QApplication(sys.argv[:1])
    app.setApplicationName(ID)
    app.setApplicationDisplayName(NAME)
    app.setDesktopFileName(ID)
    app.setWindowIcon(QIcon(str(ICON)))
    app.setQuitOnLastWindowClosed(False)
    # Only one copy: a second start brings up the first.
    name = f"{ID}-{state_dir().stat().st_uid}"
    running = QLocalSocket()
    running.connectToServer(name)
    if running.waitForConnected(300):
        return 0
    server = QLocalServer()
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    QLocalServer.removeServer(name)
    server.listen(name)
    window = Window(Core())
    window.core.prepare()
    server.newConnection.connect(
        lambda: (server.nextPendingConnection().close(), window.bring_up()))
    if not hidden or not window.tray:
        window.show()
    # Close properly when asked to from outside, such as when logging out.
    signal.signal(signal.SIGTERM, lambda *_: window.quit())
    wake = QTimer(window, timeout=lambda: None)  # Python notices signals only when it runs
    wake.start(500)
    return app.exec()
