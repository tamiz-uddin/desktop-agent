"""Real apps in a private, invisible desktop. Run through headless.sh."""

import os
import pty
import select
import subprocess
import sys
import time
from pathlib import Path

import pytest
from fake_model import fake_model

if os.environ.get("WAYLAND_DISPLAY") != "wl-test":
    pytest.skip("run with tests/headless.sh", allow_module_level=True)

ROOT = Path(__file__).parent.parent


def find(listing, *parts):
    for line in listing.splitlines():
        if all(p in line for p in parts):
            return line.split()[0]
    raise AssertionError(f"{parts} not in:\n{listing}")


def run_cli(url, task, answers, tmp_path):
    """Run the real command on a pseudo-terminal, answering its questions."""
    config = tmp_path / "config/desktop-agent/config.toml"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(f'[action]\nbase_url = "{url}"\nmodel = "fake"\nkey_env = "FAKE"\n')
    main, side = pty.openpty()
    process = subprocess.Popen(
        [sys.executable, "-m", "desktop_agent", task], cwd=ROOT, stdin=side,
        stdout=side, stderr=side, env=os.environ | {"FAKE": "test"})
    os.close(side)
    output, answered, deadline = "", 0, time.monotonic() + 40
    while time.monotonic() < deadline:
        if select.select([main], [], [], 0.2)[0]:
            try:
                output += os.read(main, 4096).decode(errors="replace")
            except OSError:
                break
        elif process.poll() is not None:
            break
        if output.count("or n (no): ") > answered:
            time.sleep(0.1)
            os.write(main, answers[answered].encode() + b"\n")
            answered += 1
    process.kill() if process.poll() is None else None
    return process.wait(), output


def test_open_editor_and_type_a_note(tmp_path):
    note = "আমার নোট: buy milk"
    seen = {}

    def keep(name, value):
        seen[name] = value
        return value

    script = [
        lambda last: ("list_apps", {"search": "kwrite"}),
        lambda last: ("open_app", {"name": "KWrite"}),
        lambda last: ("read_window", {"window": find(last, "KWrite")}),
        lambda last: ("click", {"element": find(last, '"New', "[clickable]")}),
        lambda last: ("list_windows", {}),
        lambda last: ("read_window", {"window": find(last, "KWrite")}),
        lambda last: ("type_text", {"element": find(last, " text ", "[editable]"),
                                    "text": note, "mode": "append"}),
        lambda last: (keep("typed", last), ("list_windows", {}))[1],
        lambda last: ("read_window", {"window": find(last, "KWrite")}),
        lambda last: (keep("final", last), "Wrote the note.")[1],
    ]
    with fake_model(script) as (url, _):
        code, output = run_cli(url, "type a note", ["y", "y"], tmp_path)
    assert code == 0, output
    assert "Open KWrite?" not in output and "Wrote the note." in output
    assert "Typed, and checked" in seen["typed"]
    assert note in seen["final"]


def test_declining_a_click(tmp_path):
    script = [
        lambda last: ("open_app", {"name": "KWrite"}),
        lambda last: ("read_window", {"window": find(last, "KWrite")}),
        lambda last: ("click", {"element": find(last, '"New', "[clickable]")}),
        lambda last: "You said no." if "declined" in last else "wrong",
    ]
    with fake_model(script) as (url, _):
        code, output = run_cli(url, "open a note", ["", "n"], tmp_path)
    assert code == 0 and "You said no." in output
    assert output.count("or n (no): ") == 2  # the blank answer asked again


def test_click_that_opens_a_dialog(tmp_path):
    from desktop_agent.backends import DesktopError, get_backend

    path = tmp_path / "note.txt"
    path.write_text("hello\n")
    backend = get_backend()
    process = subprocess.Popen(["kwrite", path], stdout=-3, stderr=-3)
    try:
        def windows():
            return [w for w in backend.list_windows() if w.pid == process.pid]

        def wait_for(count):
            end = time.monotonic() + 10
            while len(windows()) != count and time.monotonic() < end:
                time.sleep(0.2)
            assert len(windows()) == count
            return windows()

        window = wait_for(1)[0]
        menu = backend.read_window(window, include_menus=True)
        save_as = next(e for e in menu if e.name == "File > Save As…")
        assert backend.refresh(save_as).name == save_as.name
        with pytest.raises(DesktopError, match="may have worked"):
            backend.click(save_as)
        titles = [w.title for w in wait_for(2)]
        assert sum("Save File" in t for t in titles) == 1
        assert path.read_text() == "hello\n"
    finally:
        process.kill()
        process.wait()
