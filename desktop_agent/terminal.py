"""Questions on the terminal."""

import os
import sys

from .safety import StopSwitch


def ask(question: str, stop: StopSwitch) -> str:
    """Ask for approval. A blank answer asks again; anything unclear means no,
    and so does the stop switch."""
    if not sys.stdin.isatty():
        print(f"  {question} No terminal to ask on, so no.")
        return "no"
    try:
        import termios

        # Keys pressed before the question appeared mustn't answer it.
        termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except ImportError:
        pass
    print(f"\a\n  {question}")
    reply = ""
    while not reply:
        print("  Type y (yes), a (always for this app, this run) or n (no): ",
              end="", flush=True)
        line = _read_line(stop)
        if not line:
            print()
            return "no"
        reply = line.strip().casefold()
    return {"y": "yes", "yes": "yes", "a": "always", "always": "always"}.get(reply, "no")


def _read_line(stop: StopSwitch) -> str | None:
    """A typed line, or None if stopped or the terminal closed."""
    if os.name == "posix":
        import select

        while not select.select([sys.stdin], [], [], 0.3)[0]:
            if stop.path.exists():
                return None
    return sys.stdin.readline() or None
