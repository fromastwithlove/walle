import pytest

from conftest import commit, git
from walle.common import WalleError
from walle.update import is_clone, update, version


@pytest.fixture
def clone(tmp_path):
    """A clone of walle's layout whose origin has the releases v0.1.0, v0.9.0 and v0.10.0, on v0.1.0."""
    origin, work, clone = tmp_path / "origin.git", tmp_path / "work", tmp_path / "walle"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(work))
    git(work, "checkout", "-qb", "main")
    for tag in ("v0.1.0", "v0.9.0", "v0.10.0"):
        commit(work, "src/walle/__init__.py", f'__version__ = "{tag[1:]}"\n')
        git(work, "tag", "-a", tag, "-m", tag)
    git(work, "push", "-q", "--tags", "origin", "main")
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    git(clone, "checkout", "-q", "v0.1.0")
    return clone, work


def test_update_checks_out_the_newest_release(clone):
    clone, _ = clone
    message, moved = update(clone)
    assert moved
    assert "0.1.0 → 0.10.0" in message
    assert version(clone) == "0.10.0"


def test_update_stays_on_the_newest_release(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "v0.10.0")
    message, moved = update(clone)
    assert not moved
    assert "0.10.0 is the newest" in message


def test_update_fetches_a_release_pushed_since(clone):
    clone, work = clone
    git(clone, "checkout", "-q", "v0.10.0")
    commit(work, "src/walle/__init__.py", '__version__ = "0.11.0"\n')
    git(work, "tag", "-a", "v0.11.0", "-m", "v0.11.0")
    git(work, "push", "-q", "--tags", "origin", "main")
    update(clone)
    assert version(clone) == "0.11.0"


def test_update_leaves_a_branch_alone_and_points_to_git_pull(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "main")
    head = git(clone, "rev-parse", "HEAD")
    message, moved = update(clone)
    assert not moved
    assert "git pull" in message and "checkout v0.10.0" in message
    assert git(clone, "rev-parse", "HEAD") == head


def test_update_refuses_with_local_changes(clone):
    clone, _ = clone
    (clone / "src" / "walle" / "__init__.py").write_text("changed\n")
    with pytest.raises(WalleError, match="local changes"):
        update(clone)
    assert git(clone, "describe", "--tags") == "v0.1.0"


def test_update_refuses_a_clone_between_releases(clone):
    clone, _ = clone
    commit(clone, "notes.txt")
    with pytest.raises(WalleError, match="isn't on a release"):
        update(clone)


def test_update_refuses_an_installed_package(tmp_path):
    package = tmp_path / "site-packages"
    package.mkdir()
    assert not is_clone(package)
    with pytest.raises(WalleError, match="installed package"):
        update(package)


def test_version_counts_the_commits_since_the_release(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "main")
    commit(clone, "notes.txt")
    shown = version(clone)
    assert shown.startswith("0.10.0-1-g")


def test_update_on_a_branch_points_to_a_release_pushed_since(clone):
    clone, work = clone
    git(clone, "checkout", "-q", "main")
    head = git(clone, "rev-parse", "HEAD")
    commit(work, "src/walle/__init__.py", '__version__ = "0.11.0"\n')
    git(work, "tag", "-a", "v0.11.0", "-m", "v0.11.0")
    git(work, "push", "-q", "--tags", "origin", "main")
    message, moved = update(clone)
    assert not moved
    assert "checkout v0.11.0" in message
    assert git(clone, "rev-parse", "HEAD") == head


def test_update_on_a_branch_offline_points_to_the_newest_release_it_has(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "main")
    git(clone, "remote", "set-url", "origin", str(clone.parent / "gone.git"))
    message, moved = update(clone)
    assert not moved
    assert "git pull" in message and "checkout v0.10.0" in message


def test_update_on_a_branch_without_releases_points_to_git_pull(tmp_path):
    clone = tmp_path / "walle"
    clone.mkdir()
    git(clone, "init", "-q", "-b", "main")
    commit(clone, "src/walle/__init__.py")
    message, moved = update(clone)
    assert not moved
    assert "git pull" in message and "follow releases" not in message


def test_update_says_when_it_cant_fetch(clone):
    clone, _ = clone
    git(clone, "remote", "set-url", "origin", str(clone.parent / "gone.git"))
    with pytest.raises(WalleError, match="couldn't fetch"):
        update(clone)


def test_update_follows_a_release_tag_moved_upstream(clone):
    clone, work = clone
    commit(work, "fix.txt")
    git(work, "tag", "-f", "-a", "v0.10.0", "-m", "v0.10.0")
    git(work, "push", "-q", "--force", "origin", "main", "v0.10.0")
    update(clone)
    assert git(clone, "rev-parse", "HEAD") == git(work, "rev-parse", "HEAD")


def test_update_says_when_there_is_no_release_yet(tmp_path):
    origin, clone = tmp_path / "origin.git", tmp_path / "walle"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    commit(clone, "src/walle/__init__.py")
    git(clone, "push", "-q", "origin", "HEAD:main")
    git(clone, "checkout", "-q", "--detach")
    with pytest.raises(WalleError, match="no release yet"):
        update(clone)


def asked(answer):
    questions = []

    def ask(question):
        questions.append(question)
        return answer
    return ask, questions


def test_update_on_a_fresh_clone_switches_to_the_newest_release_when_told_to(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "main")
    ask, questions = asked(True)
    message, moved = update(clone, ask)
    assert moved
    assert len(questions) == 1 and "v0.10.0" in questions[0]
    assert version(clone) == "0.10.0"
    assert "→ 0.10.0" in message and "checkout main" in message


def test_update_on_a_fresh_clone_stays_on_the_branch_when_told_not_to(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "main")
    head = git(clone, "rev-parse", "HEAD")
    ask, questions = asked(False)
    message, moved = update(clone, ask)
    assert not moved and questions
    assert "git pull" in message
    assert git(clone, "rev-parse", "HEAD") == head


def test_update_on_a_branch_with_local_changes_doesnt_ask(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "main")
    (clone / "src" / "walle" / "__init__.py").write_text("changed\n")
    ask, questions = asked(True)
    message, moved = update(clone, ask)
    assert not moved and not questions
    assert "git pull" in message and "checkout v0.10.0" in message


def test_update_on_a_branch_with_commits_not_on_origin_doesnt_ask(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "main")
    commit(clone, "notes.txt")
    head = git(clone, "rev-parse", "HEAD")
    ask, questions = asked(True)
    message, moved = update(clone, ask)
    assert not moved and not questions
    assert git(clone, "rev-parse", "HEAD") == head


def test_update_on_a_branch_without_releases_doesnt_ask(tmp_path):
    clone = tmp_path / "walle"
    clone.mkdir()
    git(clone, "init", "-q", "-b", "main")
    commit(clone, "src/walle/__init__.py")
    ask, questions = asked(True)
    message, moved = update(clone, ask)
    assert not moved and not questions


def test_update_ignores_a_higher_local_only_tag(clone):
    clone, _ = clone
    git(clone, "checkout", "-q", "-b", "local-only")
    commit(clone, "notes.txt")
    git(clone, "tag", "-a", "v9.0.0", "-m", "v9.0.0")
    git(clone, "checkout", "-q", "v0.1.0")
    message, moved = update(clone)
    assert moved
    assert "0.1.0 → 0.10.0" in message
    assert version(clone) == "0.10.0"
    assert git(clone, "tag", "--list", "v9.0.0") == "v9.0.0"


def test_update_ignores_a_tag_removed_on_origin(clone):
    clone, work = clone
    git(work, "push", "-q", "origin", ":refs/tags/v0.10.0")
    message, moved = update(clone)
    assert moved
    assert "0.1.0 → 0.9.0" in message
    assert version(clone) == "0.9.0"


def test_update_orders_origin_tags_numerically(clone):
    clone, work = clone
    git(clone, "checkout", "-q", "v0.9.0")
    commit(work, "src/walle/__init__.py", '__version__ = "0.11.0"\n')
    git(work, "tag", "-a", "v0.11.0", "-m", "v0.11.0")
    git(work, "push", "-q", "--tags", "origin", "main")
    message, moved = update(clone)
    assert moved
    assert "0.9.0 → 0.11.0" in message
    assert version(clone) == "0.11.0"
