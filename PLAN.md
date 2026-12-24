# Desktop agent: project plan

24 December 2026

## Goal

One tool that you install on a Linux or Windows PC. You say or type a task, and it carries the task out on that same PC. It does not control one PC from another.

## Assumptions

- Linux comes first (KDE Plasma 6.8.4 on Wayland), then Windows.
- It must run without a graphics card, so all AI models are cloud APIs.
- It must be cheap to run, and must not depend on an Anthropic API account.
- You already use Gemini Live for voice.

## How it works

```
Voice: Gemini Live ─┐
                    ├─→ Agent loop ──→ Approvals, log, stop ──→ Desktop part
Typed command ──────┘      ↑                                     ├─ Linux
                      Action model                               └─ Windows
```

1. Voice or typing produces a plain-text task.
2. The action model picks one step at a time, such as "open KWrite" or "click Save".
3. The safety layer checks each step, and asks you when it needs to.
4. The desktop part does it by finding the control by name. Screenshots are only a fallback.
5. The result goes back to the model until the task is done, then voice tells you the outcome.

Python is used throughout. Only the desktop part differs between Linux and Windows.

## Models

Each job has its own provider, model and key in one settings file.

| Job | Default | Price per million tokens (USD) | Can be swapped for |
|---|---|---|---|
| Voice | `gemini-4-live` | Free tier, or audio at $0.005 a minute in and $0.018 a minute out | `gemini-live-1` (same price), or another live voice model, with some extra code |
| Thinking and actions | OpenAI `gpt-6-luna` | $0.10 in, $0.50 out | Any OpenAI-compatible API with tool calls |
| Free testing | `gemini-3.5-flash-lite` | Free tier, or $0.30 in, $2.50 out | |
| Screenshots (phase 4) | Decide in phase 4 | | Needs a model that accepts images |

- **Rough cost:** a 15-step task at about 5,000 input and 200 output tokens a step is about US$0.01 on `gpt-6-luna`. This is an estimate, to be measured in phase 1.
- **Trade-off:** through the widely supported Chat Completions API, `gpt-6-luna` only allows tool calls with its reasoning turned off. If it makes poor choices, switch model or use OpenAI's Responses API.
- **Free tier warning:** Google may use free-tier content to improve its products, and human reviewers may read it. Use it only with made-up data.

## Phases

### Phase 1: Linux control, by typed command

- List and open installed apps, list windows, read controls, click, and type.
- Approvals, action log, stop switch and settings file.
- Agent loop for any OpenAI-compatible model.
- **Done when:** "open the text editor and type a note" works on your desktop, and declining an approval stops that step.

### Phase 2: Voice

- Gemini Live gets one tool, `do_task`, which hands the text to the agent loop.
- `do_task` replies "started" straight away and reports the result later. Some Live models wait silently for a tool to finish, so a long task would freeze the conversation.
- **Done when:** you can speak a task, hear the result, and interrupt it.

### Phase 3: Windows

- Write the Windows desktop part with UI Automation. The rest is shared.
- **Done when:** the phase 1 and 2 tasks pass on a real Windows PC or virtual machine.

### Phase 4: Screenshots, mouse and keyboard

- For apps that don't expose their controls. On Linux this goes through the Wayland permission portal.
- **Done when:** the agent can use one such app on each system, tested in a virtual machine first.

### Phase 5: A proper app

- Small window or tray icon, history, start at login, and an installer for each system.
- **Done when:** it can be installed and used without a terminal.

## Safety rules, from phase 1

- Opening an app doesn't ask. Clicking and typing do. "Always" covers only that action, in that app, for that run.
- Web browsers ask before every read, unless you choose "Always".
- Pictures, mouse and keyboard are off until you turn them on. Each works on one window, checked again just before acting.
- The first time it reads an app you opened yourself, it asks, because the contents go to the AI provider.
- Approvals are answered on screen, never by voice, so a misheard word can't approve anything.
- Terminals, password managers and system password prompts are blocked. Password fields are never read or filled.
- It can open installed apps, but not run free-form commands.
- Text on screen is treated as information, not instructions, because a web page can contain text meant to trick the model.
- API keys come from a private file outside the project, environment variables or a hidden prompt. They are never saved in the project.

## Privacy

Window titles, text and speech go to the providers you choose. Don't use it with Starconnect or customer data until Starconnect has approved the providers. Where each provider stores data has not been checked, including whether it can stay in Australia.

## Risks

| Risk | Response |
|---|---|
| Accessibility is currently off on your desktop, so open apps show no controls | Start apps with it on, and give you one command to turn it on for everything |
| Some apps expose few or no controls | Phase 4 |
| A click that opens a dialog can report a timeout even though it worked | Read the window again before trying again; never repeat a click blindly |
| A cheap model may choose the wrong control | Approvals, step limit, easy model switch |
| Some Windows apps run as administrator and may refuse control | Leave them out |

## Status

**Phase 1 is finished.** On 24 December 2026 it opened KWrite on the real desktop and typed a shopping list, using `arena-auto`, and stopped when a step was declined. Automated tests pass for approvals, the log, the stop switch, settings and the agent loop. In a separate invisible desktop, the full command opened KWrite, typed a note that included Bangla, and checked it was there, using a scripted stand-in for the AI model.

Tool calls also work with real models through Arena: `arena-auto`, `gpt-6-luna` and `deepseek-v4p1-flash-1214` each finished a small task once, against a pretend editor with made-up text.

The "Save As" problem is solved: the click works once, but the app doesn't reply while its dialog is open, so the agent is told to check before clicking again. The second dialog was an empty helper window, which is now hidden.

**Phases 2 to 5 are built, as of 24 December 2026.** The invisible desktop is a separate KDE session on the same PC.

| Phase | Checked | Still to check |
|---|---|---|
| 2: Voice | A real conversation on the real desktop opened Firefox and spoke the result. Generated speech: "Open Antigravity" was understood. | Stopping a running task by voice, and Bangla, with a real voice |
| 3: Windows | Its logic, with a stand-in for the Windows library. `.github/workflows/windows.yml` installs it on a real Windows and works Notepad, but hasn't been run yet. | Everything on a real Windows PC or virtual machine |
| 4: Screen control | In the invisible desktop, `arena-auto` typed and saved a note in KWrite from pictures alone. KDE's permission question, Bangla typing and shortcuts also worked. | The real desktop, more than one monitor, scaled displays |
| 5: App | In the invisible desktop: install, window, single copy, uninstall. Approvals, Stop, history and start at login pass automated tests. | The real desktop, the tray icon, and Talk from the window |

Firefox control also works: in the invisible desktop, `arena-auto` opened it, went to a made-up page, filled in a box and pressed a button. It also found and played music on YouTube. On the real desktop, an earlier version got stuck there, because it couldn't press Enter in the address bar or see YouTube's page.

MCP servers can be connected. Fast Browser MCP played music on YouTube in 9 seconds, in a separate test browser. It hasn't been tried in the user's own Chrome yet.

Claude Code can do the thinking instead of an API. Four web tasks, all done correctly, on 24 December 2026:

| Engine | Total time |
|---|---|
| Arena, `arena-auto` | 61 s |
| Arena, `gpt-6-luna` with low reasoning | 55 s |
| Claude Code, `claude-haiku-5-5` | 30 to 43 s |
| Claude Code, `claude-sonnet-5-6` | 31 to 33 s |

Antigravity's command-line tool, `agy`, can do it too. A custom agent leaves out its own tools, which can run commands, and giving it the tools' descriptions at the start saves steps. The same four tasks in a test browser on 25 December 2026, all done correctly:

| Engine | Total time |
|---|---|
| `agy` as it comes, `gemini-4-hydrogen-low` | 53 to 59 s |
| `agy` as set up here, `gemini-helium-low` | 43 to 47 s |
| `agy` as set up here, `claude-sonnet-5-5-low` | 41 s |
| Claude Code, `claude-sonnet-5-6` | 24 to 30 s |

A setting turns off all permission questions. It's off until the user ticks it.

- **Free limit:** Google allows 20 `gemini-live-1` sessions a day on the free tier. It lists no daily limit for `gemini-4-live`.
- **Bangla:** two early tests understood generated Bangla speech, and later ones heard it as Hindi or Urdu. The generated speech may be to blame, so this needs a real voice.

## Still to decide

1. Which OpenAI-compatible provider and model you want for actions, if not `gpt-6-luna`.
2. Whether you have a Windows PC or need a virtual machine for phase 3.

The second one blocks finishing phase 3.

## Sources

- [OpenAI pricing](https://developers.openai.com/api/docs/pricing) and [GPT-6 Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)
- [Gemini pricing](https://aistudio.google.com/docs/pricing), [OpenAI compatibility](https://aistudio.google.com/docs/openai) and [terms](https://aistudio.google.com/docs/terms)
- [Gemini Live tool use](https://ai.google.dev/gemini-api/docs/live-tools)
