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
