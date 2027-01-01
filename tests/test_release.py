import re
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import commit, git

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "release.py"


@pytest.fixture
def project(tmp_path):
    """A repo with walle's two version files at 0.1.0."""
    root = tmp_path / "walle"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    (root / "pyproject.toml").write_text('[project]\nname = "walle"\nversion = "0.1.0"\n')
    commit(root, "src/walle/__init__.py", '"""walle."""\n\n__version__ = "0.1.0"\n')
    return root


def run(root, *args, notes="", bench=""):
    return subprocess.run([sys.executable, str(SCRIPT), *args], cwd=root, capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(root.parent),
                            "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "RELEASE_NOTES": notes,
                            "RELEASE_BENCH": bench,
                            "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                            "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def release(root, part, notes=""):
    """bump, then tag what it printed, as release.yml does once the tests pass; the tag run and the notes."""
    bumped = run(root, "bump", part)
    if bumped.returncode:
        return bumped, ""
    out = root.parent / "notes.md"
    r = run(root, "tag", bumped.stdout.strip(), str(out), notes=notes)
    return r, out.read_text() if out.exists() else ""


def test_first_release_tags_the_version_as_it_is(project):
    r, notes = release(project, "minor")
    assert r.stdout.strip() == "v0.1.0"
    assert git(project, "describe", "--tags") == "v0.1.0"
    assert git(project, "log", "--format=%s", "-1") == "add src/walle/__init__.py"
    assert "first release" in notes


@pytest.mark.parametrize("part, expected", [("patch", "0.1.1"), ("minor", "0.2.0"), ("major", "1.0.0")])
def test_bump_commits_the_version_without_a_tag(project, part, expected):
    release(project, "patch")
    commit(project, "a.txt")
    r = run(project, "bump", part)
    assert r.stdout.strip() == expected
    assert f'version = "{expected}"' in (project / "pyproject.toml").read_text()
    assert f'__version__ = "{expected}"' in (project / "src" / "walle" / "__init__.py").read_text()
    assert git(project, "log", "--format=%s", "-1") == f"Release {expected}"
    assert git(project, "tag", "--list") == "v0.1.0"


def test_tag_tags_the_version_commit(project):
    release(project, "patch")
    commit(project, "a.txt")
    r, _ = release(project, "minor")
    assert r.stdout.strip() == "v0.2.0"
    assert git(project, "describe", "--tags") == "v0.2.0"
    assert git(project, "log", "--format=%s", "-1", "v0.2.0") == "Release 0.2.0"


def test_release_notes_list_the_commits_since_the_last_release(project):
    release(project, "patch")
    commit(project, "a.txt")
    git(project, "commit", "-q", "--allow-empty", "-m", "[AI] Add a key (Closes #3)")
    _, notes = release(project, "patch", notes="Breaks: the x key is now y.")
    assert notes.startswith("Breaks: the x key is now y.\n\n")
    assert "- Add a key (Closes #3)\n" in notes
    assert "- add a.txt\n" in notes
    assert "Release" not in notes


def test_a_version_commit_left_untagged_is_released_as_it_is_with_the_fixes_since(project):
    release(project, "patch")
    git(project, "commit", "-q", "--allow-empty", "-m", "[AI] Add a key")
    assert run(project, "bump", "patch").stdout.strip() == "0.1.1"
    # Its tests failed, so no tag; a fix follows, then the release is run again with another part.
    git(project, "commit", "-q", "--allow-empty", "-m", "[AI] Fix the key")
    r, notes = release(project, "minor")
    assert r.stdout.strip() == "v0.1.1"
    assert git(project, "describe", "--tags") == "v0.1.1"
    assert git(project, "log", "--format=%s", "-1") == "[AI] Fix the key"
    assert "- Add a key\n" in notes and "- Fix the key\n" in notes


def test_a_version_commit_left_untagged_is_found_after_a_fix_to_the_version_files(project):
    release(project, "patch")
    run(project, "bump", "minor")
    path = project / "pyproject.toml"
    path.write_text(path.read_text() + 'requires-python = ">=3.9"\n')
    git(project, "commit", "-qam", "[AI] Fix the package")
    r, _ = release(project, "patch")
    assert r.stdout.strip() == "v0.2.0"
    assert git(project, "log", "--format=%s", "-1", "v0.2.0") == "[AI] Fix the package"


def test_release_fails_when_a_version_was_changed_by_hand(project):
    release(project, "patch")
    path = project / "pyproject.toml"
    path.write_text(path.read_text().replace("0.1.0", "0.3.0"))
    git(project, "commit", "-qam", "edit")
    r, _ = release(project, "patch")
    assert r.returncode != 0
    assert "pyproject.toml says 0.3.0" in r.stderr
    assert git(project, "tag", "--list") == "v0.1.0"


def test_release_fails_when_both_versions_were_raised_by_hand(project):
    release(project, "patch")
    for name in ("pyproject.toml", "src/walle/__init__.py"):
        path = project / name
        path.write_text(path.read_text().replace("0.1.0", "0.3.0"))
    git(project, "commit", "-qam", "edit")
    r, _ = release(project, "patch")
    assert r.returncode != 0
    assert "says 0.3.0" in r.stderr
    assert git(project, "tag", "--list") == "v0.1.0"


def test_tag_refuses_a_version_the_files_dont_say(project):
    release(project, "patch")
    r = run(project, "tag", "0.2.0", str(project.parent / "notes.md"))
    assert r.returncode != 0
    assert git(project, "tag", "--list") == "v0.1.0"


def test_release_fails_on_an_unknown_part(project):
    r, _ = release(project, "huge")
    assert r.returncode != 0
    assert git(project, "tag", "--list") == ""


def test_first_release_fails_when_the_versions_disagree(project):
    path = project / "src" / "walle" / "__init__.py"
    path.write_text(path.read_text().replace("0.1.0", "0.2.0"))
    git(project, "commit", "-qam", "edit")
    r, _ = release(project, "patch")
    assert r.returncode != 0
    assert git(project, "tag", "--list") == ""


def test_last_is_the_highest_release_by_number(project):
    for version in ("0.9.0", "0.10.0"):
        git(project, "tag", f"v{version}")
    git(project, "tag", "v1.0.0-rc1")
    assert run(project, "last").stdout.strip() == "v0.10.0"


def test_notes_for_an_existing_tag_cover_only_its_own_commits(project):
    release(project, "patch")
    git(project, "commit", "-q", "--allow-empty", "-m", "[AI] Add a key")
    release(project, "minor")
    git(project, "commit", "-q", "--allow-empty", "-m", "[AI] Something after")
    out = project.parent / "again.md"
    r = run(project, "notes", "v0.2.0", str(out))
    assert r.stdout.strip() == "v0.2.0"
    assert "- Add a key\n" in out.read_text()
    assert "Something after" not in out.read_text()


def test_the_notes_have_the_benchmarks_table_after_the_commits(project):
    release(project, "patch")
    commit(project, "a.txt")
    release(project, "patch")
    out = project.parent / "again.md"
    run(project, "notes", "v0.1.1", str(out), bench="| | 0.1.0 | 0.1.1 |\n")
    assert out.read_text() == "- add a.txt\n\n### Speed\n\n| | 0.1.0 | 0.1.1 |\n"


def test_before_is_the_release_before_a_version_tagged_or_not(project):
    assert run(project, "before", "0.1.0").stdout == "\n"
    for version in ("0.9.0", "0.10.0"):
        git(project, "tag", f"v{version}")
    assert run(project, "before", "0.10.0").stdout.strip() == "v0.9.0"
    assert run(project, "before", "0.10.1").stdout.strip() == "v0.10.0"


def jobs():
    """release.yml's jobs by name, as text: walle has no packages, so no YAML parser."""
    text = (SCRIPT.parent / "workflows" / "release.yml").read_text().split("\njobs:\n")[1]
    parts = re.split(r"^  (\w+):\n", text, flags=re.M)[1:]
    return dict(zip(parts[::2], parts[1::2]))


def test_only_the_version_job_gets_the_key_that_may_push_to_main():
    found = jobs()
    assert set(found) == {"bump", "tests", "bench", "release"}
    assert "ssh-key: ${{ secrets.RELEASE_KEY }}" in found["bump"]
    # The environment only allows main, so a workflow on another branch can't read the key.
    assert re.search(r"^    environment:\n      name: release\n", found["bump"], re.M)
    for name in ("tests", "bench", "release"):
        assert "RELEASE_KEY" not in found[name]
        assert "environment:" not in found[name]
        assert "secrets: inherit" not in found[name]


def test_a_benchmark_that_fails_or_hangs_doesnt_stop_a_release():
    found = jobs()
    assert "    continue-on-error: true\n" in found["bench"]
    assert re.search(r"^    timeout-minutes: \d+\n", found["bench"], re.M)
    assert re.search(r"^        timeout-minutes: \d+\n", found["bench"], re.M)
    # Beside the tests, not after them.
    assert "    needs: bump\n" in found["bench"]
    assert "if: ${{ !cancelled() && needs.bump.result == 'success' && needs.tests.result == 'success' }}" in found["release"]
