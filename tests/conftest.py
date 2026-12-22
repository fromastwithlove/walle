import os
import subprocess
import tempfile
from pathlib import Path

import pytest

# Before walle is imported: its paths come from HOME, so nothing here touches your ~/.claude, DerivedData or git config.
os.environ["HOME"] = tempfile.mkdtemp(prefix="walle-home-")
os.environ["WALLE_DERIVED_DATA_ROOT"] = os.path.join(os.environ["HOME"], "DerivedData")
for name in ("WALLE_BRANCH_TYPES", "WALLE_TICKET_PROMPT", "WALLE_THEME", "WALLE_STATE_LOG", "XDG_STATE_HOME"):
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
def e2e(tmp_path):
    """Runs scripts/e2e with its state in tmp_path, so a run of your own in this clone stays; stops what's left after."""
    script = Path(__file__).resolve().parents[1] / "scripts" / "e2e"
    env = {**os.environ, "E2E_STATE": str(tmp_path / "state")}

    def run(*args):
        return subprocess.run(["sh", str(script), *args], env=env, capture_output=True, text=True, timeout=60)

    run.state = tmp_path / "state"
    yield run
    run("stop")
