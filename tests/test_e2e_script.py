import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "e2e"

pytestmark = pytest.mark.skipif(not shutil.which("tmux"), reason="needs tmux")


@pytest.fixture
def e2e(tmp_path):
    """Runs scripts/e2e with its state in tmp_path, so a run of your own in this clone stays; stops what's left after."""
    env = {**os.environ, "E2E_STATE": str(tmp_path / "state")}

    def run(*args):
        return subprocess.run(["sh", str(SCRIPT), *args], env=env, capture_output=True, text=True, timeout=60)

    run.state = tmp_path / "state"
    yield run
    run("stop")


def test_start_runs_walle_on_its_own_server_in_a_folder_that_stop_removes(e2e):
    assert e2e("start").returncode == 0
    folder = Path(e2e.state.read_text().strip())
    assert e2e("wait", "Sessions").returncode == 0
    assert "No sessions." in e2e("screen").stdout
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
    e2e("wait", "Sessions")
    out = e2e("wait", "-t", "1", "text that never shows")
    assert out.returncode == 1
    assert "No sessions." in out.stderr


def test_keys_go_to_walle(e2e):
    e2e("start")
    e2e("wait", "Sessions")
    e2e("keys", "?")
    assert e2e("wait", "open on the right").returncode == 0
