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

    def __init__(self, config: ClaudeConfig, tools: Toolbox,
                 report: Callable[[str], None] = lambda line: None):
        local = Path.home() / ".local/bin/claude"  # often missing from a menu's PATH
        self.command = shutil.which("claude") or (str(local) if local.exists() else None)
        if not self.command:
            raise ConfigError("Claude Code isn't installed. Install it, or turn it off "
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
            self.process.stdin.write(json.dumps({
                "type": "user", "message": {"role": "user", "content": task}}) + "\n")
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
                    continue  # Claude gave up on this step, so don't do it late
                steps += 1
                if steps > MAX_STEPS:
                    self.close()
                    return f"I stopped after {MAX_STEPS} steps without finishing."
                self.report(name)
                answer.set_result(self.tools.run(name, args))
            elif kind == "ended":
                self.close()
                return ("Claude Code stopped unexpectedly. Run claude in a terminal to "
                        "check that it works and is signed in.")
            elif rest[0].get("type") == "assistant":
                usage = rest[0]["message"].get("usage") or {}
                self.context = sum(usage.get(k) or 0 for k in (
                    "input_tokens", "cache_read_input_tokens",
                    "cache_creation_input_tokens"))
            elif rest[0].get("type") == "result":
                usage = rest[0].get("usage") or {}
                self.tokens_in += sum(v for k, v in usage.items()
                                      if k.endswith("input_tokens") and v)
                self.tokens_out += usage.get("output_tokens") or 0
                text = rest[0].get("result") or ""
                if rest[0].get("is_error"):
                    self.close()
                    return f"Claude Code had a problem: {printable(text)[:300]}"
                return text or "Claude stopped without an answer."

    def _start(self) -> None:
        self.close()
        self.events = events = queue.Queue()
        self.offered = self.tools.definitions()
        self.context, self.last_used = 0, time.monotonic()
        servers = {"mcpServers": {"desktop": {
            "type": "http", "url": f"http://127.0.0.1:{self.port}/mcp",
            "headers": {"Authorization": "Bearer ${DESKTOP_AGENT_TOKEN}"}}}}
        # Use the person's own sign-in, not settings left by another program.
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE", "ANTHROPIC"))}
        env |= {"DESKTOP_AGENT_TOKEN": self.token, "ENABLE_TOOL_SEARCH": "false",
                "MCP_TOOL_TIMEOUT": "3600000"}  # an approval can wait for an hour
        folder = Path.home() / ".cache/desktop-agent"  # empty, so there's no project
        folder.mkdir(parents=True, exist_ok=True)
        self.process = subprocess.Popen(
            [self.command, "-p", "--model", self.config.model, "--effort", "low",
             "--tools", "", "--strict-mcp-config", "--mcp-config", json.dumps(servers),
             "--allowedTools", PREFIX + "*", "--permission-mode", "dontAsk",
             "--setting-sources", "", "--disable-slash-commands",
             "--no-session-persistence", "--system-prompt", PROMPT,
             "--input-format", "stream-json", "--output-format", "stream-json",
             "--verbose"],
            cwd=folder, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        threading.Thread(target=_read, args=(self.process.stdout, events),
                         daemon=True).start()

    def _serve(self) -> int:
        async def list_tools(context, params) -> types.ListToolsResult:
            return types.ListToolsResult(tools=[
                types.Tool(name=f["name"], description=f["description"],
                           input_schema=f["parameters"])
                for f in (d["function"] for d in self.offered)])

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
