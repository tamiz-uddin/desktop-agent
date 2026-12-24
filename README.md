# Desktop agent

Type or say a task in plain words, and it does it on this PC. It opens apps, uses their buttons and text boxes, arranges windows, and works in Chrome through a browser extension. The full plan is in [PLAN.md](PLAN.md).

| System | State |
|---|---|
| Linux with KDE Plasma 6 on Wayland | Works |
| Windows | Written, with an installer, but not yet run on a real Windows PC |

**Contents:** [Install on Linux](#install-on-linux) · [Install on Windows](#install-on-windows) · [First setup](#first-setup) · [Control Chrome](#control-chrome) · [Use it](#use-it) · [Choose what does the thinking](#choose-what-does-the-thinking) · [Settings file](#settings-file) · [Update or remove](#update-or-remove) · [If something doesn't work](#if-something-doesnt-work) · [Limits and privacy](#limits-and-privacy) · [Development](#development)

## Install on Linux

You need:

- Python 3.11 or later and Git
- AT-SPI and its Python bindings
- PipeWire, for voice
- KDE Plasma 6, to arrange windows. Pictures, mouse and keyboard control also need GStreamer's PipeWire plugin.

On Arch-based systems:

```bash
sudo pacman -S --needed git python python-gobject at-spi2-core pipewire gst-plugin-pipewire
```

Get the code. The repository is private, so GitHub asks you to sign in:

```bash
git clone https://github.com/tamiz-uddin/desktop-agent.git
```

Install it for your user only:

```bash
cd desktop-agent && ./install.sh
```

Open **Desktop Agent** from your app menu, then follow [First setup](#first-setup).

## Install on Windows

Use a normal PowerShell window, not one running as administrator.

1. Install [Python](https://www.python.org/downloads/) 3.11 or later and [Git](https://git-scm.com/install/windows). To control Chrome, also install [Node.js](https://nodejs.org/en/download). Then open a new PowerShell window.

2. Get the code. The repository is private, so GitHub asks you to sign in:

   ```powershell
   git clone https://github.com/tamiz-uddin/desktop-agent.git "$HOME\desktop-agent"
   ```

3. Install it for your user only:

   ```powershell
   powershell -ExecutionPolicy RemoteSigned -File "$HOME\desktop-agent\install.ps1"
   ```

4. Open **Desktop Agent** from the Start menu, then follow [First setup](#first-setup).

## First setup

### 1. Add a key for voice

Voice uses Gemini Live. Create a key in [Google AI Studio](https://aistudio.google.com/apikey), then open **Settings** in the app, paste it into **GEMINI_API_KEY** and press **Save keys**. You can skip this if you only want to type.

### 2. Choose what does the thinking

Something has to work out the steps of each task. Pick one:

- **Antigravity CLI (`agy`)**, with your Google account. [Install it](https://antigravity.google/docs/cli/getting-started), run `agy` once in a terminal to sign in, then tick **Think with Antigravity CLI (agy)** under **Settings**. On Windows, this installs it:

  ```powershell
  irm https://antigravity.google/cli/install.ps1 | iex
  ```

- **Claude Code**, with your Claude account. [Install it](https://code.claude.com/docs/en/setup), run `claude` once to sign in, then tick **Think with Claude Code**.
- **An API key.** The default is OpenAI's `gpt-6-luna`: paste your key into **OPENAI_API_KEY** and leave both boxes unticked. See [An API](#an-api) for other services.

### 3. Choose the other settings

| Setting | What it does |
|---|---|
| **Work without asking permission** | It never asks, even before deleting, sending or buying. Read [Approvals](#approvals) first. |
| **I'm wearing headphones** | Lets you talk over the agent. |
| **Control apps that are already open** | Lets it use the buttons in apps you opened yourself. Needed on Linux only. |
| **Let it use pictures of windows, the mouse and the keyboard** | For apps that hide their buttons. |
| **Start when I log in** | Starts it in the system tray. |

### 4. Check it

On Linux:

```bash
desktop-agent --check
```

On Windows:

```powershell
& "$env:LOCALAPPDATA\DesktopAgent\venv\Scripts\desktop-agent.exe" --check
```

Then type a small task, such as "open the calculator", and press **Do it**.

## Control Chrome

[Fast Browser MCP](https://github.com/tamiz-uddin/fast-browser-mcp) lets the agent work in your own Chrome, with your sign-ins. It needs Node.js.

1. Get it and build it. On Linux:

   ```bash
   git clone https://github.com/tamiz-uddin/fast-browser-mcp.git ~/fast-browser-mcp
   ```

   ```bash
   cd ~/fast-browser-mcp && npm install && npm run build
   ```

   On Windows:

   ```powershell
   git clone https://github.com/tamiz-uddin/fast-browser-mcp.git "$HOME\fast-browser-mcp"
   ```

   ```powershell
   cd "$HOME\fast-browser-mcp"; npm.cmd install; npm.cmd run build
   ```

2. Add this to the [settings file](#settings-file). If you put it in another folder, change the path:

   ```toml
   [mcp.chrome]
   command = "node"
   args = ["~/fast-browser-mcp/dist/index.js"]
   ```

3. Quit Desktop Agent from its tray icon and open it again. This writes the connection details into the extension's folder, so do it before the next step.

4. In Chrome, open `chrome://extensions`, turn on **Developer mode**, press **Load unpacked** and choose the `extension` folder inside `fast-browser-mcp`.

5. Run the check above. It should list `MCP server chrome` with a number of tools. Then try "open YouTube and play some calm music".

Without this, websites open in Firefox on Linux, if it's installed, because the agent can read pages there. On Windows they open in the default browser.

## Use it

### Type

Type a task and press **Do it**. **Stop** ends it before its next step, and **History** lists what it did. Closing the window leaves it in the system tray; use **Quit** there to end it.

Things to try:

- "Minimise Chrome", "Close the calculator", "Put Dolphin on the left half of the screen"
- "Open KWrite and type a shopping list: milk, eggs, bread"
- "Go to Wikipedia and tell me when Ada Lovelace was born"

### Talk

Press **Talk** and say what you want, in English, Bangla or another language Gemini Live supports. Say "stop" to stop a task before its next step. It stops listening after five minutes of quiet.

The microphone is muted while the agent talks, so it doesn't hear itself. With headphones on, tick **I'm wearing headphones** to talk over it.

### From a terminal

On Linux, use `desktop-agent`. On Windows, use the full path shown in [Check it](#4-check-it).

| Command | What it does |
|---|---|
| `desktop-agent "open KWrite"` | Does one task |
| `desktop-agent --voice` | Talks. Add `--headphones` to talk over it. |
| `desktop-agent --stop` | Stops the running task. You can give this a keyboard shortcut. |
| `desktop-agent --check` | Checks the setup |

### Approvals

Unless you turned questions off:

- Apps, and websites you name, open without asking. Other websites ask first.
- It asks before clicking or typing, before closing a window, and before reading a window you opened yourself. **Always** covers that action in that app until you quit.
- It asks once per task before reading a web browser, and a yes covers every page it opens during that task, so keep email and banking closed.
- Clicks that look risky, such as Delete or Send, ask every time. This can't recognise every wording, so read before you agree.
- Approvals must be answered on the screen, so a misheard word can't approve anything.

With **Work without asking permission** ticked, it does everything on its own, including deleting, sending and buying, and a web page or document it reads could mislead it. Terminals, password managers and password fields stay off limits, except inside a browser controlled by an MCP server, and **Stop** still works.

## Choose what does the thinking

| Choice | Account | Four web tasks in a test browser |
|---|---|---|
| Claude Code, `claude-sonnet-5-6` | Claude | 24 to 30 s |
| Antigravity CLI, `gemini-helium-low` | Google | 43 to 47 s |
| An API | An API key | Depends on the service and model |

Claude Code and `agy` stay running between tasks, so they answer faster and remember what you just did, for up to 10 minutes. They get only this program's tools, not their own, so they can't run commands or open files by themselves, and the same questions, limits, history and **Stop** apply. This is for your own use: to give the program to other people, use an API key.

### Antigravity CLI

```toml
[agy]
enabled = true
model = "gemini-helium-low"
```

`agy models` lists the other models, and `agy usage` shows what's left of your limits. If this and Claude Code are both enabled, this one is used. `agy` always saves its conversations, so the program deletes its own ones when it closes them. If it crashes, one can stay in `~/.gemini/antigravity-cli`.

### Claude Code

```toml
[claude]
enabled = true
model = "claude-sonnet-5-6"
```

### An API

For Gemini, which uses `GEMINI_API_KEY`:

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

## Settings file

| What | Linux | Windows |
|---|---|---|
| Settings | `~/.config/desktop-agent/config.toml` | `%USERPROFILE%\.config\desktop-agent\config.toml` |
| Keys | `~/.config/desktop-agent/keys.env` | `%USERPROFILE%\.config\desktop-agent\keys.env` |
| History | `~/.local/state/desktop-agent/actions.jsonl` | `%USERPROFILE%\.local\state\desktop-agent\actions.jsonl` |

Create the file if it doesn't exist, and save it as plain UTF-8. Everything in it is optional. Restart the app after changing it.

Keys are easiest to add in the app. The keys file has one per line, such as `GEMINI_API_KEY=`, with the key after the equals sign. It is plain text, so anyone who can use your account can read it. On Linux it must be private: `chmod 600 ~/.config/desktop-agent/keys.env`. An environment variable with the same name is used first.

### Voice

```toml
[voice]
model = "gemini-4-live"
language = "bn"
```

`language` sets the language and accent it speaks. Without it, the model decides.

### Apps that are already open

```toml
[apps]
already_open = true
```

The agent can always bring a window to the front, minimise, maximise, restore or close it, or put it on half of the screen. To use the buttons inside an app, the app must show them to other programs. On Linux, apps the agent opens itself do. For apps that were already open, this turns on the desktop's accessibility setting, which lets any program you run read and control your other apps, not only this one. Unticking the box turns it off. Some apps, such as Chrome and code editors, may still hide their controls.

### Apps that hide their buttons

```toml
[screen]
enabled = true
```

- KDE asks you the first time. If you let it restore the permission later, the agent keeps that permission in its own folder, so KDE shouldn't ask again.
- It takes a picture of one window at a time and asks before sending it. Terminals and password managers stay off limits, and it won't act if another window is in the way.
- The description in a click question comes from the AI, so check that it makes sense. Enter, Delete and most shortcuts ask every time.
- The model must accept images.

### Other MCP servers

The agent can use tools from any MCP server. Give each a name of your choice, and either a program to start or an address:

```toml
[mcp.example]
command = "node"
args = ["/path/to/server.js"]

[mcp.another]
url = "http://127.0.0.1:3000/mcp"
```

If a server needs keys, put them in `keys.env` and list their names, such as `pass_keys = ["EXAMPLE_TOKEN"]`. Only connect servers you trust, because they run as programs on your PC.

## Update or remove

Quit the app from its tray icon first. In the project folder, get the new code and install it again. On Linux:

```bash
git pull && ./install.sh
```

On Windows:

```powershell
git pull; powershell -ExecutionPolicy RemoteSigned -File install.ps1
```

For Fast Browser MCP, run `git pull`, `npm install` and `npm run build` in its folder, restart Desktop Agent, then press **Reload** on the extension in `chrome://extensions`.

To remove the app but keep your settings, keys and history, run `./install.sh --uninstall` on Linux, or this on Windows:

```powershell
powershell -ExecutionPolicy RemoteSigned -File install.ps1 -Uninstall
```

## If something doesn't work

Run the [check](#4-check-it) first.

| Problem | Try |
|---|---|
| "Antigravity CLI isn't installed" or "Claude Code isn't installed" | Install it, then restart the app |
| "stopped unexpectedly" | Run `agy` or `claude` in a terminal, to see whether it works and is signed in |
| A message about quota or a limit | Wait for it to reset, or tick a different choice under **Settings** |
| Chrome isn't controlled | Check that Chrome is open and the extension is on, then press **Reload** on it. If you loaded the extension before starting the app, Reload is needed. |
| It can't see an app's buttons | Tick **Control apps that are already open**. If the app still hides them, tick **Let it use pictures of windows**. |
| It can't reach the accessibility service (Linux) | Log out and in again, or run `systemctl --user restart at-spi-dbus-bus.service` |
| An app won't respond on Windows | Apps running as administrator can't be controlled |
| No sound or microphone (Linux) | Check that `pw-record` and `pw-play` are installed. They come with PipeWire. |

## Limits and privacy

It won't:

- read or control terminals or password managers, or fill in password fields
- run commands. It only opens installed apps.
- recognise a terminal built into another app, such as a code editor. Don't approve typing or clicks there unless you're sure.

While you talk to it, everything the microphone hears goes to Google until you end the conversation, and so do task results and the names of your installed apps. On Gemini's free tier, Google can use it to improve its products; on the paid tier it says it doesn't.

Your tasks, window titles, and the contents of windows and web pages it reads go to whatever does the thinking: Google for `agy`, Anthropic for Claude Code, or the API service you chose. Don't use it with work or customer data unless that service is approved for it. The history file lists app, button and website names, but not typed text.

## Development

Run it from the project folder without installing. On Linux:

```bash
python3 -m venv --system-site-packages .venv
```

```bash
.venv/bin/python -m pip install -r requirements.txt
```

```bash
.venv/bin/python -m desktop_agent --app
```

Tests:

```bash
.venv/bin/python -m pytest --ignore tests/test_linux.py
```

This one uses real apps in a separate, invisible KDE session, so it doesn't touch your desktop:

```bash
tests/headless.sh .venv/bin/python -m pytest tests/test_linux.py
```

On Windows, `tests/test_windows_real.py` opens Notepad, types in it and closes it, so don't run it with unsaved work there. The **Windows** workflow under GitHub's **Actions** tab installs the app on a Windows machine and runs the same test. Start it by hand.
