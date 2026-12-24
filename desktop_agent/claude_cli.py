"""Lets Claude Code, already installed and signed in on this computer, do the
thinking instead of an API. It gets only this program's own tools, over a private
local connection, so every step still goes through the same checks."""

import asyncio
import atexit
import concurrent.futures
import json
import os
import queue
import secrets
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import uvicorn
from mcp import types
from mcp.server.lowlevel import Server

from .agent import MAX_STEPS, SYSTEM_PROMPT
from .config import ClaudeConfig, ConfigError
from .safety import printable
from .tools import Picture, Toolbox

IDLE_LIMIT = 600  # seconds before it forgets earlier tasks
CONTEXT_LIMIT = 80_000  # tokens; longer conversations are slower
PREFIX = "mcp__desktop__"
PROMPT = SYSTEM_PROMPT + f"""
- Every tool's name starts with {PREFIX} here. Ignore that part when following these \
rules.
- You may remember earlier tasks, so "it" can mean something from one of them, but \
check what is on the screen now."""


class ClaudeAgent:
    """Used like Agent. All tools run on the thread that calls do_task."""

    name, program = "Claude Code", "claude"
    extra_tools: list[dict] = []

    def __init__(self, config: ClaudeConfig, tools: Toolbox,
                 report: Callable[[str], None] = lambda line: None):
        # Where they install themselves, which is often not on a menu's PATH.
        places = [Path.home() / ".local/bin" / self.program,
                  Path.home() / f".local/bin/{self.program}.exe",
                  Path(os.environ.get("LOCALAPPDATA", Path.home()))
                  / self.program / f"bin/{self.program}.exe"]
        self.command = shutil.which(self.program) or next(
            (str(p) for p in places if p.exists()), None)
        if not self.command:
            raise ConfigError(f"{self.name} isn't installed. Install it, or turn it off "
                              "under Settings.")
        self.config, self.tools, self.report = config, tools, report
        self.tokens_in = self.tokens_out = 0
        self.token = secrets.token_urlsafe(32)
        self.events: queue.Queue = queue.Queue()
        self.process: subprocess.Popen | None = None
        self.context = 0
        self.last_used = 0.0
        self.offered: list[dict] = []
        self.port = self._serve()
        atexit.register(self.close)
        self._start()  # ready before the first task

    def do_task(self, task: str) -> str:
        self.tools.begin(task)
        self.tools.guard.stop.check()
        if (self.process is None or self.process.poll() is not None
                or self.context > CONTEXT_LIMIT
                or time.monotonic() - self.last_used > IDLE_LIMIT
                or self.offered != self.tools.definitions()):
            self._start()
        try:
            return self._run(task)
        except BaseException:
            self.close()  # it may be partway through something
            raise
        finally:
            self.last_used = time.monotonic()

    def close(self) -> None:
        if self.process:
            self.process.kill()
            self.process.wait()
            self.process = None

    def _run(self, task: str) -> str:
        try:
            self.process.stdin.write(json.dumps(self._message(task)) + "\n")
            self.process.stdin.flush()
        except OSError:
            pass  # it has ended; the reader says so
        steps = 0
        while True:
            self.tools.guard.stop.check()
            try:
                kind, *rest = self.events.get(timeout=0.2)
            except queue.Empty:
                continue
            if kind == "tool":
                name, args, answer = rest
                if not answer.set_running_or_notify_cancel():
                    continue  # it gave up on this step, so don't do it late
                steps += 1
                if steps > MAX_STEPS:
                    self.close()
                    return f"I stopped after {MAX_STEPS} steps without finishing."
                self.report(name)
                answer.set_result(self._use(name, args))
            elif kind == "ended":
                self.close()
                return (f"{self.name} stopped unexpectedly. Run {self.program} in a "
                        "terminal to check that it works and is signed in.")
            elif result := self._answer(rest[0]):
                text, failed = result
                if failed:
                    self.close()
                    return f"{self.name} had a problem: {printable(text)[:300]}"
                return text or f"{self.name} stopped without an answer."

    def _message(self, task: str) -> dict:
        return {"type": "user", "message": {"role": "user", "content": task}}

    def _use(self, name: str, args: dict) -> str | Picture:
        return self.tools.run(name, args)

    def _answer(self, event: dict) -> tuple[str, bool] | None:
        """The closing message and whether it's an error, once the task has ended."""
        if event.get("type") == "assistant":
            usage = event["message"].get("usage") or {}
            self.context = sum(usage.get(k) or 0 for k in (
                "input_tokens", "cache_read_input_tokens",
                "cache_creation_input_tokens"))
        elif event.get("type") == "result":
            usage = event.get("usage") or {}
            self.tokens_in += sum(v for k, v in usage.items()
                                  if k.endswith("input_tokens") and v)
            self.tokens_out += usage.get("output_tokens") or 0
            return event.get("result") or "", bool(event.get("is_error"))
        return None

    def _start(self) -> None:
        self.close()
        self.events = events = queue.Queue()
        self.offered = self.tools.definitions()
        self.context, self.last_used = 0, time.monotonic()
        # Use the person's own sign-in, not settings left by another program.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE", "ANTHROPIC"))}
        folder = Path.home() / ".cache/desktop-agent"  # empty, so there's no project
        folder.mkdir(parents=True, exist_ok=True)
        command, folder = self._command(folder, env)
        self.process = subprocess.Popen(
            command, cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=_read, args=(self.process.stdout, events),
                         daemon=True).start()

    def _command(self, folder: Path, env: dict[str, str]) -> tuple[list[str], Path]:
        """What to run and where. Adds what it needs to env."""
        servers = {"mcpServers": {"desktop": {
            "type": "http", "url": f"http://127.0.0.1:{self.port}/mcp",
            "headers": {"Authorization": "Bearer ${DESKTOP_AGENT_TOKEN}"}}}}
        env |= {"DESKTOP_AGENT_TOKEN": self.token, "ENABLE_TOOL_SEARCH": "false",
                "MCP_TOOL_TIMEOUT": "3600000"}  # an approval can wait for an hour
        return [
            self.command, "-p", "--model", self.config.model, "--effort", "low",
            "--tools", "", "--strict-mcp-config", "--mcp-config", json.dumps(servers),
            "--allowedTools", PREFIX + "*", "--permission-mode", "dontAsk",
            "--setting-sources", "", "--disable-slash-commands",
            "--no-session-persistence", "--system-prompt", PROMPT,
            "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose"], folder

    def _serve(self) -> int:
        async def list_tools(context, params) -> types.ListToolsResult:
            return types.ListToolsResult(tools=[
                types.Tool(name=f["name"], description=f["description"],
                           input_schema=f["parameters"])
                for f in [d["function"] for d in self.offered] + self.extra_tools])

        async def call_tool(context, params) -> types.CallToolResult:
            answer: concurrent.futures.Future = concurrent.futures.Future()
            self.events.put(("tool", params.name, params.arguments or {}, answer))
            return _result(await asyncio.wrap_future(answer))

        app = Server("desktop", on_list_tools=list_tools,
                     on_call_tool=call_tool).streamable_http_app()
        expected = f"Bearer {self.token}".encode()

        async def private(scope, receive, send) -> None:
            if scope["type"] == "http" and not secrets.compare_digest(
                    dict(scope["headers"]).get(b"authorization", b""), expected):
                await send({"type": "http.response.start", "status": 401, "headers": []})
                await send({"type": "http.response.body", "body": b""})
                return
            await app(scope, receive, send)

        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(private, log_config=None, lifespan="on"))
        server.install_signal_handlers = lambda: None
        threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[listener])),
                         daemon=True).start()
        return listener.getsockname()[1]


def _read(output, events: queue.Queue) -> None:
    for line in output:
        try:
            events.put(("event", json.loads(line)))
        except json.JSONDecodeError:
            pass
    events.put(("ended",))


def _result(result: str | Picture) -> types.CallToolResult:
    pictures = result.urls if isinstance(result, Picture) else []
    text = result.text if isinstance(result, Picture) else result
    content: list[Any] = [types.TextContent(type="text", text=text)]
    for url in pictures:
        kind, _, data = url.removeprefix("data:").partition(";base64,")
        content.append(types.ImageContent(type="image", data=data, mime_type=kind))
    return types.CallToolResult(content=content, is_error=text.startswith("Error: "))
