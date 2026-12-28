import io
import json
import os
import subprocess
import sys

import pytest

from walle import sessions, workspace


@pytest.fixture
def fake_tmux(monkeypatch):
    """tmux answering list-panes, list-windows and display-message from `state`, and recording every other command;
    `then` holds what each of those changes in the state."""
    state = {"panes": [], "windows": [], "shown": "", "then": []}
    calls = []

    def tmux(*args):
        if args[0] == "display-message":
            out = state["shown"]
        elif args[0] == "list-panes":
            out = "\n".join("\t".join(map(str, p)) for p in state["panes"])
        elif args[0] == "list-windows":
            out = "\n".join("\t".join(map(str, w)) for w in state["windows"])
        else:
            calls.append(args)
            out = ""
            if state["then"]:
                state.update(state["then"].pop(0))
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(workspace, "tmux", tmux)
    return state, calls


# pane: id, window, pid, width, session, role, height · window: id, clients that show it, width, height, window-size, zoomed
LIST = ("%1", "@1", "1", 36, "", "sidebar", 50)
BESIDE = ("%2", "@1", "2", 128, "claude:a", "", 50)


def test_hidden_windows_get_the_size_beside_the_list(fake_tmux):
    state, calls = fake_tmux
    state["panes"] = [LIST, BESIDE, ("%3", "@2", "3", 165, "claude:b", "", 50), ("%4", "@3", "4", 128, "claude:c", "", 50)]
    state["windows"] = [("@1", 1, 165, 50, "latest", 0), ("@2", 0, 165, 50, "latest", 0),
                        ("@3", 0, 128, 50, "manual", 0)]
    workspace.size_hidden_windows(workspace.tmux_panes())
    assert calls == [("resize-window", "-t", "@2", "-x", "128", "-y", "50")]


def test_the_window_in_sight_follows_the_terminal_again(fake_tmux):
    state, calls = fake_tmux
    state["panes"] = [LIST, BESIDE, ("%3", "@2", "3", 128, "claude:b", "", 50)]
    state["windows"] = [("@1", 0, 165, 50, "latest", 0), ("@2", 1, 128, 50, "manual", 0)]
    workspace.size_hidden_windows(workspace.tmux_panes())
    assert calls == [("set-option", "-w", "-u", "-t", "@2", "window-size")]


@pytest.mark.parametrize("panes, zoomed", [([LIST, BESIDE], 1), ([BESIDE], 0)], ids=["zoomed", "list hidden"])
def test_hidden_windows_keep_their_size_while_zoomed_or_without_the_list(fake_tmux, panes, zoomed):
    state, calls = fake_tmux
    state["panes"] = [*panes, ("%3", "@2", "3", 100, "claude:b", "", 50)]
    state["windows"] = [("@1", 1, 165, 50, "latest", zoomed), ("@2", 0, 100, 50, "manual", 0)]
    workspace.size_hidden_windows(workspace.tmux_panes())
    assert calls == []


def test_hidden_windows_get_their_size_in_one_tmux_call(fake_tmux):
    state, calls = fake_tmux
    state["panes"] = [LIST, BESIDE]
    state["windows"] = [("@1", 1, 165, 50, "latest", 0), ("@2", 0, 165, 50, "latest", 0),
                        ("@3", 0, 100, 50, "manual", 0)]
    workspace.size_hidden_windows(workspace.tmux_panes())
    assert calls == [("resize-window", "-t", "@2", "-x", "128", "-y", "50", ";",
                      "resize-window", "-t", "@3", "-x", "128", "-y", "50")]


def test_a_fit_looks_again_when_the_terminal_changed_meanwhile(fake_tmux):
    state, calls = fake_tmux
    windows = lambda width: [("@1", 1, 165, 50, "latest", 0), ("@2", 0, width, 50, "manual", 0)]  # noqa: E731
    state.update({"shown": "165", "panes": [LIST, BESIDE], "windows": windows(100)})
    wider = ("%2", "@1", "2", 140, "claude:a", "", 50)
    state["then"] = [{"panes": [LIST, wider], "windows": windows(128)}, {"windows": windows(140)}]
    workspace.cmd_fit()
    assert calls == [("resize-window", "-t", "@2", "-x", width, "-y", "50") for width in ("128", "140")]


def test_a_fit_ends_when_tmux_cannot_give_the_size(fake_tmux):
    state, calls = fake_tmux
    # Too narrow for the list's 36 columns, and a window whose panes don't fit in the size beside it.
    state.update({"shown": "30", "panes": [("%1", "@1", "1", 28, "", "sidebar", 50), ("%2", "@1", "2", 1, "", "", 50)],
                  "windows": [("@1", 1, 30, 50, "latest", 0), ("@2", 0, 5, 50, "manual", 0)]})
    workspace.cmd_fit()
    assert set(calls) == {("resize-pane", "-t", "%1", "-x", "36"), ("resize-window", "-t", "@2", "-x", "1", "-y", "50")}


def status_input(tmp_path, **extra):
    return json.dumps({"cwd": str(tmp_path), "workspace": {"project_dir": str(tmp_path)}, **extra})


@pytest.fixture
def statusline(fake_tmux, tmp_path, monkeypatch):
    """cmd_statusline in walle's tmux, with your settings in tmp_path/home and the project in tmp_path."""
    monkeypatch.setattr(workspace, "in_tmux", lambda: True)
    monkeypatch.setattr(workspace, "CLAUDE", tmp_path / "home")

    def run(text):
        monkeypatch.setattr("sys.stdin", io.StringIO(text))
        workspace.cmd_statusline()
    return run


def settings(folder, command):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": command}}))


def test_statusline_puts_the_plan_usage_on_tmux_options(statusline, fake_tmux, tmp_path):
    _, calls = fake_tmux
    statusline(status_input(tmp_path, rate_limits={"five_hour": {"used_percentage": 41.6, "resets_at": 1800000000},
                                                   "seven_day": {"used_percentage": 18, "resets_at": 1800500000}}))
    assert calls == [("set", "-g", "@walle_usage_5h", "42", ";", "set", "-g", "@walle_usage_5h_reset", "1800000000", ";",
                      "set", "-g", "@walle_usage_7d", "18", ";", "set", "-g", "@walle_usage_7d_reset", "1800500000")]


FIVE_HOURS = {"five_hour": {"used_percentage": 40, "resets_at": 1800000000}}


@pytest.mark.parametrize("shown, written", [
    ("55\t1800000000", False), ("30\t1800000030", True), ("90\t1799982000", True), ("10\t1800018000", False),
], ids=["lower in the same window", "higher in the same window", "a later window", "an older window"])
def test_statusline_keeps_newer_usage_from_another_claude(statusline, fake_tmux, tmp_path, shown, written):
    state, calls = fake_tmux
    state["shown"] = shown + "\n"
    statusline(status_input(tmp_path, rate_limits=FIVE_HOURS))
    assert bool(calls) == written


@pytest.mark.parametrize("limits", [None, {}, {"five_hour": {"used_percentage": 10}}, "nonsense"],
                         ids=["no plan limits", "empty", "no reset time", "not an object"])
def test_statusline_leaves_the_usage_alone_without_limits(statusline, fake_tmux, tmp_path, limits):
    _, calls = fake_tmux
    statusline(status_input(tmp_path, **({"rate_limits": limits} if limits is not None else {})))
    assert calls == []


def test_statusline_runs_your_own_status_line_with_claudes_input(statusline, tmp_path, capfd):
    settings(tmp_path / "home", "printf 'mine: '; cat")
    text = status_input(tmp_path)
    statusline(text)
    assert capfd.readouterr().out == "mine: " + text


def test_statusline_takes_the_projects_status_line_over_yours(statusline, tmp_path, capfd):
    settings(tmp_path / "home", "echo yours")
    settings(tmp_path / ".claude", "echo project")
    statusline(status_input(tmp_path))
    assert capfd.readouterr().out == "project\n"


def test_statusline_prints_nothing_without_a_status_line_of_yours(statusline, tmp_path, capfd, monkeypatch):
    monkeypatch.chdir(tmp_path)
    statusline("not json")
    assert capfd.readouterr().out == ""


def test_statusline_loads_only_what_it_uses(tmp_path):
    code = ("import sys; sys.argv = ['walle', '_statusline']; from walle.cli import main; main(); "
            "print(*sorted({'argparse', 'curses', 'urllib.request', 'walle.issues', 'walle.tui', 'walle.worktrees'} & set(sys.modules)))")
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    r = subprocess.run([sys.executable, "-c", code], input=status_input(tmp_path), env=env, capture_output=True, text=True, timeout=30)
    assert (r.returncode, r.stdout.strip(), r.stderr) == (0, "", "")


@pytest.fixture
def context(tmp_path, monkeypatch):
    path = tmp_path / "cache" / "context.json"
    monkeypatch.setattr(sessions, "CONTEXT", path)
    return path


def claude_context(tmp_path, sid, tokens, percent, model="claude-opus-5-5"):
    return status_input(tmp_path, session_id=sid, model={"id": model, "display_name": "Opus"},
                        context_window={"total_input_tokens": tokens, "used_percentage": percent,
                                        "context_window_size": 1000000})


def test_statusline_keeps_claudes_share_per_session_and_the_window_per_model(statusline, context, tmp_path):
    statusline(claude_context(tmp_path, "a", 65000, 13))
    statusline(claude_context(tmp_path, "b", 30000, 6, model="claude-sonnet-5-5"))
    statusline(claude_context(tmp_path, "a", 250000, 50))
    assert json.loads(context.read_text()) == {
        "sessions": {"a": {"model": "claude-opus-5-5", "tokens": 250000, "percent": 50},
                     "b": {"model": "claude-sonnet-5-5", "tokens": 30000, "percent": 6}},
        "models": {"claude-opus-5-5": 500000}}


def test_statusline_leaves_the_file_alone_when_nothing_changed(statusline, context, tmp_path):
    statusline(claude_context(tmp_path, "a", 65000, 13))
    written = context.stat().st_mtime_ns
    os.utime(context, ns=(written - 10**9, written - 10**9))
    statusline(claude_context(tmp_path, "a", 65000, 13))
    assert context.stat().st_mtime_ns == written - 10**9


@pytest.mark.parametrize("extra", [
    {}, {"session_id": "a", "model": {"id": "claude-opus-5-5"}},
    {"session_id": "a", "model": {"id": "claude-opus-5-5"}, "context_window": "nonsense"},
    {"session_id": "a", "model": {"id": "claude-opus-5-5"}, "context_window": {"total_input_tokens": 0, "used_percentage": 0}},
    {"session_id": "a", "model": {"id": "claude-opus-5-5"}, "context_window": {"total_input_tokens": 9000, "used_percentage": None}},
    {"session_id": "a", "model": {"id": "claude-opus-5-5"}, "context_window": {"total_input_tokens": True, "used_percentage": 5}},
    {"session_id": "a", "context_window": {"total_input_tokens": 9000, "used_percentage": 5}},
    {"session_id": None, "model": {"id": "claude-opus-5-5"}, "context_window": {"total_input_tokens": 9000, "used_percentage": 5}},
], ids=["nothing", "no context", "not an object", "before a reply", "null percent", "bool tokens", "no model", "no session"])
def test_statusline_keeps_nothing_without_a_share(statusline, context, tmp_path, extra):
    statusline(status_input(tmp_path, **extra))
    assert not context.exists()


SEEN = {"sessions": {"a": {"model": "claude-opus-5-5", "tokens": 250000, "percent": 50}},
        "models": {"claude-opus-5-5": 500000}}


@pytest.mark.parametrize("sid, model, tokens, share", [
    ("a", "claude-opus-5-5", 250000, 0.5),  # Claude's own share
    ("a", "claude-opus-5-5", 400000, 0.8),  # resumed elsewhere since: the model's window
    ("a", "claude-sonnet-5-5", 250000, None),  # another model, never seen
    ("b", "claude-opus-5-5", 125000, 0.25),  # a session walle didn't start
    ("b", "claude-opus-5-5", None, None),
])
def test_context_share_takes_claudes_own_else_the_models_window(sid, model, tokens, share):
    assert sessions.context_share(SEEN, sid, model, tokens) == share


def test_load_context_survives_a_broken_file(context):
    context.parent.mkdir(parents=True)
    for text in ("not json", "[]", '{"sessions": 3}'):
        context.write_text(text)
        assert sessions.load_context() == {"sessions": {}, "models": {}}


def test_claude_gets_walles_status_line_with_its_hooks(monkeypatch):
    monkeypatch.setattr(workspace, "in_tmux", lambda: True)
    argv = workspace.with_hooks(["claude", "--resume", "x"])
    passed = json.loads(argv[argv.index("--settings") + 1])
    assert passed["statusLine"]["command"].endswith("_statusline") and "Stop" in passed["hooks"]


def test_permission_hook_notes_when_it_asked_and_leaves_the_main_state(tmp_path):
    fake, said = tmp_path / "tmux", tmp_path / "said"
    fake.write_text(f'#!/bin/sh\necho "$@" >> {said}\n')
    fake.chmod(0o755)
    hook = workspace.WALLE_HOOKS["hooks"]["PermissionRequest"][0]["hooks"][0]["command"]
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TMUX_PANE": "%9"}
    subprocess.run(["sh", "-c", hook], env=env, check=True, input="{}", text=True)
    words = said.read_text().split()
    assert words[words.index("@walle_state") + 1] == "permission"
    assert words[words.index("@walle_asked") + 1].isdigit() and "@walle_main" not in words


def run_session_start(tmp_path, hook_input, tag):
    """Run every SessionStart hook on pane %9 tagged with tag, against a fake tmux; returns the tmux commands."""
    fake, said = tmp_path / "tmux", tmp_path / "said"
    fake.write_text(f'#!/bin/sh\necho "$@" >> {said}\ncase "$1" in show) echo "$TAG";; esac\n')
    fake.chmod(0o755)
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "TMUX_PANE": "%9", "TAG": tag}
    for entry in workspace.WALLE_HOOKS["hooks"]["SessionStart"]:
        subprocess.run(["sh", "-c", entry["hooks"][0]["command"]], env=env, check=True, input=hook_input, text=True)
    return said.read_text().splitlines()


@pytest.mark.parametrize("indent", [None, 2])
@pytest.mark.parametrize("source", ["clear", "resume"])
def test_session_start_tags_the_pane_with_the_new_conversation(tmp_path, indent, source):
    hook_input = json.dumps({"session_id": "5f0c-new", "transcript_path": "/x.jsonl", "source": source}, indent=indent)
    said = run_session_start(tmp_path, hook_input, "claude:4e1b-old")
    assert "set -p -t %9 @agent_session claude:5f0c-new" in said


def test_session_start_leaves_an_untagged_pane_untagged(tmp_path):
    said = run_session_start(tmp_path, json.dumps({"session_id": "5f0c-new", "source": "clear"}), "")
    assert not any(line.startswith("set") and "@agent_session" in line for line in said)


def test_session_start_ignores_a_session_id_that_isnt_one(tmp_path):
    said = run_session_start(tmp_path, '{"session_id": "x; touch pwned", "source": "clear"}', "claude:4e1b-old")
    assert not any(line.startswith("set") and "@agent_session" in line for line in said)


def test_pane_scan_lists_the_panes_waiting_for_your_ok_with_when_they_asked(fake_tmux):
    state, _ = fake_tmux
    state["panes"] = [("%2 @1 2 claude:a", "permission", 128, "", "1796577449", "working"),
                      ("%3 @2 3 claude:b", "permission", 128, "", "", "working"),
                      ("%4 @3 4 claude:c", "working", 128, "", "1796577449", "working"),
                      ("%5 @4 5 claude:d", "permission", 128, "1", "1796577449", "")]
    _, states, guessed, prompts, _, _ = workspace.pane_scan()
    assert prompts == {"%2": (1796577449, "working")}
    assert states == {"%2": "permission", "%3": "permission", "%4": "working"} and guessed == {"%5": "permission"}


def test_reload_rereads_the_settings_and_restarts_only_the_list(fake_tmux, monkeypatch):
    state, calls = fake_tmux
    state["panes"] = [LIST, BESIDE]
    monkeypatch.setattr(workspace, "self_command", lambda: "walle sessions")
    assert workspace.reload_workspace()
    assert calls == [("has-session", "-t", "=walle"), ("source-file", str(workspace.TMUX_CONF)),
                     ("respawn-pane", "-k", "-t", "%1", "-c", str(workspace.HOME), "walle sessions")]


def test_reload_does_nothing_when_walle_isnt_running(monkeypatch):
    calls = []
    monkeypatch.setattr(workspace, "tmux", lambda *a: calls.append(a) or subprocess.CompletedProcess(a, 1, "", ""))
    assert not workspace.reload_workspace()
    assert calls == [("has-session", "-t", "=walle")]


@pytest.fixture
def tools(monkeypatch):
    """Which tools are on the PATH, and what `tmux -V` prints."""
    state = {"on_path": {"tmux", "claude"}, "version": "tmux 3.4"}
    monkeypatch.setattr(workspace.shutil, "which", lambda name: f"/bin/{name}" if name in state["on_path"] else None)
    monkeypatch.setattr(workspace.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, 0, state["version"] + "\n", ""))
    return state


@pytest.mark.parametrize("version", ["tmux 3.3", "tmux 3.3a", "tmux 3.10", "tmux next-3.4", "tmux master"])
def test_check_tools_accepts_tmux_3_3_or_a_build_without_a_version(tools, version):
    tools["version"] = version
    workspace.check_tools()


@pytest.mark.parametrize("version", ["tmux 3.2a", "tmux 2.9"])
def test_check_tools_refuses_tmux_older_than_3_3(tools, version):
    tools["version"] = version
    with pytest.raises(SystemExit, match=f"needs tmux 3.3 or newer, found {version}"):
        workspace.check_tools()


def test_check_tools_refuses_a_missing_tmux_or_claude(tools):
    tools["on_path"] = {"claude"}
    with pytest.raises(SystemExit, match="tmux isn't installed"):
        workspace.check_tools()
    tools["on_path"] = {"tmux"}
    with pytest.raises(SystemExit, match="Claude Code isn't on your PATH"):
        workspace.check_tools()


@pytest.mark.parametrize("version, asks", [("3.3a", False), ("3.4", True), ("3.8a", True), ("4.0", True), ("master", False),
                                           ("", False)])
def test_ask_past_tmux_needs_a_tmux_that_reads_the_answer(monkeypatch, version, asks):
    calls = []

    def tmux(*args):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, version + "\n" if args[0] == "display-message" else "", "")

    monkeypatch.setattr(workspace, "tmux", tmux)
    monkeypatch.setattr(workspace, "my_pane", lambda: "%1")
    assert workspace.ask_past_tmux() is asks
    assert (("set-option", "-p", "-t", "%1", "allow-passthrough", "all") in calls) is asks
