"""Puts an agent together. The terminal and the app both use this."""

from typing import Callable

import openai

from .agent import Agent, explain
from .backends import get_backend, show_open_apps
from .config import (
    load_action_model, load_agy, load_approve_all, load_claude, load_mcp_servers,
    load_open_apps, load_screen_control)
from .safety import Guard, Stopped, StopSwitch
from .tools import Toolbox
from .worker import Worker


def thinker() -> tuple[str, str, str | None]:
    """The model that chooses the steps, who runs it, and the key it needs, if any."""
    if agy := load_agy():
        return agy.model, "Google, through Antigravity CLI", None
    if claude := load_claude():
        return claude.model, "Anthropic, through Claude Code", None
    config = load_action_model()
    return config.model, config.host, config.key_env


def make_agent(stop: StopSwitch, key: str, ask: Callable[[str], str],
               report: Callable[[str], None]) -> Agent:
    mcp = None
    if servers := load_mcp_servers():
        from .mcp_tools import McpTools  # slow to load, so only when used

        mcp = McpTools(servers)
        for problem in mcp.problems:
            report(f"Couldn't connect to {problem}")
    backend = get_backend()
    if load_open_apps():
        show_open_apps(True)
    tools = Toolbox(backend, Guard(ask, stop, load_approve_all()), thinker()[1],
                    load_screen_control(), mcp)
    if agy := load_agy():
        from .agy_cli import AgyAgent

        return AgyAgent(agy, tools, report)
    if claude := load_claude():
        from .claude_cli import ClaudeAgent

        return ClaudeAgent(claude, tools, report)
    return Agent(load_action_model(), key, tools, report)


def make_worker(make: Callable[[], Agent]) -> Worker:
    """A worker whose tasks always end in a sentence, never an exception."""

    names: list[str] = []

    def ready() -> Callable[[str], str]:
        agent = make()
        names.extend(agent.tools.app_names())

        def do_task(task: str) -> str:
            try:
                return agent.do_task(task)
            except Stopped:
                return "The task was stopped before it finished."
            except openai.APIError as e:
                return f"The task failed: {explain(e)}"

        return do_task

    worker = Worker(ready)
    worker.app_names = names
    return worker
