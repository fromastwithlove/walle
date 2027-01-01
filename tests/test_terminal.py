"""walle in a terminal of our own, on a throwaway tmux server: what it asks the terminal and what it draws there."""

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import Terminal

VERSION = re.search(r"(\d+)\.(\d+)", subprocess.run(["tmux", "-V"], capture_output=True, text=True).stdout
                    if shutil.which("tmux") else "")
pytestmark = pytest.mark.skipif(not VERSION or (int(VERSION[1]), int(VERSION[2])) < (3, 4), reason="needs tmux 3.4")

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def terminal(e2e):
    assert e2e("start").returncode == 0
    assert e2e("wait", "No sessions.").returncode == 0
    folder = Path(e2e.state.read_text().strip())
    term = Terminal(str(folder / f"tmux-{os.getuid()}" / "walle"))
    yield term
    term.close()


def test_coming_back_to_the_terminal_asks_once_and_the_list_and_the_tmux_bar_follow(e2e, terminal):
    theme = lambda: e2e("tmux", "show", "-gv", "@walle_theme").stdout.strip()  # noqa: E731
    terminal.run(4)
    assert theme() == "dark"
    for background, name, tab in ((b"ffff/ffff/ffff", "light", b"38;5;166"), (b"0000/0000/0000", "dark", b"38;5;173")):
        terminal.background, terminal.asked = background, 0
        terminal.run(3)
        assert terminal.asked == 0
        terminal.drawn = b""
        terminal.leave_and_come_back()
        assert terminal.run(8, lambda: theme() == name)
        assert terminal.run(5, lambda: re.search(rb"\033\[[\d;]*" + tab + rb"m(\033\[1m)?Sessions", terminal.drawn))
        terminal.run(3)
        assert terminal.asked == 1
    screen = e2e("screen").stdout
    assert "No sessions." in screen and "rgb:" not in screen


def test_titles_with_wide_characters_keep_to_their_row(e2e, terminal):
    """Through the real curses and tmux, which count some characters differently."""
    folder = Path(e2e.state.read_text().strip())
    project = folder / "home" / ".claude" / "projects" / "app"
    project.mkdir(parents=True)
    titles = ["ダークモード切り替えを追加する" * 12, "深色模式" * 40, "다크 모드 " * 40, "Fix 🚀 the 🎉 header " * 12,
              "👍\U0001f3fd❤\ufe0f1\ufe0f\u20e3" * 40, "\U0001f468\u200d\U0001f469\u200d\U0001f467" * 30, "tab\tline\nbreak " * 20,
              "✌\ufe0f☝\ufe0f✍\U0001f3fd⛹\ufe0f" * 30]
    for n, title in enumerate(titles):
        entries = [{"type": "user", "cwd": str(folder / "project"), "timestamp": "2026-01-01T00:00:00Z", "message": {"content": "Hi"}},
                   {"type": "custom-title", "customTitle": title}]
        (project / f"0000000{n}-0000-4000-8000-000000000000.jsonl").write_text("".join(json.dumps(e) + "\n" for e in entries))
    e2e("keys", "r")
    assert e2e("wait", "深色模式").returncode == 0
    rows = [line.split("│")[0] for line in e2e("screen").stdout.splitlines()]
    assert len([row for row in rows if re.match(r" [❯ ] +now  \S.*… *$", row)]) == len(titles)


def test_switching_to_a_window_draws_it_at_its_full_size_at_once(e2e, terminal):
    e2e("tmux", "new-window", "-d", "-n", "other", "sh -c 'echo OTHER; exec cat'")
    window = "=walle:other"
    e2e("tmux", "resize-window", "-t", window, "-x", "100", "-y", "40")
    terminal.run(1)
    terminal.drawn = b""
    os.write(terminal.fd, b"\x01n")
    assert terminal.run(5, lambda: b"OTHER" in terminal.drawn)
    terminal.run(0.5)
    # tmux fills what a window leaves free with dots.
    assert "·".encode() not in terminal.drawn


class Resized:
    """walle with eight windows in a terminal to resize, counting each `fit` its tmux starts."""

    def __init__(self, e2e):
        self.e2e = e2e
        assert e2e("start").returncode == 0
        assert e2e("wait", "No sessions.").returncode == 0
        folder = Path(e2e.state.read_text().strip())
        self.outer = str(folder / "e2e")
        self.started = folder / "started"
        # The hook runs `"$WALLE_BIN" fit`: with sh as WALLE_BIN, that's this script in the server's folder. It stops at
        # 100, so that a runaway ends.
        (folder / "project" / "fit").write_text(
            f"echo >> '{self.started}'\n[ $(wc -l < '{self.started}') -gt 100 ] || exec '{ROOT / 'walle'}' fit\n")
        e2e("tmux", "setenv", "-g", "WALLE_BIN", "/bin/sh")
        e2e("tmux", "source-file", str(ROOT / "src" / "walle" / "data" / "tmux.conf"))
        for _ in range(7):
            e2e("tmux", "new-window", "-d", "exec cat")
        self.resize(150)
        self.settle(150)
        self.started.unlink()

    def resize(self, width):
        subprocess.run(["tmux", "-S", self.outer, "resize-window", "-t", "e2e", "-x", str(width), "-y", "45"], check=True)

    def sizes(self):
        """The width of the terminal's window and of the list, and the sizes of the pane beside it and of the windows
        out of sight."""
        fmt = "#{window_active} #{window_width} #{pane_width} #{pane_height} #{@agents_role}"
        panes = [line.split() for line in self.e2e("tmux", "list-panes", "-a", "-F", fmt).stdout.splitlines()]
        window, width = next((int(p[1]), int(p[2])) for p in panes if p[4:] == ["sidebar"])
        return window, width, {tuple(p[2:4]) for p in panes if p[4:] != ["sidebar"]}

    def settle(self, width):
        """The sizes once they're right for a terminal this wide and stay so, or after 15 s."""
        end, since = time.time() + 15, None
        while time.time() < end and (since is None or time.time() - since < 1):
            window, side, others = sizes = self.sizes()
            right = window == width and side == max(36, round(width * 0.2)) and len(others) == 1
            since = (since or time.time()) if right else None
            time.sleep(0.05)
        return sizes

    @property
    def fits(self):
        return len(self.started.read_text().splitlines()) if self.started.exists() else 0


@pytest.fixture
def resized(e2e):
    return Resized(e2e)


def test_one_resize_starts_one_fit_however_many_windows_are_open(resized):
    resized.resize(200)
    assert resized.settle(200) == (200, 40, {("159", "44")})
    assert resized.fits == 1


def test_a_drag_out_and_back_leaves_every_window_the_right_size(resized):
    for width in (*range(160, 240, 10), 200):
        resized.resize(width)
        time.sleep(0.05)
    assert resized.settle(200) == (200, 40, {("159", "44")})
    assert resized.fits <= 9


def test_switching_windows_after_a_resize_gives_the_list_its_width(resized):
    resized.e2e("tmux", "select-window", "-t", "=walle:2")
    resized.resize(200)
    time.sleep(0.5)
    resized.e2e("tmux", "select-window", "-t", "=walle:1")
    assert resized.settle(200) == (200, 40, {("159", "44")})


def test_a_window_in_sight_in_one_of_two_sessions_keeps_the_size_of_the_terminal(resized):
    resized.e2e("tmux", "new-session", "-d", "-s", "second", "-t", "walle")
    resized.e2e("tmux", "select-window", "-t", "=walle:2")
    time.sleep(1)
    width = lambda: resized.e2e("tmux", "display-message", "-p", "-t", "=walle:2", "#{window_width}").stdout.strip()  # noqa: E731
    assert {width() for _ in range(30)} == {"150"}
    assert resized.fits <= 3
