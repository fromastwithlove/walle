import fcntl
import os
import pty
import re
import select
import signal
import struct
import subprocess
import tempfile
import termios
import time
from pathlib import Path

import pytest

# Before walle is imported: its paths come from HOME, so nothing here touches your ~/.claude, DerivedData or git config.
os.environ["HOME"] = tempfile.mkdtemp(prefix="walle-home-")
os.environ["WALLE_DERIVED_DATA_ROOT"] = os.path.join(os.environ["HOME"], "DerivedData")
for name in ("WALLE_BRANCH_TYPES", "WALLE_TICKET_PROMPT", "WALLE_THEME", "WALLE_STATE_LOG", "WALLE_TOKEN_LOG", "WALLE_TRASH",
             "XDG_STATE_HOME"):
    os.environ.pop(name, None)
os.environ.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                   "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def commit(cwd, name, text="x"):
    (cwd / name).parent.mkdir(parents=True, exist_ok=True)
    (cwd / name).write_text(text)
    git(cwd, "add", "-A")
    git(cwd, "commit", "-qm", f"add {name}")


@pytest.fixture
def repo(tmp_path):
    """A clone of a bare origin whose main has one commit, with origin/HEAD set."""
    origin, root = tmp_path / "origin.git", tmp_path / "app"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(root))
    git(root, "checkout", "-qb", "main")
    commit(root, "README.md")
    git(root, "push", "-q", "-u", "origin", "main")
    git(root, "remote", "set-head", "origin", "main")
    return root


@pytest.fixture
def e2e_run():
    """Makes runners of scripts/e2e, each with its state in a folder, so a run of your own in this clone stays; stops
    what's left after."""
    script = Path(__file__).resolve().parents[1] / "scripts" / "e2e"
    runs = []

    def runner(folder):
        folder.mkdir(exist_ok=True)

        def run(*args):
            env = {**os.environ, "E2E_STATE": str(folder / "state")}  # read here, so that a test can set the PATH
            return subprocess.run(["sh", str(script), *args], env=env, capture_output=True, text=True, timeout=60)

        run.state = folder / "state"
        runs.append(run)
        return run

    yield runner
    for run in runs:
        run("stop")


@pytest.fixture
def e2e(e2e_run, tmp_path):
    return e2e_run(tmp_path)


class Terminal:
    """Attached to walle like Apple's Terminal: answers OSC 11 with its background, and never says when that changes."""

    def __init__(self, socket, env=()):
        self.background = b"0000/0000/0000"
        self.drawn = b""
        self.asked = 0
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            for name in ("TMUX", "SSH_CONNECTION"):
                os.environ.pop(name, None)
            os.environ.update({"TERM": "xterm-256color", **dict(env)})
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
