import argparse
import asyncio
import getpass
import sys

import openai

from .agent import explain
from .backends import DesktopError, get_backend
from .config import (
    ConfigError, config_path, keys_path, load_action_model, load_key,
    load_mcp_servers, load_voice_model)
from .safety import Stopped, StopSwitch, printable
from .session import make_agent, make_worker, thinker
from .terminal import ask


def check() -> int:
    action, voice = load_action_model(), load_voice_model()
    backend = get_backend()
    model, host, _ = thinker()
    print(f"Action model: {model} at {host}")
    print(f"Voice model: {voice.model} at Google")
    for name in dict.fromkeys((action.key_env, voice.key_env)):
        print(f"API key ({name}): {'set' if load_key(name) else 'not set, will ask'}")
    print(f"Keys file: {keys_path()}{'' if keys_path().exists() else ' (none)'}")
    print(f"Settings file: {config_path()}"
          f"{'' if config_path().exists() else ' (none, using defaults)'}")
    if servers := load_mcp_servers():
        from .mcp_tools import McpTools

        mcp = McpTools(servers)
        for name in servers:
            count = sum(t.server == name for t in mcp.tools.values())
            print(f"MCP server {name}: {f'{count} tools' if count else 'not connected'}")
        for problem in mcp.problems:
            print(f"  {problem}")
    print(f"Readable windows open now: {len(backend.list_windows())}")
    if sys.platform.startswith("linux") and not backend.accessibility_enabled():
        from .backends.linux import ENABLE_COMMAND

        print("Accessibility is off, so only apps this tool opens can be read. "
              f"To include apps that are already open, run:\n  {ENABLE_COMMAND}")
    return 0


def get_key(name: str, service: str) -> str:
    key = load_key(name) or getpass.getpass(
        f"API key for {service} (hidden, not saved): ")
    if not key:
        raise ConfigError("An API key is needed.")
    return key


def _ask(stop: StopSwitch):
    return lambda question: ask(question, stop)


def _report(name: str) -> None:
    print(f"  - {printable(name)}")


def run_task(task: str) -> int:
    model, host, key_name = thinker()
    stop = StopSwitch()
    agent = make_agent(stop, get_key(key_name, host) if key_name else "", _ask(stop),
                       _report)
    stop.clear()
    print(f"Using {model} at {host}. What the agent reads is sent "
          "there. Ctrl+C stops it.")
    try:
        print("\n" + printable(agent.do_task(task)))
    finally:
        print(f"({agent.tokens_in} tokens in, {agent.tokens_out} out)")
    return 0


def run_voice(headphones: bool) -> int:
    from google.genai.errors import APIError
    from websockets.exceptions import ConnectionClosed

    from .audio import AudioError
    from .voice import talk

    voice = load_voice_model()
    _, host, key_name = thinker()
    action_key = get_key(key_name, host) if key_name else ""
    voice_key = get_key(voice.key_env, "Google")
    stop = StopSwitch()

    worker = make_worker(lambda: make_agent(stop, action_key, _ask(stop), _report))
    print(f"Everything the microphone hears goes to Google ({voice.model}) until you "
          f"press Ctrl+C.\nTasks, and what the agent reads, go to {host}.")
    if not headphones:
        print("The microphone is muted while the agent talks. With headphones on, "
              "add --headphones to talk over it.")
    try:
        asyncio.run(talk(voice, voice_key, worker, stop, headphones))
    except AudioError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except (APIError, ConnectionClosed, OSError) as e:
        reason = printable(str(e))[:300]
        if "quota" in reason:
            reason = (f"you've reached Google's limit for {voice.model}. "
                      "See https://aistudio.google.com/rate-limit")
        print(f"Error: the voice service ended the session: {reason}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="desktop_agent", description="Do a task on this computer.")
    parser.add_argument("task", nargs="*", help="what to do, in plain words")
    parser.add_argument("--voice", action="store_true", help="talk instead of typing")
    parser.add_argument("--app", action="store_true", help="open the window")
    parser.add_argument("--hidden", action="store_true",
                        help="with --app, start as a tray icon only")
    parser.add_argument("--headphones", action="store_true",
                        help="with --voice, let you talk over the agent")
    parser.add_argument("--check", action="store_true", help="check the setup")
    parser.add_argument("--stop", action="store_true", help="stop a running task")
    args = parser.parse_args()
    try:
        if args.stop:
            StopSwitch().press()
            print("Stopping before the next step.")
            return 0
        if args.check:
            return check()
        if args.app:
            from .app import run_app

            return run_app(args.hidden)
        if args.voice:
            return run_voice(args.headphones)
        task = " ".join(args.task) or input("What should I do? ")
        return run_task(task) if task.strip() else 0
    except (KeyboardInterrupt, EOFError):
        print("\nStopped.")
    except Stopped as e:
        print(f"\n{e}")
    except (ConfigError, DesktopError) as e:
        print(f"Error: {e}", file=sys.stderr)
    except openai.APIError as e:
        print(f"Error: {explain(e)}", file=sys.stderr)
    return 1


def app_main() -> int:
    """The installed app's own command, for the menu and start at login."""
    from .app import run_app

    return run_app("--hidden" in sys.argv[1:])


if __name__ == "__main__":
    sys.exit(main())
