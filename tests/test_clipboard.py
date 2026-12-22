"""Where a copy lands: this machine's clipboard, or over SSH the terminal's, on throwaway tmux servers."""

import base64
import os
import re
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from conftest import Terminal

VERSION = re.search(r"(\d+)\.(\d+)", subprocess.run(["tmux", "-V"], capture_output=True, text=True).stdout
                    if shutil.which("tmux") else "")
VERSION = (int(VERSION[1]), int(VERSION[2])) if VERSION else (0, 0)
pytestmark = pytest.mark.skipif(VERSION < (3, 3), reason="needs tmux 3.3")
takes_programs = pytest.mark.skipif(VERSION < (3, 7), reason="walle takes copies from programs from tmux 3.7")

SSH = {"SSH_CONNECTION": "192.0.2.1 50000 192.0.2.2 22"}
COPY = (b"\x01v", b"g", b"v", b"\033[B", b"y")
DOUBLE_CLICK = (b"\033[<0;2;1M\033[<0;2;1m\033[<0;2;1M\033[<0;2;1m",)
TEXT = "SOME_TEXT"
CONF = Path(__file__).resolve().parents[1] / "src" / "walle" / "data" / "tmux.conf"


class Walle:
    """A walle whose clipboard command writes to a file, with TEXT at the top of the window in sight."""

    def __init__(self, e2e, conf=""):
        self.e2e = e2e
        assert e2e("start").returncode == 0
        self.folder = Path(e2e.state.read_text().strip())
        self.socket = str(self.folder / f"tmux-{os.getuid()}" / "walle")
        self.terminals = []
        if conf:
            with open(self.folder / "home" / ".config" / "walle" / "tmux.conf", "a") as f:
                f.write(conf.replace("CLIPBOARD", f"{self.folder}/clipboard"))
            self.tmux("source-file", str(CONF))
        assert e2e("wait", "No sessions.").returncode == 0
        self.window(f"printf '{TEXT}\\n'; exec cat")

    def window(self, command):
        self.e2e("tmux", "new-window", command)

    def tmux(self, *args):
        return self.e2e("tmux", *args).stdout.strip()

    def attach(self, **env):
        terminal = Terminal(self.socket, env)
        self.terminals.append(terminal)
        assert terminal.run(5, lambda: TEXT.encode() in terminal.drawn)
        return terminal

    @property
    def clipboard(self):
        path = self.folder / "clipboard"
        return path.read_text().strip() if path.exists() else None

    def close(self):
        for terminal in self.terminals:
            terminal.close()


@pytest.fixture
def start(e2e_run, tmp_path):
    """Starts a walle, with lines for your own tmux.conf."""
    started = []

    def run(conf=""):
        started.append(Walle(e2e_run(tmp_path / str(len(started))), conf))
        return started[-1]

    yield run
    for w in started:
        w.close()


@pytest.fixture
def walle(start):
    return start()


def sent(terminal):
    """The texts the terminal was asked to put in its clipboard."""
    found = re.findall(rb"\033\]52;[^;]*;([A-Za-z0-9+/=]+)(?:\007|\033\\)", terminal.drawn)
    return [base64.b64decode(text).decode().strip() for text in found]


def press(terminal, keys, others=()):
    """Keys in one terminal, while the others keep reading: tmux holds back redraws, and copies with them, otherwise."""
    for key in keys:
        os.write(terminal.fd, key)
        for t in (terminal, *others):
            t.run(0.3)


def program_copies(walle, text):
    code = base64.b64encode(text.encode()).decode()
    walle.window(f"printf '\\033]52;c;{code}\\007'; exec cat")


APPEND = "set -s copy-command \"cat >> 'CLIPBOARD'\"\n"


@pytest.mark.parametrize("keys", [COPY, DOUBLE_CLICK, (*COPY[:-1], b"\033w"), (*COPY[:-1], b"\r")],
                         ids=["y", "double-click", "tmux's own M-w", "enter"])
def test_a_copy_goes_to_this_machines_clipboard_once(start, keys):
    walle = start("set -g mode-keys emacs\n" + APPEND)
    terminal = walle.attach()
    press(terminal, keys)
    assert terminal.run(5, lambda: walle.clipboard)
    terminal.run(1)
    assert walle.clipboard == TEXT
    assert b"terminal's clipboard" not in terminal.drawn


def test_dragging_copies_too(walle):
    terminal = walle.attach()
    # A new window has no list, so its text starts at the top left.
    press(terminal, (b"\033[<0;1;1M", b"\033[<32;5;1M", b"\033[<32;10;1M", b"\033[<0;10;1m"))
    assert terminal.run(5, lambda: walle.clipboard)
    assert walle.clipboard == TEXT and b"Copied" in terminal.drawn


@pytest.mark.parametrize("keys", [COPY, DOUBLE_CLICK], ids=["y", "double-click"])
def test_a_copy_over_ssh_goes_to_the_terminal_and_leaves_this_machines_clipboard(walle, keys):
    terminal = walle.attach(**SSH)
    press(terminal, keys)
    assert terminal.run(5, lambda: sent(terminal))
    assert sent(terminal) == [TEXT]
    terminal.run(1)
    assert walle.clipboard is None
    if keys == COPY:
        assert b"terminal's clipboard" in terminal.drawn


def test_each_copy_goes_by_the_terminal_it_was_made_in(walle):
    here = walle.attach()
    over_ssh = walle.attach(**SSH)
    press(over_ssh, COPY, [here])
    over_ssh.run(1)
    assert sent(over_ssh) == [TEXT] and walle.clipboard is None
    press(here, COPY, [over_ssh])
    assert here.run(5, lambda: walle.clipboard)
    assert walle.clipboard == TEXT


def test_your_own_copy_command_also_runs_over_ssh(start):
    walle = start("set -s copy-command \"cat > 'CLIPBOARD' # mine\"\n")
    terminal = walle.attach(**SSH)
    press(terminal, COPY)
    assert terminal.run(5, lambda: walle.clipboard)
    assert walle.clipboard == TEXT


def test_a_copy_still_goes_to_the_clipboard_without_tmuxs_own(start):
    walle = start("set -s set-clipboard off\n" + APPEND)
    terminal = walle.attach()
    press(terminal, COPY)
    assert terminal.run(5, lambda: walle.clipboard)
    assert walle.clipboard == TEXT and sent(terminal) == []


def test_your_own_hooks_leave_copying_as_it_is(start):
    walle = start("set-hook -g pane-set-clipboard 'set -g @mine 1'\nset-hook -g client-attached 'set -g @mine 1'\n")
    here = walle.attach()
    press(here, COPY)
    assert here.run(5, lambda: walle.clipboard)
    (walle.folder / "clipboard").unlink()
    over_ssh = walle.attach(**SSH)
    press(over_ssh, COPY, [here])
    over_ssh.run(1)
    assert walle.clipboard is None and walle.tmux("show", "-gv", "@mine") == "1"


@takes_programs
def test_a_copy_in_a_walle_reached_from_this_one_lands_here(start):
    walle, other = start(), start()
    env = [f"{k}={v}" for k, v in SSH.items()]
    walle.window(shlex.join(["env", "-u", "TMUX", *env, "tmux", "-u", "-S", other.socket, "attach"]))
    terminal = walle.attach()
    terminal.run(1)
    # The prefix twice reaches the walle inside.
    press(terminal, (b"\x01" + COPY[0], *COPY[1:]))
    assert terminal.run(5, lambda: walle.clipboard)
    assert walle.clipboard == TEXT and sent(terminal) == [TEXT]
    assert other.clipboard is None


def test_set_clipboard_external_keeps_programs_out_but_not_your_copies(start):
    walle = start("set -s set-clipboard external\n")
    terminal = walle.attach()
    program_copies(walle, "from a program")
    terminal.run(1.5)
    assert walle.clipboard is None
    walle.tmux("last-window")
    press(terminal, COPY)
    assert terminal.run(5, lambda: walle.clipboard)
    assert walle.clipboard == TEXT


@takes_programs
def test_a_program_out_of_sight_leaves_the_clipboard(walle):
    terminal = walle.attach()
    code = base64.b64encode(b"hidden").decode()
    prints = f"printf '\\033]52;c;{code}\\007'"
    walle.tmux("new-window", "-d", f"{prints}; exec cat")
    # Behind the zoomed pane.
    walle.tmux("split-window", f"sleep 1; {prints}; exec cat", ";", "last-pane", ";", "resize-pane", "-Z")
    terminal.run(2.5)
    assert walle.clipboard is None
    program_copies(walle, "in sight")
    assert terminal.run(5, lambda: walle.clipboard)
    assert walle.clipboard == "in sight"


@takes_programs
def test_a_program_over_ssh_or_with_nobody_attached_leaves_this_machines_clipboard(walle):
    # walle's own terminal in the test is attached too.
    walle.tmux("detach-client", "-a", "-s", "walle")
    for client in walle.tmux("list-clients", "-F", "#{client_name}").splitlines():
        walle.tmux("detach-client", "-t", client)
    program_copies(walle, "nobody")
    time.sleep(1)
    assert walle.tmux("list-clients") == "" and walle.clipboard is None
    walle.tmux("last-window")
    terminal = walle.attach(**SSH)
    program_copies(walle, "over ssh")
    assert terminal.run(5, lambda: sent(terminal))
    terminal.run(1)
    assert sent(terminal) == ["over ssh"] and walle.clipboard is None


def test_a_program_cannot_read_what_you_copied(walle):
    walle.tmux("set-buffer", "secret")
    answer = walle.folder / "answer"
    walle.attach()
    walle.window(f"stty raw -echo; printf '\\033]52;c;?\\007'; exec cat > '{answer}'")
    time.sleep(1.5)
    assert answer.read_bytes() == b""


def test_a_missing_clipboard_command_shows_nothing(start):
    walle = start("set -s copy-command no-such-command\n")
    terminal = walle.attach()
    press(terminal, COPY)
    terminal.run(1)
    assert b"no-such-command" not in terminal.drawn and b"returned" not in terminal.drawn
