import pytest

from conftest import commit, git
from walle import cli


def test_new_and_clean_make_and_remove_a_worktree(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    monkeypatch.setattr(cli, "all_sessions", lambda: [])
    wt = repo / ".worktrees" / "APP-123"
    cli.cmd_new(["APP-123", "Fix", "login", "crash"], no_start=True)
    assert wt.is_dir() and "feature/APP-123-fix-login-crash" in capsys.readouterr().out
    cli.cmd_clean("APP-123", yes=True)
    assert not wt.exists() and "Removed APP-123" in capsys.readouterr().out


@pytest.fixture(params=["name", "path"])
def clean(request, repo, monkeypatch, capsys):
    """walle clean on .worktrees/APP-123, by its name in the repo or by its path from outside; what it said."""
    monkeypatch.setattr(cli, "all_sessions", lambda: [])
    monkeypatch.chdir(repo if request.param == "name" else repo.parent)

    def run(yes, answer=lambda: "y"):
        monkeypatch.setattr("builtins.input", lambda question: answer())
        capsys.readouterr()
        try:
            cli.cmd_clean("APP-123" if request.param == "name" else "app/.worktrees/APP-123", yes)
        except SystemExit as e:
            return capsys.readouterr().out + str(e)
        return capsys.readouterr().out
    return run


@pytest.mark.parametrize("yes", [True, False])
def test_clean_keeps_an_unmerged_branch_a_tag_shares_its_name_with(repo, clean, yes):
    wt = repo / ".worktrees" / "APP-123"
    git(repo, "worktree", "add", "-q", "-b", "v1", str(wt))
    commit(wt, "work.txt")
    git(repo, "tag", "v1", "main")
    said = clean(yes)
    assert "branch kept (not merged)?" in said and "Removed APP-123, branch v1 kept." in said
    assert git(repo, "for-each-ref", "refs/heads/v1") and not wt.exists()


@pytest.mark.parametrize("yes", [True, False])
def test_clean_keeps_a_detached_worktree_with_a_commit_no_branch_has(repo, clean, yes):
    wt = repo / ".worktrees" / "APP-123"
    git(repo, "worktree", "add", "-q", "--detach", str(wt))
    commit(wt, "work.txt")
    assert clean(yes) == "walle: APP-123 has a commit that no branch has; make one there first: git branch NAME"
    assert (wt / "work.txt").exists()


def test_clean_keeps_a_detached_worktree_that_gets_a_commit_while_it_asks(repo, clean):
    wt = repo / ".worktrees" / "APP-123"
    git(repo, "worktree", "add", "-q", "--detach", str(wt))
    said = clean(False, lambda: commit(wt, "work.txt") or "y")
    assert said.splitlines()[-1] == "walle: APP-123 has a commit that no branch has; make one there first: git branch NAME"
    assert (wt / "work.txt").exists()


@pytest.mark.parametrize("yes", [True, False])
def test_clean_keeps_a_worktree_in_the_middle_of_a_rebase(repo, clean, monkeypatch, yes):
    wt = repo / ".worktrees" / "APP-123"
    git(repo, "worktree", "add", "-q", "--detach", str(wt))
    commit(wt, "work.txt")
    monkeypatch.setenv("GIT_SEQUENCE_EDITOR", "echo break >")
    git(wt, "rebase", "-q", "-i", "HEAD~")
    assert clean(yes) == "walle: APP-123 is in the middle of a rebase; finish or abort it first."
    assert wt.exists()


def test_the_list_opens_what_you_pick(monkeypatch):
    started = []
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    monkeypatch.setattr("walle.tui.tui", lambda: ("new", {"cwd": "/tmp/my-app"}))
    monkeypatch.setattr(cli, "start_claude", lambda *args: started.append(args))
    cli.interactive()
    assert started == [("/tmp/my-app", None, None)]


@pytest.mark.parametrize("live, said", [
    (False, "2 session(s) would be trashed. Add --yes"),
    (True, "1 session(s) would be trashed. 1 running or may run, kept. Add --yes"),
    (None, "1 session(s) would be trashed. 1 running or may run, kept. Add --yes"),
])
def test_prune_shows_only_what_it_would_trash(monkeypatch, capsys, live, said):
    monkeypatch.setattr(cli, "all_sessions", lambda project: [
        {"ref": f"claude:{title}", "title": title, "project": "my-app", "folder": "/work/my-app", "cwd": "/work/my-app", "startedAt": 0, "lastActivity": 0,
         "sizeBytes": 0, "messageCount": 0, "status": None, "isLive": runs, "isCurrent": False}
        for title, runs in (("Ant", False), ("Bee", live))])
    monkeypatch.setattr("sys.argv", ["walle", "prune", "--empty"])
    cli.main()
    out = capsys.readouterr().out
    assert said in out and "Ant" in out and ("Bee" in out) == (live is False)
