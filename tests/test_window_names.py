"""Titles and folders with characters tmux reads as its own, on throwaway tmux servers."""

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import pytest

from walle import workspace

VERSION = re.search(r"(\d+)\.(\d+)", subprocess.run(["tmux", "-V"], capture_output=True, text=True).stdout
                    if shutil.which("tmux") else "")
pytestmark = pytest.mark.skipif(not VERSION or (int(VERSION[1]), int(VERSION[2])) < (3, 3), reason="needs tmux 3.3")

# title: the window's name
TITLES = {
    "Fix login crash": "Fix login crash",
    "Rename foo;": "Rename foo;",
    "Why does this loop stop after; the first": "Why does this loop stop after;",
    r"Escape a\;": r"Escape a\;",
    "- fix the login": "- fix the login",
    "Explain #S here": "Explain #S here",
    "Read #{name} twice": "Read #{name} twice",
    "Run #(date) now": "Run #(date) now",
    "Fix #[derive(Debug)]": "Fix #[derive(Debug)]",
    "Merge a ## b": "Merge a ## b",
    "Port it to C#": "Port it to C#",
    r"Use a\b path": r"Use a\b path",
    "Set $HOME first": "Set $HOME first",
    "Set ${HOME} first": "Set ${HOME} first",
    "Fix\tthe tab": "Fix the tab",
}
FOLDERS = ["app", "x#S", "C#", "a ## b", "h#[i]", "a#{b}c", "semi;", r"back\s"]


class Server:
    """The `walle` tmux server in a folder of its own, with the list's pane and a `claude` that notes where it starts."""

    def __init__(self, folder, monkeypatch):
        self.folder, self.calls = folder, []
        (folder / "tmux.conf").write_text("set -g default-shell /bin/sh\n")
        (folder / "bin").mkdir()
        claude = folder / "bin" / "claude"
        claude.write_text(f"#!/bin/sh\npwd > '{folder}/started'\nexec sleep 600\n")
        claude.chmod(0o755)
        monkeypatch.setenv("PATH", f"{folder}/bin:{os.environ['PATH']}")
        monkeypatch.setenv("TMUX_TMPDIR", str(folder))
        monkeypatch.setattr(workspace, "TMUX_CONF", folder / "tmux.conf")
        monkeypatch.delenv("TMUX", raising=False)
        run = workspace.tmux
        monkeypatch.setattr(workspace, "tmux", lambda *args: self.calls.append(args[0]) or run(*args))
        self.tmux = lambda *args: run(*args).stdout.rstrip("\n")
        self.list = self.tmux("new-session", "-d", "-P", "-F", "#{pane_id}", "-s", "walle", "-n", "walle",
                              "-x", "160", "-y", "45", "sleep 600")
        assert self.list
        self.tmux("set-option", "-p", "-t", self.list, "@agents_role", "sidebar")
        monkeypatch.setenv("TMUX", f"{folder}/tmux-{os.getuid()}/walle,1,0")
        monkeypatch.setenv("TMUX_PANE", self.list)

    def window(self, ref):
        """A window with the session ref in it."""
        pane = self.tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-n", "claude", "sleep 600")
        self.tmux("set-option", "-p", "-t", pane, "@agent_session", ref)
        return pane

    def name(self, pane):
        # As the status bar draws it; up to 3.4, tmux prints $name as \$name.
        return self.tmux("display-message", "-p", "-t", pane, r"#{s/\\(.)/\1/:window_name}").replace(r"\$", "$")

    def opened(self):
        """The folder the opened session's Claude started in."""
        started, end = self.folder / "started", time.time() + 5
        while time.time() < end:
            if started.exists() and started.read_text():
                return started.read_text().rstrip("\n")
            time.sleep(0.02)
        return None


@pytest.fixture
def server(monkeypatch):
    # Not tmp_path: a socket's path has to stay short.
    folder = Path(tempfile.mkdtemp(prefix="walle-", dir="/tmp")).resolve()
    server = Server(folder, monkeypatch)
    yield server
    server.tmux("kill-server")
    shutil.rmtree(folder)


def session(title, cwd, **extra):
    return {"id": "a", "ref": "claude:a", "title": title, "cwd": str(cwd), "project": "app", "isLive": False, **extra}


@pytest.mark.parametrize("title, name", TITLES.items(), ids=TITLES)
def test_a_window_is_named_after_its_session_once(server, title, name):
    pane = server.window("claude:a")
    workspace.sync_window_names([session(title, server.folder)])
    assert server.name(pane) == name
    assert [shown for _, shown in workspace.workspace_panes()] == [name]
    server.calls.clear()
    workspace.sync_window_names([session(title, server.folder)])
    assert server.calls == ["list-panes"]


@pytest.mark.parametrize("title, name", TITLES.items(), ids=TITLES)
def test_a_session_opens_whatever_its_title(server, title, name):
    assert workspace.tmux_open(session(title, server.folder)) == ""
    assert server.opened() == str(server.folder)
    # Its pane joins the list's window, so the name shows once another session takes its place there.
    assert workspace.tmux_open(session(title, server.folder, id="b", ref="claude:b")) == ""
    assert name in [server.name(window) for window in server.tmux("list-windows", "-F", "#{window_id}").splitlines()]


@pytest.mark.parametrize("folder", FOLDERS)
def test_claude_starts_in_a_folder_whatever_its_name(server, folder):
    cwd = server.folder / folder
    cwd.mkdir()
    assert workspace.tmux_open(None, new=True, cwd=str(cwd), label="Fix login crash") == ""
    assert server.opened() == str(cwd)


@pytest.mark.parametrize("folder", FOLDERS)
def test_a_shell_starts_in_a_folder_whatever_its_name(server, folder):
    cwd = server.folder / folder
    cwd.mkdir()
    server.window("claude:a")
    assert workspace.tmux_open(session("Fix login crash", cwd), shell=True) == ""
    assert str(cwd) in server.tmux("list-panes", "-a", "-F", "#{pane_start_path}").splitlines()


@pytest.mark.parametrize("folder", FOLDERS)
def test_walle_starts_in_a_folder_whatever_its_name(server, monkeypatch, folder):
    cwd = server.folder / folder
    cwd.mkdir()
    server.tmux("kill-server")
    monkeypatch.setenv("WALLE_START", str(cwd))
    monkeypatch.setattr(workspace, "check_tools", lambda: None)
    monkeypatch.setattr(workspace, "ensure_sidebar", lambda window: None)
    monkeypatch.setattr(workspace.os, "execvpe", lambda *args: None)
    workspace.cmd_tmux()
    assert server.tmux("list-panes", "-a", "-F", "#{pane_start_path}") == str(cwd)


@pytest.mark.parametrize("folder", FOLDERS)
def test_the_worktree_form_opens_in_a_folder_whatever_its_name(server, monkeypatch, folder):
    root, argv = str(server.folder / folder), []
    with monkeypatch.context() as m:
        m.setattr(workspace, "tmux", lambda *args: subprocess.CompletedProcess(args, 0, "160 45", ""))
        m.setattr(workspace.subprocess, "Popen", lambda args, **kwargs: argv.extend(args))
        workspace.open_popup(root, folder, "result")
    # A popup needs a terminal, so tmux only expands what it would get.
    expand = lambda flag: server.tmux("display-message", "-p", argv[argv.index(flag) + 1])  # noqa: E731
    assert expand("-d") == root
    # The title is drawn after that, where ## stands for #.
    assert expand("-T").endswith(f"in {folder.replace('#', '##')} ")


@pytest.mark.parametrize("current", [False, True], ids=["other window", "window in sight"])
@pytest.mark.parametrize("title", ["Fix #[derive(Debug)] x", "Merge a ## b", r"Use a\b path"])
def test_the_status_bar_shows_the_title_as_it_is(e2e, title, current):
    assert e2e("start").returncode == 0
    # Without the list, which would name the window after what runs in it.
    assert e2e("wait", "No sessions.").returncode == 0
    e2e("tmux", "kill-pane", "-t", "=walle:.{left}")
    name = title.replace("#", "#{a:35}")
    pane = e2e("tmux", "new-window", *([] if current else ["-d"]), "-P", "-F", "#{pane_id}", "exec cat").stdout.strip()
    e2e("tmux", "rename-window", "-t", pane, "--", name)
    shown = e2e("wait", title)
    assert shown.returncode == 0, shown.stderr
