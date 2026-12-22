"""walle in a terminal of our own, on a throwaway tmux server: what it asks the terminal and what it draws there."""

import fcntl
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import termios
import time
from pathlib import Path

import pytest

VERSION = re.search(r"(\d+)\.(\d+)", subprocess.run(["tmux", "-V"], capture_output=True, text=True).stdout
                    if shutil.which("tmux") else "")
pytestmark = pytest.mark.skipif(not VERSION or (int(VERSION[1]), int(VERSION[2])) < (3, 4), reason="needs tmux 3.4")


class Terminal:
    """Attached to walle like Apple's Terminal: answers OSC 11 with its background, and never says when that changes."""

    def __init__(self, socket):
        self.background = b"0000/0000/0000"
        self.drawn = b""
        self.asked = 0
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.environ.pop("TMUX", None)
            os.environ["TERM"] = "xterm-256color"
            os.execvp("tmux", ["tmux", "-u", "-S", socket, "attach"])
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 45, 160, 0, 0))

    def run(self, secs, until=lambda: False):
        end = time.time() + secs
        while time.time() < end and not until():
            if select.select([self.fd], [], [], 0.05)[0]:
                data = os.read(self.fd, 65536)
                self.drawn += data
                for _ in re.findall(rb"\033\]11;\?", data):
                    self.asked += 1
                    os.write(self.fd, b"\033]11;rgb:" + self.background + b"\033\\")
        return until()

    def leave_and_come_back(self):
        os.write(self.fd, b"\033[O")
        self.run(0.2)
        os.write(self.fd, b"\033[I")

    def close(self):
        os.kill(self.pid, signal.SIGKILL)
        os.waitpid(self.pid, 0)
        os.close(self.fd)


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
