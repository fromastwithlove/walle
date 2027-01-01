"""walle's tmux workspace: its server, the sessions list pane, Claude's panes and the settings passed to Claude."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from .common import CLAUDE, HOME
from .sessions import QUESTION_TOOLS, STATES, open_argv, save_context


# The list's width: a share of the window ("20%") or columns ("52"); a share never goes below 36 columns.
SIDEBAR_WIDTH = os.environ.get("WALLE_WIDTH", "20%")
SIDEBAR_MIN = 36
TMUX_SESSION = "walle"
TMUX_SOCKET = "walle"
TMUX_CONF = Path(__file__).resolve().parent / "data" / "tmux.conf"
TMUX_MIN = (3, 3)
CLAUDE_MISSING = "walle: Claude Code isn't on your PATH; install it from https://claude.com/claude-code"
BRAND = "#d97757"


PANE = '-t "$TMUX_PANE"'


def pane_hook(script, matcher=None):
    """A Claude hook entry that runs a shell script on Claude's own tmux pane; it does nothing outside tmux."""
    hook = {"type": "command", "timeout": 5, "command": f'[ -n "$TMUX_PANE" ] || exit 0; {script}; exit 0'}
    return {"matcher": matcher, "hooks": [hook]} if matcher else {"hooks": [hook]}


def set_state(state, main=True):
    """tmux setting the pane's state, or unsetting it (None); main=True also keeps it as the main agent's state,
    which a permission prompt (main=False) leaves alone, noting when it asked instead."""
    if not state:
        return f"tmux set -pu {PANE} @walle_state \\; set -pu {PANE} @walle_main"
    also = f"set -p {PANE} @walle_main {state}" if main else f"set -p {PANE} @walle_asked $(date +%s)"
    return f"tmux set -p {PANE} @walle_state {state} \\; {also}"


def state_hook(state, matcher=None, main=True):
    return pane_hook(set_state(state, main), matcher)


def tool_hook(state, matcher=None):
    """A tool event. A sub-agent's (its input has a top-level agent_id) brings back the main agent's state instead:
    a background sub-agent's tools don't mean Claude works, and its next tool ends its permission prompt."""
    restore = f'm=$(tmux show -pv {PANE} @walle_main) && [ -n "$m" ] && tmux set -p {PANE} @walle_state "$m"'
    return pane_hook(f"""case "$(cat)" in *'"agent_id":'*) {restore};; *) {set_state(state)};; esac""", matcher)


# /clear and /resume start another conversation in the same Claude, so a pane tagged with the old one follows it.
# An untagged pane stays so: one with a shell under Claude would keep the tag after Claude exits.
RETAG = (r'''sid=$(tr -d '\n' | sed -n 's/.*"session_id" *: *"\([A-Za-z0-9_-]*\)".*/\1/p'); '''
         f'[ -n "$sid" ] && [ -n "$(tmux show -pv {PANE} @agent_session 2>/dev/null)" ] && tmux set -p {PANE} @agent_session "claude:$sid"')


# Passed with `claude --settings`, so the user's own settings stay untouched. Hooks matching the same event run in
# parallel, so matchers never overlap; they're synchronous so the states land in the order they happen.
WALLE_HOOKS = {"hooks": {
    # /clear leaves the old conversation in tmux's history; drop it with the conversation.
    # A Claude with hooks takes the pane over from the list's guess (see guess_states in the list).
    "SessionStart": [pane_hook(set_state("idle") + f" \\; set -pu {PANE} @walle_guess; {RETAG}"),
                     pane_hook(f"tmux clear-history {PANE}", "clear")],
    "UserPromptSubmit": [state_hook("working")],
    "PreToolUse": [tool_hook("working", f"^(?!({QUESTION_TOOLS})$)"), tool_hook("asking", f"^({QUESTION_TOOLS})$")],
    "PostToolUse": [tool_hook("working")],
    "PostToolUseFailure": [tool_hook("working")],
    "PermissionRequest": [state_hook("permission", main=False)],
    "Notification": [state_hook("permission", "permission_prompt|elicitation_dialog|elicitation_url_dialog", main=False)],
    "Stop": [state_hook("idle")],
    "StopFailure": [state_hook("idle")],
    "SessionEnd": [state_hook(None, "prompt_input_exit|logout|other")],
}}


# ---------- tmux ----------

def in_tmux():
    """True inside walle's own tmux server, not just any tmux."""
    socket = os.environ.get("TMUX", "").split(",")[0]
    return bool(socket) and os.path.basename(socket) == TMUX_SOCKET and shutil.which("tmux") is not None


def my_pane():
    return os.environ.get("TMUX_PANE") if in_tmux() else None


def walle_bin():
    """The `walle` command that's running: the installed one or a clone's launcher; under `python -m walle`, the one on PATH."""
    me = os.path.realpath(sys.argv[0])
    return me if os.path.basename(me) == "walle" else shutil.which("walle") or me


def tmux_env():
    # Claude Code's own variables would make every Claude started in tmux a "child" that saves no transcript.
    env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE") and k not in ("TMUX", "TMUX_PANE")}
    env["WALLE_BIN"] = walle_bin()
    return env


def tmux_argv(*args):
    return ["tmux", "-L", TMUX_SOCKET, *(["-f", str(TMUX_CONF)] if TMUX_CONF.is_file() else []), *args]


def with_hooks(argv):
    """argv, plus walle's hooks and status line when it starts Claude (not `claude attach`) in walle's tmux."""
    if argv[0] == "claude" and argv[1:2] != ["attach"] and in_tmux():
        status = {"type": "command", "command": shlex.join([walle_bin(), "_statusline"])}
        return [*argv, "--settings", json.dumps({**WALLE_HOOKS, "statusLine": status})]
    return argv


# ---------- plan usage ----------

LIMITS = {"five_hour": "5h", "seven_day": "7d"}
SAME_WINDOW = 60


def report_usage(rate_limits):
    """Put the plan's limits on tmux options for the status bar: @walle_usage_5h (percent used) and
    @walle_usage_5h_reset (epoch seconds), the same for 7d. A limit Claude doesn't report keeps its last value."""
    reported = {}
    for key, label in LIMITS.items():
        limit = rate_limits.get(key) if isinstance(rate_limits, dict) else None
        try:
            reported[label] = round(float(limit["used_percentage"])), int(limit["resets_at"])
        except (KeyError, TypeError, ValueError):
            continue
    if not reported:
        return
    fmt = "\t".join(f"#{{@walle_usage_{label}}}\t#{{@walle_usage_{label}_reset}}" for label in reported)
    shown = tmux("display-message", "-p", fmt).stdout.rstrip("\n").split("\t")
    args = []
    for i, (label, (used, resets)) in enumerate(reported.items()):
        # An idle Claude still redraws with the numbers of its last reply: within a window, usage only goes up,
        # and an earlier reset time is an older window.
        try:
            old_used, old_resets = int(shown[2 * i]), int(shown[2 * i + 1])
        except (IndexError, ValueError):
            old_used, old_resets = None, None
        if old_resets is not None and (resets < old_resets - SAME_WINDOW or
                                       abs(resets - old_resets) <= SAME_WINDOW and used <= old_used):
            continue
        args += ["set", "-g", f"@walle_usage_{label}", str(used), ";",
                 "set", "-g", f"@walle_usage_{label}_reset", str(resets), ";"]
    if args:
        tmux(*args[:-1])


# Below this share Claude's whole percent is too coarse to tell the window from.
MIN_PERCENT = 10


def report_context(sid, model, context_window):
    """Keep Claude's share of the window it compacts at, which only the status line tells, for the colour of the
    session's context; and that window, for the model's sessions that don't tell."""
    model = model.get("id") if isinstance(model, dict) else None
    cw = context_window if isinstance(context_window, dict) else {}
    tokens, percent = cw.get("total_input_tokens"), cw.get("used_percentage")
    if not (isinstance(sid, str) and sid and isinstance(model, str) and model and type(tokens) is int and tokens > 0
            and type(percent) in (int, float) and percent > 0):
        return
    save_context(sid, model, tokens, percent, round(tokens * 100 / percent) if percent >= MIN_PERCENT else None)


def own_statusline(project):
    """Your own statusLine command, which walle's replaces: from the project's local and shared settings, then yours."""
    for path in (Path(project) / ".claude" / "settings.local.json", Path(project) / ".claude" / "settings.json",
                 CLAUDE / "settings.json"):
        try:
            status = json.loads(path.read_text()).get("statusLine")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(status, dict):
            return status.get("command") if status.get("type") == "command" else None
    return None


def cmd_statusline():
    """Claude's status line in walle: report the plan's usage to the bar, keep how full the session's context is,
    then print your own status line."""
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    data = data if isinstance(data, dict) else {}
    if in_tmux():
        report_usage(data.get("rate_limits"))
    report_context(data.get("session_id"), data.get("model"), data.get("context_window"))
    workspace = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    command = own_statusline(workspace.get("project_dir") or data.get("cwd") or os.getcwd())
    if command:
        try:
            subprocess.run([shutil.which("bash") or "/bin/sh", "-c", command], input=raw, text=True, timeout=10)
        except subprocess.TimeoutExpired:
            pass


def tmux(*args):
    return subprocess.run(tmux_argv(*args), capture_output=True, text=True, env=tmux_env())


def literal(text):
    """text as a tmux argument kept as it is, where tmux expands formats and takes a final ; as the command's end."""
    # Not ##: tmux leaves ##[ as it is.
    text = text.replace("#", "#{a:35}")
    return text[:-1] + "\\;" if text.endswith(";") else text


def window_name(title):
    """The name a window gets for a title: tmux 3.8 refuses control characters."""
    return re.sub(r"[\x00-\x1f\x7f]+", " ", title)[:30]


def shown_name(name):
    """A window's name as tmux prints it, without the backslashes it adds: before \\, and up to 3.4 before $name."""
    return re.sub(r"\\+(\$)|\\(.)", r"\1\2", name)


def new_window(name, cwd, *command):
    """Open a window out of sight; returns its pane, or "" and tmux's error."""
    name = window_name(name)
    r = tmux("new-window", "-d", "-P", "-F", "#{pane_id}", "-n", literal(name), "-c", literal(cwd), *command)
    pane = r.stdout.strip()
    if pane and "\\" in name:
        # Up to 3.6 new-window keeps a backslash as it is, while the status bar expects it doubled, as rename-window does.
        tmux("rename-window", "-t", pane, "--", literal(name))
    return pane, r.stderr.strip()[:150]


def prefix_label():
    """The tmux prefix as the hints show it, like tmux.conf's @walle_prefix: ^A, or tmux's name for another key."""
    key = tmux("show", "-gv", "prefix").stdout.strip() if in_tmux() else ""
    return "^A" if key in ("", "C-a") else key


def ask_past_tmux():
    """Let the list's pane ask the terminal itself, out of sight too. False before tmux 3.4, which doesn't know the
    answer and would type it into a pane."""
    m = re.fullmatch(r"(\d+)\.(\d+)[a-z]?", tmux("display-message", "-p", "#{version}").stdout.strip())
    if not m or (int(m[1]), int(m[2])) < (3, 4):
        return False
    return tmux("set-option", "-p", "-t", my_pane(), "allow-passthrough", "all").returncode == 0


def self_command():
    return shlex.join([walle_bin(), "sessions"])


def parent_pid(pid):
    r = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True)
    return r.stdout.strip()


def tmux_panes():
    fmt = "#{pane_id}\t#{window_id}\t#{pane_pid}\t#{pane_width}\t#{@agent_session}\t#{@agents_role}\t#{pane_height}"
    rows = []
    for line in tmux("list-panes", "-a", "-F", fmt).stdout.splitlines():
        pane, window, pid, width, ref, role, height = (line.split("\t") + [""] * 7)[:7]
        rows.append({"pane": pane, "window": window, "pid": pid, "width": int(width or 0), "ref": ref, "role": role,
                     "height": int(height or 0)})
    return rows


def size_hidden_windows(panes):
    """Keep every window out of sight at the size of the pane beside the list, and let the one in sight follow the
    terminal. Opening a session then doesn't narrow its Claude: narrowing leaves a copy of its screen in the history.
    Returns the tmux commands it ran."""
    sidebar = next((p for p in panes if p["role"] == "sidebar"), None)
    beside = [p for p in panes if sidebar and p["window"] == sidebar["window"] and p["pane"] != sidebar["pane"]]
    # By its clients, as window_active differs between the sessions that share a window, and -a lists it for each.
    fmt = "#{window_id}\t#{window_active_clients}\t#{window_width}\t#{window_height}\t#{window-size}\t#{window_zoomed_flag}"
    windows = [(line.split("\t") + [""] * 6)[:6] for line in tmux("list-windows", "-a", "-F", fmt).stdout.splitlines()]
    main = max(beside, key=lambda p: p["width"]) if beside else None
    if main and any(w[0] == main["window"] and w[5] == "1" for w in windows):
        main = None  # zoomed, so not the width sessions open at
    changes = []
    for window, clients, width, height, size, _ in windows:
        if clients not in ("", "0"):
            if size == "manual":
                changes += ["set-option", "-w", "-u", "-t", window, "window-size", ";"]
        elif main and window != main["window"] and (width, height) != (str(main["width"]), str(main["height"])):
            changes += ["resize-window", "-t", window, "-x", str(main["width"]), "-y", str(main["height"]), ";"]
    if changes:
        tmux(*changes[:-1])
    return changes


SHELLS = ("zsh", "bash", "sh", "fish")


def folder_name(path):
    """A shell window's name: the folder it's in, ~ for home."""
    if not path or Path(path) == HOME:
        return "~"
    return Path(path).name or path


def sync_window_names(sessions):
    """Name every tmux window after the session it holds; panes move between windows when swapped."""
    titles = {x["ref"]: x["title"] for x in sessions}
    fmt = ("#{window_id}\t#{pane_id}\t#{@agent_session}\t#{@agents_role}\t#{pane_current_command}\t#{window_name}"
           "\t#{pane_pid}\t#{pane_current_path}\t#{@walle_shell}")
    rows = [(line.split("\t") + [""] * 9)[:9]
            for line in tmux("list-panes", "-s", "-t", my_pane() or f"={TMUX_SESSION}:", "-F", fmt).stdout.splitlines()]
    if any(not ref and role != "sidebar" for _, _, ref, role, *_ in rows):
        by_pid = {}
        for x in sessions:
            if x.get("isLive") and x.get("pid"):
                by_pid[str(x["pid"])] = by_pid[parent_pid(x["pid"])] = x["ref"]
        rows = [(w, p, ref or by_pid.get(pid, ""), role, c, n, pid, cwd, sh) for w, p, ref, role, c, n, pid, cwd, sh in rows]
    windows = {}
    for window, pane, ref, role, command, name, _, cwd, shell in rows:
        windows.setdefault(window, {"name": name, "shell": shell, "panes": []})["panes"].append((ref, role, command, cwd))
    for window, w in windows.items():
        held = [p for p in w["panes"] if p[1] != "sidebar"]
        shell = False
        if not held:
            want = "walle"
        else:
            ref, _, command, cwd = held[0]
            shell = not titles.get(ref) and command in SHELLS
            want = titles.get(ref) or (folder_name(cwd) if shell else command or "shell")
        want = window_name(want)
        # Without backslashes, as how many tmux adds depends on its version.
        if want.replace("\\", "") != w["name"].replace("\\", ""):
            tmux("rename-window", "-t", window, "--", literal(want))
        if shell and w["shell"] != "1":
            tmux("set-option", "-w", "-t", window, "@walle_shell", "1")
        elif not shell and w["shell"]:
            tmux("set-option", "-w", "-u", "-t", window, "@walle_shell")


def pane_scan():
    """One cheap look at this tmux session's panes: a fingerprint that changes when one opens, closes, moves or
    restarts, {pane: state} as walle's hooks left it, {pane: state} the list guessed for a Claude without them,
    {pane: (when it asked, the main agent's state)} for the panes waiting for your OK, the pane shown beside the list, and
    tmux.conf's count of your returns to the terminal."""
    fmt = ("#{pane_id} #{window_id} #{pane_pid} #{@agent_session}\t#{@walle_state}\t#{pane_width}\t#{@walle_guess}"
           "\t#{@walle_asked}\t#{@walle_main}\t#{WALLE_LOOKS}")
    me, sig, states, guessed, prompts, panes, looks = my_pane(), [], {}, {}, {}, [], ""
    for line in tmux("list-panes", "-s", "-t", me or f"={TMUX_SESSION}:", "-F", fmt).stdout.splitlines():
        head, state, width, guess, asked, main, looks = (line.split("\t") + [""] * 6)[:7]
        pane, window = (head.split(" ") + [""])[:2]
        sig.append(head)
        if state:
            (guessed if guess else states)[pane] = state
        if state == "permission" and not guess and asked.isdigit():
            prompts[pane] = (int(asked), main)
        panes.append((pane, window, int(width or 0)))
    my_window = next((w for p, w, _ in panes if p == me), None)
    beside = [(width, p) for p, w, width in panes if w == my_window and p != me]
    return "\n".join(sig), states, guessed, prompts, max(beside)[1] if beside else None, looks


def find_pane(s, panes):
    pane = next((p["pane"] for p in panes if p["ref"] == s["ref"]), None)
    if pane is None and s.get("pid"):
        # Started outside the list (another pane, `walle new`): find its pane by process.
        pids = {str(s["pid"]), parent_pid(s["pid"])}
        pane = next((p["pane"] for p in panes if p["pid"] in pids), None)
    return pane


def close_session(s):
    """Stop a running session; its conversation stays and can be resumed. Returns a message."""
    if in_tmux():
        panes = tmux_panes()
        pane = find_pane(s, panes)
        if pane:
            me = my_pane()
            my_window = next((p["window"] for p in panes if p["pane"] == me), None)
            if next((p["window"] for p in panes if p["pane"] == pane), None) == my_window:
                # Shown beside the list: put a shell in its place so the layout stays.
                tmux("respawn-pane", "-k", "-t", pane, os.environ.get("SHELL", "/bin/zsh"))
                tmux("clear-history", "-t", pane)
                tmux("set-option", "-p", "-u", "-t", pane, "@agent_session")
                tmux("set-option", "-p", "-u", "-t", pane, "@walle_state", ";", "set-option", "-p", "-u", "-t", pane, "@walle_main",
                     ";", "set-option", "-p", "-u", "-t", pane, "@walle_guess")
            else:
                tmux("kill-pane", "-t", pane)
            return f"Closed “{s['title'][:40]}”."
    if s.get("kind") == "background":
        r = subprocess.run(["claude", "stop", s["id"]], capture_output=True, text=True)
        return f"Stopped “{s['title'][:40]}”." if r.returncode == 0 else f"claude stop failed: {(r.stderr or r.stdout).strip()[:120]}"
    if s.get("pid"):
        import signal
        try:
            os.kill(int(s["pid"]), signal.SIGHUP)
            return f"Closed “{s['title'][:40]}” (it ran in another terminal window)."
        except (OSError, ValueError) as e:
            return f"Couldn't close it: {e}"
    return "Couldn't find where that session runs."


def tmux_open(s, new=False, shell=False, cwd=None, label=None, prompt=None):
    """Show session s in the pane right of the list; new=True starts Claude in its folder, shell=True a shell there.
    cwd and label override the folder and name the new Claude session (`claude -n`); prompt is its first message."""
    me = my_pane()
    panes = tmux_panes()
    my_window = next((p["window"] for p in panes if p["pane"] == me), None)
    others = [p for p in panes if p["window"] == my_window and p["pane"] != me]
    main = max(others, key=lambda p: p["width"])["pane"] if others else None
    cwd = cwd or (s["cwd"] if s and s.get("cwd") and os.path.isdir(s["cwd"]) else str(HOME))
    existing = None if new or shell else find_pane(s, panes)
    if existing is None and shell:
        existing, error = new_window(folder_name(cwd), cwd)
        if not existing:
            return f"tmux couldn't start a shell: {error}"
        tmux("set-option", "-w", "-t", existing, "@walle_shell", "1")
    if existing is None:
        if new:
            argv, name = (["claude", "-n", label], label) if label else (["claude"], f"new: {s['project']}")
        else:
            argv, name = open_argv(s), s["title"]
        argv = with_hooks(argv) + ([prompt] if new and prompt else [])
        existing, error = new_window(name, cwd, shlex.join(argv))
        if not existing:
            return f"tmux couldn't start it: {error}"
    if existing == me:
        return "That's this pane."
    if not new and not shell:
        tmux("set-option", "-p", "-t", existing, "@agent_session", s["ref"])
    if main is None:
        tmux("join-pane", "-h", "-s", existing, "-t", me)
        tmux("resize-pane", "-t", me, "-x", str(side_width(my_window)))
    elif existing != main:
        size_hidden_windows(tmux_panes())
        tmux("swap-pane", "-d", "-s", existing, "-t", main)
    tmux("select-pane", "-t", existing)
    return ""


def popup_ok():
    """display-popup with a title and border style needs tmux 3.3."""
    m = re.search(r"(\d+)\.(\d+)", subprocess.run(["tmux", "-V"], capture_output=True, text=True).stdout)
    return bool(m) and (int(m.group(1)), int(m.group(2))) >= (3, 3)


def open_popup(root, name, result, preset=None):
    """The new-worktree form for the repo root, called name, in a popup over the middle of the workspace; it writes what it did to the file result.
    Returns the tmux client process, which ends when the popup closes; the list doesn't wait for it."""
    me = my_pane()
    size = tmux("display-message", "-p", "-t", me, "#{window_width} #{window_height}").stdout.split()
    width, height = (int(size[0]), int(size[1])) if len(size) == 2 else (80, 24)
    # The title is expanded and then drawn, where ## stands for #.
    name = name.replace("#", "#{a:35}#{a:35}")
    command = shlex.join([walle_bin(), "_worktree", root, "--pane", me, "--result", result]
                         + (["--preset", json.dumps(preset)] if preset else []))
    return subprocess.Popen(
        tmux_argv("display-popup", "-t", me, "-E", "-b", "rounded", "-S", f"fg={BRAND}", "-d", literal(root),
                  "-T", f"#[fg={BRAND},bold] New worktree #[nobold,fg=default]in {name} ",
                  "-w", str(min(76, width - 2)), "-h", str(min(18, height - 2)), command),
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, env=tmux_env())


def side_width(window):
    if not SIDEBAR_WIDTH.endswith("%"):
        return int(SIDEBAR_WIDTH)
    total = int(tmux("display-message", "-p", "-t", window, "#{window_width}").stdout.strip() or 200)
    return max(SIDEBAR_MIN, round(total * float(SIDEBAR_WIDTH[:-1]) / 100))


def ensure_sidebar(window):
    """Put the list on the left of `window` (moving it if it's elsewhere) and focus it."""
    panes = tmux_panes()
    sidebar = next((p for p in panes if p["role"] == "sidebar"), None)
    if sidebar and sidebar["window"] == window:
        tmux("select-pane", "-t", sidebar["pane"])
        return
    left = next((p["pane"] for p in panes if p["window"] == window), None)
    if sidebar:
        tmux("join-pane", "-h", "-b", "-f", "-l", str(side_width(window)), "-s", sidebar["pane"], "-t", left)
        tmux("select-pane", "-t", sidebar["pane"])
        return
    r = tmux("split-window", "-h", "-b", "-f", "-l", str(side_width(window)), "-t", left, "-c", literal(str(HOME)),
             "-P", "-F", "#{pane_id}", self_command())
    pane = r.stdout.strip()
    tmux("set-option", "-p", "-t", pane, "@agents_role", "sidebar")
    tmux("set-option", "-p", "-t", pane, "remain-on-exit", "off")
    tmux("select-pane", "-t", pane)


def check_tools():
    """Stop with what's missing before the workspace starts: tmux 3.3 or newer, and Claude Code."""
    if not shutil.which("tmux"):
        raise SystemExit("walle: tmux isn't installed (brew install tmux)")
    shown = subprocess.run(["tmux", "-V"], capture_output=True, text=True).stdout.strip()
    # A build from source can say `tmux master` instead of a version; let it through.
    m = re.search(r"(\d+)\.(\d+)", shown)
    if m and (int(m[1]), int(m[2])) < TMUX_MIN:
        raise SystemExit(f"walle: needs tmux 3.3 or newer, found {shown} (brew upgrade tmux)")
    if not shutil.which("claude"):
        raise SystemExit(CLAUDE_MISSING)


def cmd_tmux():
    check_tools()
    if tmux("has-session", "-t", f"={TMUX_SESSION}").returncode != 0:
        start = Path(os.environ.get("WALLE_START") or os.getcwd()).expanduser()
        cols, rows = shutil.get_terminal_size((200, 50))
        tmux("new-session", "-d", "-s", TMUX_SESSION, "-n", "walle", "-x", str(cols), "-y", str(rows),
             "-c", literal(str(start if start.is_dir() else HOME)))
    window = tmux("display-message", "-p", "-t", f"={TMUX_SESSION}:", "#{window_id}").stdout.strip()
    ensure_sidebar(window)
    if in_tmux():
        os.execvpe("tmux", tmux_argv("switch-client", "-t", f"={TMUX_SESSION}"), tmux_env())
    os.execvpe("tmux", tmux_argv("attach-session", "-t", f"={TMUX_SESSION}"), tmux_env())


def fit_once():
    """Returns the tmux commands it ran, none when every size was right."""
    panes, changes = tmux_panes(), []
    for p in panes:
        if p["role"] == "sidebar" and p["width"] != (width := side_width(p["window"])):
            resize = ["resize-pane", "-t", p["pane"], "-x", str(width)]
            tmux(*resize)
            changes += resize
    return changes + size_hidden_windows(tmux_panes() if changes else panes)


def cmd_fit():
    """Give every sessions list its width back after the terminal window was resized or another window shown,
    and the windows out of sight their size."""
    # During a drag several run at once, and one that read an older size can be the last to set it: so each looks again
    # after a change. The same change due twice is a size tmux can't give.
    last = None
    while (changes := fit_once()) and changes != last:
        last = changes


def cmd_sidebar(window=None):
    """Show the list on the left of the window, or hide it if it's already there."""
    if not window and not in_tmux():
        raise SystemExit("walle: sidebar only works inside the workspace; run `walle`")
    window = window or tmux("display-message", "-p", "#{window_id}").stdout.strip()
    sidebar = next((p for p in tmux_panes() if p["role"] == "sidebar"), None)
    if sidebar and sidebar["window"] == window and len([p for p in tmux_panes() if p["window"] == window]) > 1:
        tmux("kill-pane", "-t", sidebar["pane"])
    else:
        ensure_sidebar(window)


def reload_workspace():
    """After an update: tmux reads the new settings and the list restarts with the new code, so a popup never runs
    newer code than the list that opened it. Claude's panes keep running. False when walle isn't running."""
    if tmux("has-session", "-t", f"={TMUX_SESSION}").returncode != 0:
        return False
    tmux("source-file", str(TMUX_CONF))
    for p in tmux_panes():
        if p["role"] == "sidebar":
            tmux("respawn-pane", "-k", "-t", p["pane"], "-c", literal(str(HOME)), self_command())
    return True


def workspace_panes():
    """[(what runs, window name)] of every pane but the list, or None when walle's tmux isn't running."""
    r = tmux("list-panes", "-a", "-F", "#{@agents_role}\t#{@walle_state}\t#{window_name}\t#{pane_current_command}")
    if r.returncode != 0:
        return None
    panes = [(line.split("\t") + [""] * 4)[:4] for line in r.stdout.splitlines()]
    # Claudes started by walle report their state through its hooks; for anything else, what runs in the pane.
    return [(STATES.get(state, command or "?"), shown_name(name)) for role, state, name, command in panes if role != "sidebar"]


def describe_panes(rows):
    working = sum(what == STATES["working"] for what, _ in rows)
    return f"{len(rows)} pane(s)" + (f", {working} of them working" if working else "")


def cmd_stop(yes):
    """Stop walle's tmux server with everything in it; the conversations stay and can be resumed."""
    rows = workspace_panes()
    if rows is None:
        return print("walle isn't running.")
    if rows and not yes:
        print(f"walle runs {describe_panes(rows)}:")
        width = max(len(what) for what, _ in rows)
        for what, name in rows:
            print(f"  {what:<{width}}  {name}")
        if input("Stop them all? The sessions stay resumable. [y/N] ").strip().lower() != "y":
            return print("Left running.")
    tmux("kill-server")
    print("Stopped walle.")
