import pytest

from walle import cli


def test_new_and_clean_make_and_remove_a_worktree(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    monkeypatch.setattr(cli, "all_sessions", lambda: [])
    wt = repo / ".worktrees" / "APP-123"
    cli.cmd_new(["APP-123", "Fix", "login", "crash"], no_start=True)
    assert wt.is_dir() and "feature/APP-123-fix-login-crash" in capsys.readouterr().out
    cli.cmd_clean("APP-123", yes=True)
    assert not wt.exists() and "Removed APP-123" in capsys.readouterr().out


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
