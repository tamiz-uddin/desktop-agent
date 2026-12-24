"""Lets Antigravity's command-line tool, agy, do the thinking. It works like
claude_cli: agy gets only this program's own tools, not its own."""

import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .claude_cli import PROMPT as CLAUDE_PROMPT, PREFIX as CLAUDE_PREFIX, ClaudeAgent
from .tools import Picture

PREFIX = "mcp_desktop_"
MORE = "read_more"
MAX_BYTES = 9000  # agy cuts the middle out of results longer than about 10,000
PROMPT = CLAUDE_PROMPT.replace(CLAUDE_PREFIX, PREFIX) + f"""
- Long results come in parts. Call {MORE} for the next part only if what you need \
wasn't in the parts you have."""
# Its own tools are already left out. This is in case an update brings them back.
SETTINGS = {"toolPermission": "request-review", "permissions": {
    "allow": ["mcp(desktop/*)"],
    "deny": [f"{action}(*)" for action in (
        "command", "write_file", "read_file", "read_url", "execute_url")]}}


class AgyAgent(ClaudeAgent):
    name, program = "Antigravity CLI", "agy"
    extra_tools = [{"name": MORE, "description": "The next part of the last long result.",
                    "parameters": {"type": "object", "properties": {}}}]
    rest = ""  # what's left of the last long result
    conversation = ""

    def _start(self) -> None:
        super()._start()
        self.rest = ""

    def close(self) -> None:
        super().close()
        while not self.events.empty():  # it may not have had a task yet
            kind, *rest = self.events.get_nowait()
            if kind == "event":
                self.conversation = rest[0].get("conversation_id") or self.conversation
        if re.fullmatch(r"[0-9a-f-]{36}", self.conversation):
            # agy always saves what it read, so delete this conversation afterwards.
            # Its own command leaves the transcript behind.
            shutil.rmtree(Path.home() / ".gemini/antigravity-cli/brain"
                          / self.conversation, ignore_errors=True)
            subprocess.Popen([self.command, "conversations", "clean", "--yes",
                              self.conversation], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.conversation = ""

    def _command(self, folder: Path, env: dict[str, str]) -> tuple[list[str], Path]:
        for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
            env.pop(key, None)  # use the person's own sign-in, not a paid key
        # Removed when the program ends. Only this user can open it.
        self.folder = tempfile.TemporaryDirectory(prefix="agy-", dir=folder,
                                                  ignore_cleanup_errors=True)
        settings = Path(self.folder.name) / ".agents"
        (settings / "agents").mkdir(parents=True)
        # Without "eager", it reads each tool's description from a file first.
        names = [d["function"]["name"] for d in self.offered] + [MORE]
        (settings / "mcp_config.json").write_text(json.dumps({"mcpServers": {"desktop": {
            "serverUrl": f"http://127.0.0.1:{self.port}/mcp",
            "headers": {"Authorization": f"Bearer {self.token}"},
            "timeoutSeconds": 3600,  # an approval can wait for an hour
            "tools": {name: {"eager": True} for name in names}}}}), "utf-8")
        (settings / "agents/desktop-agent.md").write_text(
            "---\nname: desktop-agent\ndescription: Controls the desktop\ntools: []\n"
            f"excludeDefaultComponents: true\n---\n{PROMPT}\n", "utf-8", newline="\n")
        return [
            self.command, "--agent", "desktop-agent", "--model", self.config.model,
            "--no-server", "--settings", json.dumps(SETTINGS),
            "--disable-slash-commands", "--input-format", "stream-json",
            "--output-format", "stream-json", "-p", ""], Path(self.folder.name)

    def _message(self, task: str) -> dict:
        return {"event": "user", "message": {"role": "user", "content": task}}

    def _use(self, name: str, args: dict) -> str | Picture:
        if name == MORE:
            return self._part(self.rest or "There is no more.")
        result = self.tools.run(name, args)
        if isinstance(result, Picture):
            self.rest = ""
            return result
        return self._part(result)

    def _part(self, text: str) -> str:
        data = text.encode()
        if len(data) <= MAX_BYTES:
            self.rest = ""
            return text
        part = data[:MAX_BYTES].decode(errors="ignore")
        part = part[:part.rfind("\n") + 1 or None] if "\n" in part[len(part) // 2:] else part
        self.rest = text[len(part):]
        return f"{part}\n({len(self.rest)} more characters: call {MORE} to see them.)"

    def _answer(self, event: dict) -> tuple[str, bool] | None:
        self.conversation = event.get("conversation_id") or self.conversation
        step = event.get("step_update") or {}
        if step.get("step_type") == "agent_response" and (usage := step.get("usage")):
            self.context = sum(usage.get(k) or 0 for k in (
                "input_tokens", "cache_read_tokens"))
            self.tokens_in += self.context
            self.tokens_out += usage.get("output_tokens") or 0
        if event.get("event") != "result":
            return None
        result = event["result"]
        failed = result.get("status") != "SUCCESS"
        return (result.get("error") if failed else result.get("response")) or "", failed
