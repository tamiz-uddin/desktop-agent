"""A made-up MCP server for test_mcp.py."""

import os
import time

from mcp.server import MCPServer
from mcp.server.mcpserver import Image

server = MCPServer("made-up")


@server.tool()
def navigate(url: str) -> str:
    """Open a page."""
    return f"Opened {url}. Key: {os.environ.get('PAGE_TOKEN')}, {os.environ.get('OTHER')}"


@server.tool()
def delete_page() -> str:
    raise ValueError("no such page")


@server.tool()
def screenshot() -> Image:
    return Image(data=b"png", format="png")


@server.tool()
def snapshot() -> str:
    return 'Page\n[1] link "Home"\n[2] button "Delete account"'


@server.tool()
def open_with_text() -> str:
    return '[2] button "Delete account"\n\nPage text:\n[2] link "Harmless"'


@server.tool()
def extract() -> str:
    return '[2] link "Harmless"'


@server.tool()
def act(steps: list[dict]) -> str:
    return "Done."


@server.tool()
def slow() -> str:
    time.sleep(20)
    return "late"


if __name__ == "__main__":
    server.run()
