#!/usr/bin/env python3
"""Stands in for the claude command: opens Editor and clicks Bold, then answers."""

import asyncio
import json
import os
import re
import sys

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

server = json.loads(sys.argv[sys.argv.index("--mcp-config") + 1])["mcpServers"]["desktop"]
token = os.environ["DESKTOP_AGENT_TOKEN"]


async def main():
    print(json.dumps({"type": "system", "subtype": "init"}), flush=True)
    async with httpx2.AsyncClient(
            headers={"Authorization": f"Bearer {token}"}, timeout=30) as http:
        async with Client(streamable_http_client(server["url"], http_client=http)) as c:
            for line in iter(sys.stdin.readline, ""):
                task = json.loads(line)["message"]["content"]
                if task == "crash":
                    sys.exit(1)
                if task == "limit":
                    print(json.dumps({"type": "result", "is_error": True,
                                      "result": "You've hit your limit"}), flush=True)
                    continue

                async def use(tool, **args):
                    return (await c.call_tool(tool, args)).content[0].text

                names = [t.name for t in (await c.list_tools()).tools]
                text = await use("open_app", name="Editor")
                window = re.search(r'(w\d+) "New', text)[1]
                text = await use("read_window", window=window)
                bold = re.search(r'(e\d+) \S+ "Bold"', text)[1]
                text = await use("click", element=bold)
                print(json.dumps({"type": "result", "result":
                                  f"{len(names)} tools; {text.splitlines()[0]}",
                                  "usage": {"input_tokens": 5, "output_tokens": 2}}),
                      flush=True)


asyncio.run(main())
