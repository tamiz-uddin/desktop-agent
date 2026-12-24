# Desktop agent

Type or say a task in plain words, and it does it on this PC. It finds buttons and text boxes by name, and can also use pictures of windows, the mouse and the keyboard. The full plan is in [PLAN.md](PLAN.md).

It works on Linux with KDE Plasma. The Windows version is written but hasn't been run on Windows yet.

## Install

### Linux

Needs Python 3.11 or later, AT-SPI and its Python bindings (`at-spi2-core` and `python-gobject` on Arch-based systems), and PipeWire for voice. Screen control also needs KDE Plasma 6 and GStreamer's PipeWire plugin (`gst-plugin-pipewire`).

```bash
./install.sh
```

Then open **Desktop Agent** from your app menu. After changing the code, run it again to update. To remove the app but keep your settings, run `./install.sh --uninstall`.

### Windows

Install Python 3.11 or later from python.org, then run this in the project folder:

```powershell
powershell -ExecutionPolicy RemoteSigned -File install.ps1
```

Then open **Desktop Agent** from the Start menu. Add `-Uninstall` to remove it.

### From the project folder, without installing

```bash
python3 -m venv --system-site-packages .venv
```

```bash
.venv/bin/python -m pip install -r requirements.txt
```

```bash
.venv/bin/python -m desktop_agent --app
```

Replace `--app` with `--check` to check the setup.

## API keys

You need an API key for the action model. The default is OpenAI's `gpt-6-luna`. Add your keys in the app under **Settings**, or put them in `~/.config/desktop-agent/keys.env`, one per line, and make the file private with `chmod 600`:

```
GEMINI_API_KEY=
OPENAI_API_KEY=
```

The file is plain text, so anyone who can use your account can read it. An environment variable with the same name is used first. With neither, the tool asks each time without showing or saving the key.

## Use

In the app, type a task and press **Do it**, or press **Talk**. Approvals appear as buttons in the window. **History** lists what it did. Closing the window leaves it in the system tray; use **Quit** there to end it.

Or use the terminal:

```bash
.venv/bin/python -m desktop_agent "open KWrite and type a shopping list: milk, eggs, bread"
```

It opens apps without asking. It asks before clicking or typing, and before reading a window you opened yourself. Websites you name, such as "go to YouTube", open without asking; others ask first. They open in Firefox if it's installed, because the tool can read pages there. It asks once per task before reading a web browser, and a yes covers every page it opens during that task, so keep email and banking closed; **Always** covers that browser until you quit it or end the run. Otherwise, **Always** covers that action in that app until you end the run (in the app window, until you quit). Clicks that look risky, such as Delete or Send, ask every time, but this can't recognise every wording, so read before you agree.

To never be asked, tick **Work without asking permission** under **Settings**. It then does everything on its own, including deleting, sending and buying, and a web page or document it reads could mislead it. Terminals, password managers and password fields stay off limits, except inside a browser controlled by an MCP server, and **Stop** still works.

To stop, press **Stop** in the app or Ctrl+C in the terminal, or run this from anywhere in the project folder (you can give it a keyboard shortcut):

```bash
.venv/bin/python -m desktop_agent --stop
```

## Talk to it

```bash
.venv/bin/python -m desktop_agent --voice
```

Say what you want done. Gemini Live listens and talks, and the action model does the work. Approvals still appear on screen and must be answered there, so a misheard word can't approve anything. Say "stop" to stop a task before its next step. Press Ctrl+C to end the conversation; it also ends after five minutes of quiet.

The microphone is muted while the agent talks, so it doesn't hear itself. With headphones on, add `--headphones` to talk over it.

To change the voice settings, add this to `~/.config/desktop-agent/config.toml`. Both lines are optional:

```toml
[voice]
model = "gemini-live-1"
language = "bn"
```

`language` sets the language and accent it speaks. Without it, the model decides.

## Apps that hide their buttons

Turn on **Let it use pictures of windows, the mouse and the keyboard** under Settings, or add this to `config.toml`:

```toml
[screen]
enabled = true
```

- KDE asks you the first time. If you let it restore the permission later, the tool keeps that permission in its own folder and KDE stops asking.
- It takes a picture of one window at a time and asks before sending it. Terminals and password managers stay off limits, and it won't act if another window is in the way.
- The description in a click question comes from the AI, so check that it makes sense. Enter, Delete and most shortcuts ask every time.
- The action model must accept images.

## Connect MCP servers

The agent can use tools from MCP servers, such as one that controls a browser. Add each to `config.toml` with a name of your choice, as either a program to start:

```toml
[mcp.browser]
command = "node"
args = ["/path/to/server.js"]
```

or an address to connect to:

```toml
[mcp.browser]
url = "http://127.0.0.1:3000/mcp"
```

If a server needs keys, put them in `keys.env` and list their names, such as `pass_keys = ["EXAMPLE_TOKEN"]`. Run `--check` to see whether it connects, then restart the app. Unless you turned off the questions, every tool asks before it's used, and its results go to the action model. Only connect servers you trust, because they run as programs on your PC.

## Think with Claude Code instead of an API

If Claude Code is installed and signed in on this computer, tick **Think with Claude Code on this computer, not the API** under **Settings**, or add this to `config.toml`:

```toml
[claude]
enabled = true
model = "claude-sonnet-5-6"
```

It stays running between tasks, so it answers faster and remembers what you just did, for up to 10 minutes. It gets only this program's tools, not Claude Code's own, so the same questions, limits, history and **Stop** apply. What the agent reads goes to Anthropic under the account Claude Code is signed in to, and counts towards that plan's limits. This is for your own use: to give the program to other people, use an API key.

## Choose the action model

Edit `~/.config/desktop-agent/config.toml`. For Gemini, which uses `GEMINI_API_KEY`:

```toml
[action]
provider = "gemini"
```

For any other OpenAI-compatible service that supports tool calls:

```toml
[action]
base_url = "https://api.example.com/v1"
model = "model-name"
key_env = "EXAMPLE_API_KEY"
```

`key_env` is the name of the key in `keys.env`. Never put the key itself in this file.

## Apps that are already open

On KDE Plasma the tool can bring any window to the front, minimise, maximise, restore or close it, or put it on half of the screen. Closing asks first, unless you've turned questions off. Terminals and password managers are left out.

To use the buttons inside an app, the app must expose them. Apps the tool opens itself do. For apps that were already open, turn on **Control apps that are already open** under Settings, or add this to `config.toml`:

```toml
[apps]
already_open = true
```

This turns on the desktop's accessibility setting, which lets any program you run read and control your other apps, not only this one. Unticking the box turns it off. Some apps, such as Chrome and code editors, may still hide their controls.

If it says it can't reach the accessibility service, log out and in again, or run:

```bash
systemctl --user restart at-spi-dbus-bus.service
```

## What it won't do

- Read or control terminals or password managers, or fill in password fields.
- Run commands. It only opens installed apps.
- Recognise a terminal built into another app, such as a code editor. Don't approve typing or clicks there unless you're sure.

## Privacy

While you talk to it, everything the microphone hears goes to Google until you end the conversation, and so do task results and the names of your installed apps. On Gemini's free tier, Google can use it to improve its products; on the paid tier it says it doesn't.

Window titles, and the contents of windows you let it read, go to the AI service you chose. Don't use it with work or customer data unless that service is approved for it. Actions are logged in `~/.local/state/desktop-agent/actions.jsonl`. Typed text isn't logged, but app and button names are.

## Tests

```bash
.venv/bin/python -m pytest --ignore tests/test_linux.py
```

This one uses real apps in a separate, invisible KDE session, so it doesn't touch your desktop:

```bash
tests/headless.sh .venv/bin/python -m pytest tests/test_linux.py
```
