#!/usr/bin/env python3
"""Stands in for the agy command: opens Editor and reads a long page in parts."""

import asyncio
import json
import os
import re
import sys
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

if sys.argv[1:3] == ["conversations", "clean"]:
    Path(os.environ["CLEANED"]).write_text(" ".join(sys.argv[3:]))
    sys.exit()
server = json.loads(Path(".agents/mcp_config.json").read_text())["mcpServers"]["desktop"]


def say(**event):
    print(json.dumps({"conversation_id": "1fe83bb9-ee99-4749-a301-000000000001", **event}), flush=True)


async def main():
    say(event="init", init={})
    async with httpx2.AsyncClient(headers=server["headers"], timeout=30) as http:
        async with Client(streamable_http_client(server["serverUrl"], http_client=http)) as c:
            for line in iter(sys.stdin.readline, ""):
                task = json.loads(line)["message"]["content"]
                if task == "limit":
                    say(event="result", result={"status": "ERROR", "error": "Quota is used up"})
                    continue

                async def use(tool, **args):
                    return (await c.call_tool(tool, args)).content[0].text

                names = {t.name for t in (await c.list_tools()).tools}
                assert names == set(server["tools"])
                text = await use("open_app", name="Editor")
                window = re.search(r'(w\d+) "New', text)[1]
                whole, largest = "", 0
                part = await use("read_window", window=window)
                while more := re.search(r"\n\(\d+ more characters: .*\)$", part):
                    largest = max(largest, len(part.encode()))
                    whole += part[:more.start()]
                    part = await use("read_more")
                whole += part
                say(event="step_update", step_update={
                    "step_type": "agent_response", "state": "DONE",
                    "usage": {"input_tokens": 5, "cache_read_tokens": 3, "output_tokens": 2}})
                say(event="result", result={"status": "SUCCESS", "response": json.dumps(
                    [whole, largest])})


asyncio.run(main())
