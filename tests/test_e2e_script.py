import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from walle.sessions import STATES, alive, session_state

pytestmark = pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")


def test_start_runs_walle_on_its_own_server_in_a_folder_that_stop_removes(e2e):
    assert e2e("start").returncode == 0
    folder = Path(e2e.state.read_text().strip())
    assert e2e("wait", "No sessions.").returncode == 0
    assert (folder / "e2e").is_socket()
    assert [p.name for p in (folder / f"tmux-{os.getuid()}").iterdir()] == ["walle"]
    assert e2e("tmux", "has-session", "-t", "=walle").returncode == 0

    assert e2e("stop").returncode == 0
    assert not folder.exists()
    assert not e2e.state.exists()


def test_start_again_replaces_the_run_before(e2e):
    e2e("start")
    first = Path(e2e.state.read_text().strip())
    assert e2e("start").returncode == 0
    assert not first.exists()
    assert Path(e2e.state.read_text().strip()).is_dir()


def test_a_start_that_fails_leaves_nothing(e2e, tmp_path):
    folders = lambda: set(Path(os.environ.get("TMPDIR", "/tmp")).glob("walle-e2e.*"))  # noqa: E731
    before = folders()
    out = e2e("start", str(tmp_path / "missing"))
    assert out.returncode != 0
    assert not e2e.state.exists()
    assert folders() == before


def test_wait_gives_up_and_shows_the_screen(e2e):
    e2e("start")
    e2e("wait", "No sessions.")
    out = e2e("wait", "-t", "1", "text that never shows")
    assert out.returncode == 1
    assert "No sessions." in out.stderr


def test_keys_go_to_walle(e2e):
    e2e("start")
    e2e("wait", "Sessions")
    e2e("keys", "?")
    assert e2e("wait", "open on the right").returncode == 0


# ---------- start --seed ----------

class Seeded:
    def __init__(self, e2e):
        assert e2e("start", "--seed").returncode == 0
        self.folder = Path(e2e.state.read_text().strip())
        self.agents = self.folder / "agents.json"
        self.pids = [row["pid"] for row in json.loads(self.agents.read_text())]

    def walle(self, *args):
        env = {**os.environ, "HOME": str(self.folder / "home"), "PATH": f"{self.folder / 'bin'}:{os.environ['PATH']}"}
        root = Path(__file__).resolve().parents[1]
        return subprocess.run([str(root / "walle"), *args], env=env, capture_output=True, text=True, check=True).stdout

    def states(self):
        """title -> its state, None for one that has ended."""
        return {s["title"]: session_state(s) for s in json.loads(self.walle("list", "--json"))}

    def set(self, title, **fields):
        rows = json.loads(self.agents.read_text())
        next(row for row in rows if row["name"] == title).update(fields)
        self.agents.write_text(json.dumps(rows))


@pytest.fixture
def seeded(e2e):
    return Seeded(e2e)


def in_time(check):
    end = time.time() + 10
    while not check() and time.time() < end:
        time.sleep(0.05)
    return check()


def test_a_seeded_start_lists_a_session_in_each_state_and_worktrees_with_and_without_one(e2e, seeded):
    states = seeded.states()
    assert sorted(map(str, states.values())) == sorted(map(str, [*STATES, None]))
    assert e2e("wait", "APP-124").returncode == 0
    screen = e2e("screen").stdout
    assert "APP-123" in screen and all(title in screen for title in states)
    assert "APP-124  (no sessions)" in seeded.walle("list")


def test_a_seeded_sessions_state_follows_the_file_while_walle_runs(e2e, seeded):
    assert e2e("wait", "●  now  Add dark mode").returncode == 0
    seeded.set("Add dark mode", status="waiting", waitingFor="permission prompt")
    e2e("keys", "r")
    assert e2e("wait", "!  now  Add dark mode").returncode == 0


def test_a_seeded_session_whose_process_ends_has_ended(seeded):
    assert seeded.states()["Add dark mode"] == "idle"
    pid = next(row["pid"] for row in json.loads(seeded.agents.read_text()) if row["name"] == "Add dark mode")
    os.kill(pid, 1)
    assert in_time(lambda: not alive(pid))
    assert seeded.states()["Add dark mode"] is None


def test_stop_ends_the_seeded_sessions_processes(e2e, seeded):
    assert len(seeded.pids) == len(STATES) and all(map(alive, seeded.pids))
    assert e2e("stop").returncode == 0
    assert in_time(lambda: not any(map(alive, seeded.pids)))
    assert not seeded.folder.exists()


def test_a_seeded_start_takes_no_folder_and_leaves_the_run_before(e2e, tmp_path):
    e2e("start")
    before = e2e.state.read_text()
    for args in (["--seed", str(tmp_path)], [str(tmp_path), "--seed"]):
        out = e2e("start", *args)
        assert out.returncode != 0 and "--seed" in out.stderr
    assert e2e.state.read_text() == before and Path(before.strip()).is_dir()
    assert [p.name for p in tmp_path.iterdir()] == ["state"]
