"""Tools from MCP servers the user has connected in the settings file."""

import asyncio
import atexit
import concurrent.futures
import json
import os
import re
import threading
from dataclasses import dataclass
from typing import Any

from mcp import Client, MCPError, StdioServerParameters

from .backends import DesktopError
from .config import McpConfig, load_key
from .safety import StopSwitch, one_line

CONNECT_WAIT = 30
CALL_WAIT = 120
MAX_RESULT = 20000
# Browser servers number the items on a page, as in: [12] button "Send"
NUMBERED = re.compile(r"^\[(\d+)\] (.+)$", re.MULTILINE)
# Results of these are the page's own words, which could imitate such a list.
PAGE_TEXT = ("extract", "network", "debug", "text")


@dataclass
class ServerTool:
    server: str
    name: str
    definition: dict


class McpTools:
    """Keeps the connections open on a thread of its own, for as long as the
    program runs."""

    def __init__(self, servers: dict[str, McpConfig]):
        self.tools: dict[str, ServerTool] = {}
        self.problems: list[str] = []
        self.clients: dict[str, Client] = {}
        self.items: dict[str, dict[int, str]] = {}  # numbered items, by server
        self.closing = asyncio.Event()
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        started = {}
        self.held = []
        for name, config in servers.items():
            ready: concurrent.futures.Future = concurrent.futures.Future()
            self.held.append(asyncio.run_coroutine_threadsafe(
                self._hold(name, config, ready), self.loop))
            started[name] = ready
        atexit.register(self.close)
        concurrent.futures.wait(started.values(), CONNECT_WAIT)
        for name, ready in started.items():
            if not ready.done():
                self.problems.append(f"{name} didn't answer")
            elif error := ready.exception():
                self.problems.append(f"{name}: {_reason(error)}")

    def close(self) -> None:
        """Without this, a server that listens on a port would outlive the program."""
        self.loop.call_soon_threadsafe(self.closing.set)
        concurrent.futures.wait(self.held, 5)

    async def _hold(self, name: str, config: McpConfig, ready) -> None:
        try:
            async with Client(_target(config)) as client:
                cursor, found = None, []
                while True:
                    page = await client.list_tools(cursor=cursor)
                    found += page.tools
                    if not (cursor := page.next_cursor):
                        break
                self.clients[name] = client
                for tool in found:
                    self._add(name, tool)
                ready.set_result(None)
                await self.closing.wait()
        except Exception as e:  # one bad server mustn't stop the others
            if not ready.done():
                ready.set_exception(e)
        finally:
            self.clients.pop(name, None)

    def _add(self, server: str, tool) -> None:
        # Services allow only these characters, and 64 of them.
        full = re.sub(r"[^A-Za-z0-9_-]", "_", f"{server}__{tool.name}")[:64]
        if full in self.tools:
            return
        self.tools[full] = ServerTool(server, tool.name, {
            "type": "function",
            "function": {"name": full, "description": (tool.description or "")[:1000],
                         "parameters": tool.input_schema}})

    def describe(self, full: str, args: dict) -> tuple[str, bool]:
        """What the numbers in these arguments stand for, and whether anything they
        point to is unknown."""
        items = self.items.get(self.tools[full].server, {})
        names, unknown = [], False

        def search(value) -> None:
            nonlocal unknown
            if isinstance(value, dict):
                for key, inner in value.items():
                    if key in ("ref", "targetRef") and inner is not None:
                        names.append(f"[{inner}] is {items.get(inner, 'unknown')}")
                        unknown |= inner not in items
                    elif key in ("selector", "targetSelector") and inner:
                        unknown = True
                    else:
                        search(inner)
            elif isinstance(value, list):
                for inner in value:
                    search(inner)

        search(args)
        return "; ".join(dict.fromkeys(names)), unknown

    def _remember(self, tool: ServerTool, text: str, args: dict) -> None:
        if any(word in tool.name for word in PAGE_TEXT):
            return
        # A page's own text could contain lines made to look like numbered items.
        text = text.partition("\n\nPage text")[0]
        if found := {int(n): name for n, name in NUMBERED.findall(text)}:
            old = self.items.get(tool.server, {}) if args.get("diff") else {}
            self.items[tool.server] = old | found

    def call(self, full: str, args: dict, stop: StopSwitch) -> tuple[str, list[str]]:
        """The result's text, and any pictures as data addresses."""
        tool = self.tools[full]
        client = self.clients.get(tool.server)
        if client is None:
            raise DesktopError(f"{tool.server} is no longer connected.")
        future = asyncio.run_coroutine_threadsafe(
            client.call_tool(tool.name, args, read_timeout_seconds=CALL_WAIT), self.loop)
        while True:
            try:
                result = future.result(0.3)
                break
            except concurrent.futures.TimeoutError:
                if future.done():
                    raise DesktopError(f"{tool.server} took too long.") from None
                if stop.path.exists():
                    future.cancel()
                    stop.check()
            except Exception as e:  # the server's own failure, whatever it is
                raise DesktopError(f"{tool.server} failed: {_reason(e)}") from e
        texts, pictures = [], []
        for item in result.content:
            if item.type == "text":
                texts.append(item.text)
            elif item.type == "image":
                pictures.append(f"data:{item.mime_type};base64,{item.data}")
        text = "\n".join(texts)
        if not text and result.structured_content:
            text = json.dumps(result.structured_content, ensure_ascii=False)
        self._remember(tool, text, args)
        if len(text) > MAX_RESULT:
            text = text[:MAX_RESULT] + "\n(cut short)"
        return ("Error: " if result.is_error else "") + (text or "Done."), pictures


def _target(config: McpConfig):
    if config.url:
        return config.url
    # The library passes on only basic variables, so add the ones asked for.
    env = {name: value for name in config.pass_keys if (value := load_key(name))}
    return StdioServerParameters(
        command=os.path.expanduser(config.command),
        args=[os.path.expanduser(a) for a in config.args], env=env or None)


def _reason(error: BaseException) -> str:
    while isinstance(error, BaseExceptionGroup):
        error = error.exceptions[0]
    detail = str(error) if isinstance(error, (MCPError, OSError)) else ""
    return one_line(f"{type(error).__name__} {detail}".strip(), 200)
