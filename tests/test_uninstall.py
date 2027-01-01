import os
import shutil
import subprocess
from pathlib import Path

import pytest

from conftest import commit, git
from walle import sessions, uninstall
from walle.worktrees import add_exclude


@pytest.fixture(autouse=True)
def machine(monkeypatch, tmp_path):
    """No workspace, no keychain item, and a Trash that records instead of touching Finder's."""
    trashed, killed = [], []
    monkeypatch.setattr(uninstall, "workspace_panes", lambda: None)
    monkeypatch.setattr(uninstall, "has_key", lambda: False)
    monkeypatch.setattr(uninstall, "to_trash", lambda path: trashed.append(Path(path)))
    monkeypatch.setattr(uninstall, "tmux", lambda *args: killed.append(args) or subprocess.CompletedProcess(args, 0, "", ""))
    monkeypatch.setattr(uninstall, "CACHE", tmp_path / "cache" / "walle")
    monkeypatch.setattr(uninstall, "CONFIG", tmp_path / "config" / "walle")
    monkeypatch.setattr(uninstall, "STATE", tmp_path / "state" / "walle")
    return {"trashed": trashed, "killed": killed}


@pytest.fixture
def clone(tmp_path):
    """A clone of walle's layout whose origin has its one commit."""
    origin, clone = tmp_path / "origin.git", tmp_path / "walle"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    git(clone, "checkout", "-qb", "main")
    commit(clone, "src/walle/__init__.py", '__version__ = "0.1.0"\n')
    commit(clone, "walle", "#!/bin/sh\n")
    git(clone, "push", "-q", "-u", "origin", "main")
    return clone


def test_a_machine_without_walle_leftovers_lists_nothing(tmp_path):
    p = uninstall.plan(repos=[], clone=tmp_path / "not-a-clone")
    assert uninstall.describe(p) == []
    assert p["package"]


def test_the_workspace_stops_first_and_the_clone_goes_last(monkeypatch, machine, clone, tmp_path):
    monkeypatch.setattr(uninstall, "workspace_panes", lambda: [("working", "APP-1")])
    uninstall.CACHE.mkdir(parents=True)
    p = uninstall.plan(repos=[], clone=clone)
    assert "1 pane(s), 1 of them working" in uninstall.describe(p)[0][1]
    done, failed = uninstall.remove(p)
    assert not failed
    assert done[0] == "stopped the workspace" and machine["killed"] == [("kill-server",)]
    assert machine["trashed"] == [uninstall.CACHE, clone.resolve()]


def test_the_logs_are_listed_and_go_to_the_trash_with_the_cache(machine, tmp_path):
    uninstall.CACHE.mkdir(parents=True)
    uninstall.STATE.mkdir(parents=True)
    p = uninstall.plan(repos=[], clone=tmp_path / "not-a-clone")
    assert ("logs", f"{uninstall.STATE} to the Trash") in uninstall.describe(p)
    done, failed = uninstall.remove(p)
    assert not failed
    assert machine["trashed"] == [uninstall.CACHE, uninstall.STATE]


def test_git_config_and_exclude_lines_go_and_the_values_are_shown(repo):
    git(repo, "config", "walle.linearTeam", "APP")
    git(repo, "config", "walle.ticketPrompt", "Read {ticket}\nthen wait")
    add_exclude(repo, "*.log")
    add_exclude(repo, "/.worktrees/")
    add_exclude(repo, "/vendor/bundle")
    p = uninstall.plan(repos=[str(repo)], clone=repo / "nowhere")
    details = [d for _, d in uninstall.describe(p)]
    assert any("walle.linearteam APP" in d for d in details)
    assert any("walle.ticketprompt 'Read {ticket}\nthen wait'" in d for d in details)
    assert any(d.endswith("/.worktrees/ /vendor/bundle") for d in details)
    done, failed = uninstall.remove(p)
    assert not failed
    assert uninstall.walle_config(repo, "--local") == []
    assert "[walle]" not in (repo / ".git" / "config").read_text()
    assert (repo / ".git" / "info" / "exclude").read_text().splitlines()[-1] == "*.log"
    assert "/.worktrees/" not in (repo / ".git" / "info" / "exclude").read_text()


def test_an_exclude_line_goes_while_worktrees_are_left_and_the_list_says_so(repo):
    add_exclude(repo, "/.worktrees/")
    (repo / ".worktrees" / "APP-1").mkdir(parents=True)
    p = uninstall.plan(repos=[str(repo)], clone=repo / "nowhere")
    assert "its 1 worktree(s) then show in git status" in uninstall.describe(p)[0][1]
    uninstall.remove(p)
    assert "/.worktrees/" not in (repo / ".git" / "info" / "exclude").read_text()
    assert (repo / ".worktrees" / "APP-1").is_dir()


def test_the_global_git_config_goes_too(monkeypatch, tmp_path):
    config = tmp_path / "gitconfig"
    config.write_text("[user]\n\tname = t\n[walle]\n\tbranchTypes = feature bugfix\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    p = uninstall.plan(repos=[], clone=tmp_path / "nowhere")
    assert p["global"] == [("walle.branchtypes", "feature bugfix")]
    uninstall.remove(p)
    assert config.read_text().strip() == "[user]\n\tname = t"


def test_only_links_on_path_to_this_clone_go(monkeypatch, machine, clone, tmp_path):
    mine, other, plain, off_path = (tmp_path / d for d in ("bin", "other", "plain", "off"))
    for d in (mine, other, plain, off_path):
        d.mkdir()
    (mine / "walle").symlink_to(clone / "walle")
    (other / "walle").symlink_to(tmp_path / "elsewhere" / "walle")
    (plain / "walle").write_text("#!/bin/sh\n")
    (off_path / "walle").symlink_to(clone / "walle")
    monkeypatch.setenv("PATH", os.pathsep.join([*map(str, (mine, other, plain, mine)), os.environ["PATH"]]))
    p = uninstall.plan(repos=[], clone=clone)
    assert p["links"] == [mine / "walle"]
    uninstall.remove(p)
    assert not (mine / "walle").is_symlink()
    assert (other / "walle").is_symlink() and (plain / "walle").exists() and (off_path / "walle").is_symlink()


def test_without_a_link_there_is_no_link_row(clone):
    rows = uninstall.describe(uninstall.plan(repos=[], clone=clone))
    assert [what for what, _ in rows] == ["clone"]


def test_the_clone_row_names_the_work_that_goes_with_it(clone):
    commit(clone, "notes.txt")
    (clone / "walle").write_text("changed\n")
    git(clone, "worktree", "add", "-q", "-b", "try", str(clone / ".worktrees" / "try"))
    p = uninstall.plan(repos=[], clone=clone)
    assert p["clone_notes"] == ["1 commit(s) on no remote", "local changes", "1 worktree(s)"]


def test_from_a_worktree_of_the_clone_the_whole_clone_goes(clone):
    git(clone, "worktree", "add", "-q", "-b", "try", str(clone / ".worktrees" / "try"))
    assert uninstall.plan(repos=[], clone=clone / ".worktrees" / "try")["clone"] == clone.resolve()


def test_the_repos_inside_the_clone_are_left_to_the_clone(clone):
    git(clone, "config", "walle.linearTeam", "APP")
    assert uninstall.plan(repos=[str(clone)], clone=clone)["repos"] == []


def test_one_failure_doesnt_stop_the_rest(monkeypatch, machine, tmp_path):
    def trash(path):
        if path == uninstall.CONFIG:
            raise uninstall.WalleError("in use")
        machine["trashed"].append(path)
    monkeypatch.setattr(uninstall, "to_trash", trash)
    uninstall.CONFIG.mkdir(parents=True)
    uninstall.CACHE.mkdir(parents=True)
    done, failed = uninstall.remove(uninstall.plan(repos=[], clone=tmp_path / "nowhere"))
    assert failed == [f"{uninstall.short(uninstall.CONFIG)} to the Trash: in use"]
    assert machine["trashed"] == [uninstall.CACHE]


@pytest.mark.parametrize("command", [None, "gio trash"])
def test_finder_is_named_only_for_its_own_trash(monkeypatch, capsys, tmp_path, command):
    if command:
        monkeypatch.setenv("WALLE_TRASH", command)
    uninstall.CACHE.mkdir(parents=True)
    plan = uninstall.plan(repos=[], clone=tmp_path / "nowhere")
    monkeypatch.setattr(uninstall, "plan", lambda: plan)
    monkeypatch.setattr(uninstall, "in_tmux", lambda: False)
    uninstall.cmd_uninstall(yes=True)
    assert ("Finder" in capsys.readouterr().out) == (command is None)


def test_a_package_says_how_to_remove_walle_itself():
    assert "brew uninstall walle" in uninstall.package_note(Path("/opt/homebrew/Cellar/walle/0.3.0/libexec/walle/uninstall.py"))
    assert "the way you installed it" in uninstall.package_note(Path("/usr/lib/python3/site-packages/walle/uninstall.py"))


def test_settings_left_in_the_shell_are_named(monkeypatch, tmp_path):
    monkeypatch.setenv("WALLE_THEME", "dark")
    monkeypatch.setenv("WALLE_BIN", "/x/walle")
    monkeypatch.delenv("WALLE_DERIVED_DATA_ROOT")
    assert uninstall.plan(repos=[], clone=tmp_path / "nowhere")["env"] == ["WALLE_THEME"]


def test_it_refuses_inside_the_workspace(monkeypatch):
    monkeypatch.setattr(uninstall, "in_tmux", lambda: True)
    with pytest.raises(SystemExit, match="outside walle"):
        uninstall.cmd_uninstall(yes=True)


def test_reading_the_sessions_leaves_no_cache_it_just_wrote(monkeypatch, tmp_path):
    monkeypatch.setattr(uninstall, "CACHE", sessions.CACHE.parent)
    shutil.rmtree(uninstall.CACHE, ignore_errors=True)
    p = uninstall.plan(clone=tmp_path / "nowhere")
    assert p["cache"] is None and not uninstall.CACHE.exists()


def test_without_tmux_there_is_no_workspace_to_stop(monkeypatch, tmp_path):
    def missing():
        raise FileNotFoundError("tmux")
    monkeypatch.setattr(uninstall, "workspace_panes", missing)
    assert uninstall.plan(repos=[], clone=tmp_path / "nowhere")["panes"] is None


def test_the_exclude_file_keeps_bytes_that_arent_utf8(repo):
    exclude = repo / ".git" / "info" / "exclude"
    exclude.write_bytes(b"caf\xe9.log\r\n/.worktrees/\r\nbuild/")
    p = uninstall.plan(repos=[str(repo)], clone=repo / "nowhere")
    assert p["repos"][0]["lines"] == ["/.worktrees/"]
    uninstall.remove(p)
    assert exclude.read_bytes() == b"caf\xe9.log\r\nbuild/"


def run_uninstall(monkeypatch, capsys, clone, cwd):
    plan = uninstall.plan
    monkeypatch.setattr(uninstall, "plan", lambda: plan(repos=[], clone=clone))
    monkeypatch.setattr(uninstall, "in_tmux", lambda: False)
    monkeypatch.setenv("PWD", str(cwd))
    uninstall.cmd_uninstall(yes=True)
    monkeypatch.setattr(uninstall, "plan", plan)
    return capsys.readouterr().out


def test_the_hint_to_leave_the_clone_shows_only_once_it_is_gone(monkeypatch, capsys, clone):
    assert "still in the removed folder" not in run_uninstall(monkeypatch, capsys, clone, clone / "src")
    monkeypatch.setattr(uninstall, "to_trash", lambda path: shutil.rmtree(path))
    assert "still in the removed folder" in run_uninstall(monkeypatch, capsys, clone, clone / "src")
