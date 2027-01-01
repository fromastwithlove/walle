import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from walle.sessions import STATES, alive, session_state

ROOT = Path(__file__).resolve().parents[1]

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


def test_stop_waits_for_what_still_writes_in_the_folder(e2e):
    e2e("start")
    folder = Path(e2e.state.read_text().strip())
    late = "trap 'sleep 0.5; mkdir -p \"$HOME/late\"; exit' HUP; touch \"$HOME/ready\"; while :; do sleep 0.05; done"
    assert e2e("tmux", "new-window", "-d", "sh", "-c", late).returncode == 0
    assert in_time((folder / "home" / "ready").exists)
    assert e2e("stop").returncode == 0
    time.sleep(1)
    assert not folder.exists()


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
        self.e2e = e2e
        self.folder = Path(e2e.state.read_text().strip())
        self.agents = self.folder / "agents.json"
        self.pids = [row["pid"] for row in json.loads(self.agents.read_text())]

    def walle(self, *args):
        out = self.e2e("walle", *args)
        assert out.returncode == 0, out.stdout + out.stderr
        return out.stdout

    def trashed(self):
        return sorted(p.name for p in (self.folder / "trash").glob("*/*"))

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


# ---------- the Trash and the clone of a run ----------

def test_a_session_deleted_in_the_list_goes_to_the_runs_trash(e2e, seeded):
    assert e2e("wait", "Write the changelog").returncode == 0
    e2e("keys", "/")
    e2e("keys", "-l", "changelog")
    e2e("keys", "Enter")
    assert in_time(lambda: "Fix login crash" not in e2e("screen").stdout)
    e2e("keys", "j", "BSpace")
    assert e2e("wait", "Trash? y/n").returncode == 0
    e2e("keys", "y")
    assert e2e("wait", "Moved 1 session(s)").returncode == 0
    assert seeded.trashed() == ["00000004-0000-4000-8000-000000000000.jsonl"]


def test_a_worktrees_sessions_go_to_the_runs_trash(seeded):
    pid = next(row["pid"] for row in json.loads(seeded.agents.read_text()) if row["name"] == "Plan the offline mode")
    os.kill(pid, 1)
    assert in_time(lambda: not alive(pid))
    assert "1 session(s) to the Trash" in seeded.walle("clean", "APP-123", "--yes")
    assert seeded.trashed() == ["00000005-0000-4000-8000-000000000000.jsonl"]


def test_uninstall_in_a_run_takes_the_runs_walle_and_not_this_clone(seeded):
    assert in_time((seeded.folder / "home" / ".local" / "state" / "walle").is_dir)
    said = seeded.walle("uninstall", "--yes")
    assert "Couldn't remove" not in said
    # Settings, cache, logs and the clone: each is a folder called walle.
    assert seeded.trashed() == ["walle"] * 4
    assert not (seeded.folder / "walle").exists() and not (seeded.folder / "bin" / "walle").is_symlink()
    assert str(ROOT) not in said and (ROOT / "walle").is_file()


def test_a_sessions_folders_of_the_same_name_all_go_to_the_runs_trash(seeded):
    sid = "00000004-0000-4000-8000-000000000000"
    claude = seeded.folder / "home" / ".claude"
    transcript = next(claude.glob(f"projects/*/{sid}.jsonl"))
    for folder in (transcript.with_suffix(""), claude / "file-history" / sid, claude / "session-env" / sid):
        folder.mkdir(parents=True)
        (folder / "kept").write_text("x")
    assert "Moved 1 session(s)" in seeded.walle("trash", sid, "--yes")
    assert seeded.trashed() == [sid] * 3 + [f"{sid}.jsonl"]
    assert len(list((seeded.folder / "trash").glob("*/*/kept"))) == 3


def test_a_run_keeps_away_from_the_keychain_the_browser_and_terminal(e2e, tmp_path, monkeypatch):
    # Later on the PATH than the run's own, so a run without them gets here and not to the real ones.
    real = tmp_path / "real"
    real.mkdir()
    for name in ("security", "open", "osascript"):
        (real / name).write_text(f'#!/bin/sh\ntouch "{tmp_path}/reached-$(basename "$0")"\n')
        (real / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{real}:{os.environ['PATH']}")
    seeded = Seeded(e2e)
    seeded.walle("issues")
    assert not (tmp_path / "reached-security").exists()
    seeded.walle("resume", "00000004")
    seeded.walle("uninstall", "--yes")
    assert sorted(p.name for p in tmp_path.glob("reached-*")) == []
    asked = (seeded.folder / "asked").read_text()
    assert "security find-generic-password" in asked and "delete-generic-password" not in asked
    assert "osascript -e" in asked and "claude --resume 00000004" in asked
    assert shutil.which("open", path=seeded.folder / "bin")


def test_a_walle_command_needs_a_run_that_is_still_going(e2e, seeded):
    subprocess.run(["tmux", "-S", str(seeded.folder / "e2e"), "kill-server"], check=True)
    out = e2e("walle", "list")
    assert out.returncode == 1 and "the run has ended" in out.stderr and not out.stdout


def test_the_runs_trash_refuses_what_is_outside_the_run(seeded, tmp_path):
    (tmp_path / "mine").write_text("x")
    inside = seeded.folder / "agents.json"
    out = subprocess.run([seeded.folder / "bin" / "trash", inside, tmp_path / "mine"], capture_output=True, text=True)
    assert out.returncode != 0 and "outside the run" in out.stderr
    assert (tmp_path / "mine").exists() and inside.exists() and seeded.trashed() == []
