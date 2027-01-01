"""The sessions list, and the Issues tab beside it."""

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from itertools import zip_longest
from pathlib import Path

from . import statelog, tokenlog
from .cells import cut, fits, skip, width, wrap
from .common import HOME, WalleError, age, append, short_names, size
from .sessions import (
    SPINNER, agents_error, all_sessions, answered, cmd_resume, last_turn, listed_worktrees, mark_of, move_to_trash,
    next_needing, next_on_issues, note_marks, project_roots, session_state, session_to_open, shown_since, tree,
    why_kept
)
from .issues import (
    REFRESH as ISSUES_REFRESH, branch_type, days_until, done_issue, due_in, known_repos, load_cache, progress, refresh as refresh_issues,
    remember_team, rows as issue_rows, team_roots, until, worktree_name, worktree_of
)
from .theme import DATA, Questions, chosen, detect, next_key, theme_of
from .worktrees import (
    branch_types, cleanup_plan, do_cleanup, ended_sessions, git_state, inside, merged, prune_deleted, quiet_git, repo_root,
    ticket_prompt
)
from .workspace import (
    ask_past_tmux, close_session, find_pane, in_tmux, open_popup, pane_scan, popup_ok, prefix_label, sync_window_names,
    tmux, tmux_open, tmux_panes
)


# Seconds between reloads of the sessions; a reload takes ~0.25 s of CPU and 150 MB, mostly `claude agents`. The marks
# don't wait for it: the panes' hook states are read several times a second, and a pane that opens or closes reloads.
REFRESH = 10
# Seconds between git checks of the selected row's folder, and of the other worktrees in sight: `git status` takes about
# half a second of CPU in a big repo.
GIT_REFRESH, GIT_RESTING = 5, 30
ORIGIN_REFRESH = 180  # s between looks for branches deleted on origin: a network call for each repo with a pushed branch
TOKENS_REFRESH = 600  # s between looks for transcripts to add to the token log
POLL = 100  # ms between looks at what the worker swapped in, while no key comes
# What the worker reads into the list's data; nothing else changes them.
LIVE = ("all", "roots", "worktrees", "pane_of", "checked", "sig", "states", "seen", "guessed", "beside", "asked", "entered",
        "looks")
ERRORS_LIMIT = 1024 * 1024  # bytes before errors.log moves to errors.1.log
MESSAGE_FOR = 10  # s a message stays in tmux, where keys often go to Claude rather than the list
MARQUEE_DELAY, MARQUEE_SPEED, MARQUEE_HOLD = 1.0, 6, 1.5  # s before a long selected name scrolls, cells/s, s at its end


BAR = [("enter", "open"), ("n", "new"), ("t", "worktree"), ("s", "shell"), ("x", "close"), ("del", "delete"),
       ("/", "search"), ("space", "mark"), ("tab", "issues"), ("?", "more")]
ISSUE_BAR = [("enter", "start"), ("n", "in repo"), ("p", "other repo"), ("b", "browser"), ("/", "search"), ("r", "refresh"),
             ("tab", "sessions"), ("?", "more")]
NAV = ("j", "k", "g", "G", "/", "?", "q", "\x1b", "\t", "!")
# The ? screen by section: (heading, the tab it's about, entries); the tab you're on puts its own first.
HELP = [
    ("Sessions", "sessions", [
        ("↑ ↓  j k", "move"),
        ("⏎  o", "open on the right; on a project or worktree, new Claude there"),
        ("n", "new Claude in that folder"),
        ("!", "next session that needs you, on the right; again, the one after"),
        ("t", "new worktree in that repo, with Claude in it: a ticket or name and ⏎; tab for its branch and base"),
        ("s", "shell in that folder: cd anywhere, then run claude"),
        ("x", "close a running session"),
        ("⌫", "delete (to the Trash); on a worktree, remove it with its DerivedData and sessions; esc gives up on the check"),
        ("space", "mark; ⌫ deletes all marked"),
        ("e", "mark empty sessions"),
        ("/", "search as you type; ⏎ keeps it, esc clears it"),
        ("w", "open in a Terminal window"),
        ("r", "refresh now"),
        ("tab", "switch between sessions and issues"),
    ]),
    ("Session marks", "sessions", [
        ("✻", "working"),
        ("!", "needs your OK or an answer"),
        ("●", "running, waiting for you"),
        ("● 5m", "how long ! or ● has waited; else since Claude last wrote"),
    ]),
    ("Git and context", "sessions", [
        ("↑ ↓", "git: commits to push, to pull"),
        ("+ ✎ ✘ ?", "files staged, modified, deleted, untracked"),
        ("✖", "conflicts; none of these: no local changes"),
        ("done", "its issue is done or closed: ⌫ removes the worktree; merged shows instead when both are true"),
        ("merged", "its remote branch is deleted and its work is in the default branch: ⌫ removes the worktree"),
        ("gone", "its remote branch is deleted, but its work isn't in the default branch"),
        ("42k ctx", "context: yellow from halfway to Claude's auto-compact, orange from three quarters"),
        ("↻", "times Claude compacted the context, in yellow: it has lost detail"),
    ]),
    ("Issues", "issues", [
        ("⏎  o", "its worktree; else the new-worktree form, filled in from the issue; on a milestone, fold or unfold it"),
        ("← →", "fold, unfold a milestone; ← on an issue goes to its heading"),
        ("n", "Claude in its repo, no worktree"),
        ("!", "next issue whose session needs you, on the right; then the sessions without an issue"),
        ("p", "start it in another repo, for this issue only"),
        ("b", "open it, or the milestone, in the browser"),
        ("r", "look for issues now"),
    ]),
    ("Issue marks", "issues", [
        ("⑂", "a worktree named after the issue exists"),
        ("◐ ○ ◌", "started, to do, backlog; yellow, green review, blue testing, red blocked"),
        ("⇈ ↑ = ↓", "priority: urgent, high, medium, low"),
        ("⑂ my-app", "the repo of the issue's worktree; green until it exists, ? until picked"),
        ("▾ ▸", "a milestone with its issues shown, folded; ! before it: a session of a folded issue needs you"),
        ("⚑ 0.3", "a GitHub issue's open milestone and when it's due; issues go by it, due soonest first"),
        ("◷ 4d ago", "the issue's last update"),
        ("✓ 2m ✕ 2m", "a heading's issues checked 2 minutes ago; ✕ the check since then failed"),
    ]),
    ("tmux", None, [
        ("⇧← ⇧→", "list <-> Claude"),
        ("^A space", "last pane"),
        ("^A [", "hide / show this list"),
        ("^A k", "scroll: ↑ ↓ a line, k j 3 lines, u d half screen, g G ends, / text ⏎ then n N, q back"),
        ("drag", "copy to the clipboard; or ^A v, v to start, y to copy"),
        ("^A z", "zoom: only the pane you're in"),
        ("^A x", "close a pane"),
        ("^A d", "detach, keeps running"),
        ("^A ^A", "send it through (Ctrl-A: start of line)"),
    ]),
]
HELP_COLUMN = 76  # the ? screen goes to two columns when two of these fit


def help_rows(tab, width, prefix="^A"):
    """The ? screen's lines as (x, text, role) pieces: the tab's sections first, in two columns when they fit."""
    sections = sorted(HELP, key=lambda section: section[1] != tab)
    two = width >= 2 * HELP_COLUMN
    column = width // 2 if two else width
    room = max(8, column - 13)
    blocks = []
    for heading, _, entries in sections:
        block = [[(2, heading, "project")]]
        for key, what in entries:
            parts = textwrap.wrap(what, room) or [""]
            block.append([(2, key.replace("^A", prefix)[:9], "key"), (12, parts[0], "text")])
            block += [[(12, part, "text")] for part in parts[1:]]
        blocks.append(block + [[]])
    if two:
        # Whole sections per column, split where the taller column is shortest.
        split = min(range(1, len(blocks)), key=lambda n: max(sum(map(len, blocks[:n])), sum(map(len, blocks[n:]))))
        left, right = sum(blocks[:split], []), sum(blocks[split:], [])
        rows = [a + [(x + column, text, role) for x, text, role in b] for a, b in zip_longest(left, right, fillvalue=[])]
    else:
        rows = sum(blocks, [])
    while rows and not rows[-1]:
        rows.pop()
    return rows


class SafeScreen:
    """curses raises when text touches the last cell or the window is tiny; the list just skips that text. n counts cells."""

    def __init__(self, scr):
        self.scr = scr

    def addnstr(self, y, x, text, n, attr=0):
        h, w = self.scr.getmaxyx()
        if n <= 0 or y < 0 or y >= h or x < 0 or x >= w:
            return
        text = cut(text, min(n, w - x))
        try:
            self.scr.addnstr(y, x, text, len(text), attr)
        except Exception:
            pass

    def __getattr__(self, name):
        return getattr(self.scr, name)


def log_error():
    import traceback
    path = HOME / ".cache" / "walle" / "errors.log"
    append(path, time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n", ERRORS_LIMIT)
    return path


def short_model(model):
    """'claude-opus-5-5' -> 'opus 5.5', 'claude-sonnet-4-5-20250929[1m]' -> 'sonnet 4.5'."""
    name, *version = [p for p in model.split("[")[0].removeprefix("claude-").split("-") if not (p.isdigit() and len(p) == 8)]
    return f"{name} {'.'.join(version)}".strip()


STAGE_ICONS = {"started": "◐", "unstarted": "○", "backlog": "◌", "triage": "◌", "completed": "◉", "canceled": "⊘"}
# The colour from words in the status's name, so any team's own statuses get one; else from its stage.
STATUS_WORDS = (("block", "error"), ("test", "sync"), ("qa", "sync"), ("verif", "sync"), ("review", "success"))
STAGE_ROLES = {"started": "cost", "completed": "done"}
PRIORITIES = {1: ("⇈", "urgent", "error"), 2: ("↑", "high", "note"), 3: ("=", "medium", "muted"), 4: ("↓", "low", "muted")}


def days_role(days):
    """The colour role of what ends in that many days: green, orange from 3 days left, red on the last day and after."""
    return "error" if days < 1 else "note" if days < 4 else "success"


def ends_role(ms):
    """The colour role of a cycle's end, muted once it's over."""
    left = (ms or 0) / 1000 - time.time()
    return days_role(left / 86400) if left > 0 else "muted"


def status_look(issue):
    """(icon, colour role) of an issue's status."""
    name, stage = issue.get("status", "").lower(), issue.get("stage")
    role = next((r for word, r in STATUS_WORDS if word in name), None) if stage != "canceled" else None
    return STAGE_ICONS.get(stage, "○"), role or STAGE_ROLES.get(stage, "muted")


def ago(ms):
    when = age(ms)
    return "just now" if when == "now" else f"{when} ago"


def tokens(n):
    return f"{n / 1_000_000:.1f}M" if n >= 1_000_000 else f"{round(n / 1000)}k"


EFFORT_ROLES = {"high": "text", "xhigh": "accent", "max": "accent"}


def context_role(tokens, share, model):
    """The colour role of a context, by its share of the window Claude compacts at; when that's unknown, by the
    tokens' share of 200k, or 1M for a [1m] model."""
    if share is None:
        share = tokens / (1_000_000 if (model or "").endswith("[1m]") else 200_000)
    return "costly" if share >= 0.75 else "cost" if share >= 0.5 else "muted"


def changed_files(git):
    return sum(git[k] for k in ("conflicts", "staged", "modified", "deleted", "untracked"))


def worktree_badges(git, name, done):
    """The (text, colour role) marks after a worktree's name; merged stands in for done, as it also says the branch is
    safe to delete, while gone doesn't."""
    out = []
    if done and not (git and git.get("merged")):
        out.append(("done", "done"))
    if git:
        if changed_files(git):
            out.append((f"✎{changed_files(git)}", "dirty"))
        if git["gone"]:
            out.append(("merged", "success") if git.get("merged") else ("gone", "tag"))
        if git["branch"] and git["branch"] != name:
            out.append((git["branch"], "muted"))
    return out


def done_line(name, done, git, live):
    """Below the list, how a worktree's issue ended, as parts for flow; ⌫ only where removing it wouldn't be refused."""
    out = [(f"{name} ", "muted", False), (done["word"], "done" if done["word"] == "done" else "muted", False)]
    if done.get("at"):
        out.append((f" {ago(done['at'])}", "muted", False))
    if git and not changed_files(git) and not live:
        out += [("  ", "rule", True), ("⌫ removes the worktree", "label", False)]
    return out


LABEL = "label"


def flow(parts, room, cap):
    """Lay (text, attr, kind) parts into rows of room columns. A separator (kind True) never starts or ends a row;
    the part after a LABEL starts beside it, wrapped from there, so the label never ends a row alone."""
    rows, row, used = [], [], 0
    for text, attr, kind in parts:
        if used + width(text) > room and row:
            if row[-1][2] == LABEL and used < room:
                n = fits(text, room - used)
                row.append((text[:n], attr, False))
                text = text[n:]
            elif row[-1][2] is True:
                row.pop()
            rows.append(row)
            row, used = [], 0
        if kind is True and not row:
            continue
        text = text.lstrip() if not row else text
        while width(text) > room:
            n = max(1, fits(text, room))
            rows.append([(text[:n], attr, False)])
            text = text[n:]
        row.append((text, attr, kind))
        used += width(text)
    if row and row[-1][2] is True:
        row.pop()
    if row:
        rows.append(row)
    return [[(t, a) for t, a, _ in r] for r in rows[:cap]]


def make_palette(curses, theme="dark"):
    """Colours by role, for a dark or light background; plain attributes on 8-colour terminals."""
    rich = curses.has_colors() and curses.COLORS >= 256
    light = theme == "light"
    spec = {  # role: (256-colour fg on dark, on light, 8-colour fg, extra attribute[, 256-colour bg, 8-colour bg])
        "title": (173, 166, curses.COLOR_RED, curses.A_BOLD),
        "accent": (173, 166, curses.COLOR_RED, curses.A_BOLD),
        "brand": (173, 166, curses.COLOR_RED, 0),
        "project": (231, 16, -1, curses.A_BOLD),
        "chosen": (231, 16, -1, curses.A_BOLD),
        "text": (252, 237, -1, 0),
        "soft": (250, 239, -1, 0),
        "muted": (246, 243, -1, 0),
        "mark": (147, 62, curses.COLOR_BLUE, 0),
        "tag": (147, 62, curses.COLOR_BLUE, 0),
        "selection": (147, 62, curses.COLOR_BLUE, 0),
        "selected": (147, 62, curses.COLOR_BLUE, curses.A_BOLD),
        "note": (173, 166, curses.COLOR_RED, 0),
        "key": (173, 166, curses.COLOR_RED, curses.A_BOLD),
        "label": (250, 239, -1, 0),
        "rule": (239, 251, -1, 0),
        "branch": (147, 62, curses.COLOR_BLUE, curses.A_BOLD),
        "dirty": (173, 166, curses.COLOR_RED, 0),
        "sync": (110, 31, curses.COLOR_CYAN, 0),
        "staged": (180, 136, curses.COLOR_YELLOW, 0),
        "deleted": (174, 131, curses.COLOR_RED, 0),
        "untracked": (250, 243, -1, 0),
        "conflict": (203, 160, curses.COLOR_RED, curses.A_BOLD),
        "cost": (223, 130, curses.COLOR_YELLOW, 0),
        "costly": (173, 166, curses.COLOR_RED, curses.A_BOLD),
        "success": (71, 28, curses.COLOR_GREEN, 0),
        "done": (141, 91, curses.COLOR_MAGENTA, 0),
        "error": (204, 125, curses.COLOR_RED, 0),
        "alert": (196, 160, curses.COLOR_RED, curses.A_BOLD),
        "badge": (231, 231, curses.COLOR_WHITE, curses.A_BOLD, 196 if not light else 160, curses.COLOR_RED),
    }
    out = {}
    for n, (name, (dark, bright, fg8, attr, *bg)) in enumerate(spec.items(), start=1):
        if curses.has_colors():
            curses.init_pair(n, (bright if light else dark) if rich else fg8, (bg[0] if rich else bg[1]) if bg else -1)
            attr |= curses.color_pair(n)
        elif bg:
            attr |= curses.A_REVERSE
        out[name] = attr
    return out


def tui():
    """Full-screen list. Returns ("resume" | "new" | "start", row) to run in this terminal, or None."""
    import curses
    import locale

    locale.setlocale(locale.LC_ALL, "")

    view = {"query": "", "typing": None, "marked": set(), "sel": 0, "top": 0, "msg": "", "all": [], "help": False,
            "tab": "sessions", "selrefs": {}, "issues": load_cache(), "teams": {}, "issue_roots": {}, "fetching": False,
            "issues_due": 0, "origins_due": 0, "tokens_due": 0, "folds": {},
            "removal": None, "question": False,  # the worktree on its way out, and whether its question is on screen
            "jumped": (None, None)}  # on the Issues tab: the row ! left selected, and where its round is
    palette = {}
    tmux_mode = in_tmux()
    prefix = prefix_label()
    view["theme"] = detect()
    if tmux_mode and tmux("show", "-gv", "@walle_theme").stdout.strip() != view["theme"]:
        tmux("source-file", str(DATA / f"{view['theme']}.conf"))
    questions = Questions(ask_past_tmux()) if tmux_mode and not chosen() else None

    # The worker reads the sessions and panes into a copy of these and swaps it in, so drawing never sees half a reload.
    lock, wake, stop = threading.RLock(), threading.Event(), threading.Event()
    asks = {"asked": 0, "done": 0, "soon": False}
    view["gen"] = 0

    def load(live):
        live["checked"] = time.time()
        sessions = all_sessions()
        if agents_error() and not view.get("agents_warned"):
            view["agents_warned"] = True
            view["msg"] = f"claude agents failed: {agents_error()}. If it keeps failing, run claude update."
        live["all"] = sessions
        if tmux_mode:
            # A session sitting in a tmux pane is running.
            panes = tmux_panes()
            in_panes = {p["ref"] for p in panes if p["ref"]}
            for x in sessions:
                if x["ref"] in in_panes:
                    x["isLive"] = True
            live["pane_of"] = {x["ref"]: find_pane(x, panes) for x in sessions if x["isLive"]}
            sync_window_names(sessions)
            scan(live)
            for x in sessions:
                if x["ref"] in live["pane_of"] and state_for(x, live) == "idle":
                    settle(live, live["pane_of"][x["ref"]])
            guess_states(live)
        live["roots"] = project_roots(sessions)
        live["worktrees"] = listed_worktrees(live["roots"])

    def publish(live, served=None):
        with lock:
            if any(view.get(k) is not v and view.get(k) != v for k, v in live.items()):
                view.update(live)
                view["gen"] += 1
            if served is not None:
                asks["done"] = served
                view["gen"] += 1

    def reload(soon=False):
        """Have the worker reload the list; with soon, again 2.5 s later, as a session just started shows up in Claude's
        list a moment later. Returns the request's number, which asks["done"] reaches once it's served."""
        with lock:
            asks["soon"] = asks["soon"] or soon
            asks["asked"] += 1
        wake.set()
        return asks["asked"]

    def worker():
        """The background worker: the pane scan several times a second, and a full reload when the panes change, when
        asked, or every REFRESH seconds; the key loop only reads keys and draws."""
        due, tried = time.time() + REFRESH, 0
        while not stop.is_set():
            wake.wait((0.25 if view.get("spinning") else 1) if tmux_mode else None)
            wake.clear()
            try:
                with lock:
                    live = {k: view[k] for k in LIVE if k in view}
                    asked, soon, loaded = asks["asked"], asks["soon"], False
                changed = tmux_mode and scan(live)
                if asked > tried or changed or (tmux_mode and time.time() >= due):
                    with lock:
                        asks["soon"] = asks["soon"] and not soon
                    # Noted before the load, so one that fails isn't tried again at once for the same request or panes.
                    tried, view["sig"] = asked, live.get("sig")
                    try:
                        load(live)
                        loaded = True
                    finally:
                        due = time.time() + (2.5 if soon else REFRESH)
                note(live)
                publish(live, asked if loaded else None)
                if loaded:
                    fetch_issues()
                    check_origins()
                    record_tokens()
            except Exception:
                view["msg"] = f"Something went wrong; details in {log_error()}"

    def fetch_issues(force=False):
        """Fetch the issues in the background; the list shows the cached ones meanwhile."""
        with lock:
            if view["fetching"] or (not force and time.time() < view["issues_due"]):
                return
            view["fetching"], sessions = True, list(view["all"])

        def work():
            try:
                view["repos"] = repos = known_repos(sessions)
                view["issues"] = refresh_issues(repos, view["issues"])
                view["teams"] = team_roots(repos)
                if force:
                    errors = [s["error"] for s in view["issues"]["sources"].values() if s.get("error")]
                    view["msg"] = "Issues: " + errors[0] if errors else "Issues refreshed."
            except Exception:
                log_error()
            finally:
                view["issues_due"], view["fetching"] = time.time() + ISSUES_REFRESH, False
        threading.Thread(target=work, daemon=True).start()

    def check_origins():
        """Look in the background for branches deleted on origin, one repo after the other; its rows then check git again."""
        if time.time() < view["origins_due"]:
            return
        view["origins_due"], roots = float("inf"), list(view["roots"])

        def work():
            for root in roots:
                try:
                    if prune_deleted(root):
                        git_cache.update({cwd: (g, 0) for cwd, (g, _) in list(git_cache.items()) if cwd.startswith(root)})
                except Exception:
                    log_error()
            view["origins_due"] = time.time() + ORIGIN_REFRESH
        threading.Thread(target=work, daemon=True).start()

    def record_tokens(transcripts=None):
        """Add what these transcripts spent to the token log, or every TOKENS_REFRESH seconds what all did, in the
        background: one can be 30 MB."""
        if transcripts is None:
            if time.time() < view["tokens_due"]:
                return
            view["tokens_due"] = time.time() + TOKENS_REFRESH

        def work():
            try:
                tokenlog.record(transcripts)
            except Exception:
                log_error()
        threading.Thread(target=work, daemon=True).start()

    def repo_name(root):
        """A repo's name among those walle knows, as the repo picker has it."""
        return short_names([*(view.get("repos") or view.get("roots", [])), root])[root]

    def issue_root(i):
        """The repo an issue's work goes in: picked with p, else where its worktree is, else its repo or team's."""
        if i["ref"] in view["issue_roots"]:
            return view["issue_roots"][i["ref"]]
        if i.get("team"):
            # A Linear key is unique, so its worktree counts in any repo; GH-12 would be a different issue elsewhere.
            found = [folder for listed in view.get("worktrees", {}).values() for name, folder in listed if name == i["key"]]
            if found:
                return str(Path(found[0]).parent.parent)
        return i.get("root") or view["teams"].get((i.get("team") or "").upper())

    def issue_sessions(i):
        """The issue's worktree folder and the sessions there."""
        folder = worktree_of(i, issue_root(i))
        return folder, [s for s in view["all"] if folder and s.get("worktreePath") == folder]

    def issue_session(i):
        """The issue's worktree folder, and the session to open there."""
        folder, mine = issue_sessions(i)
        return folder, session_to_open(mine, {s["ref"]: mark_of(state_for(s), True) for s in mine if s["isLive"]})

    tails = {}

    def scan(live):
        """Read the panes' hook states into new dicts in live, noting when each was first seen; True when the panes
        themselves changed."""
        sig, live["states"], live["guessed"], prompts, live["beside"], live["looks"] = pane_scan()
        live["asked"] = {pane: int(asked) for pane, (asked, _) in prompts.items()}
        seen, now = dict(live.get("seen", {})), time.time()
        for pane, state in live["states"].items():
            if seen.get(pane, (None,))[0] != state:
                seen[pane] = (state, now)
        changed, live["sig"], live["seen"] = sig != live.get("sig", sig), sig, seen
        # No hook fires on Esc; the transcript says at once that the turn ended.
        by_ref = {x["ref"]: x for x in live.get("all", [])}
        for ref, pane in live.get("pane_of", {}).items():
            if pane in prompts and ref in by_ref:
                asked, main = prompts[pane]
                status = answered(by_ref[ref], asked)
                if status:
                    settle(live, pane, "idle" if status == "idle" else main or "working")
            if live["states"].get(pane) in ("working", "permission", "asking") and ref in by_ref:
                path = by_ref[ref]["paths"][0]
                try:
                    mtime = os.path.getmtime(path)
                except OSError:
                    continue
                if mtime > seen[pane][1] and tails.get(pane) != mtime:
                    tails[pane] = mtime
                    if last_turn(path) == "idle":
                        settle(live, pane)
        return changed

    def guess_states(live):
        """Put the state of a Claude started without walle's hooks (typed into a shell) on its pane, so its window
        name shows a mark too; @walle_guess tells the next scan it's the list's guess, not a hook's."""
        guessed, wanted = live.get("guessed", {}), {}
        for x in live["all"]:
            pane = live["pane_of"].get(x["ref"])
            if pane and pane not in live["states"]:
                wanted[pane] = state_for(x, live)
        for pane in set(guessed) | set(wanted):
            state = wanted.get(pane)
            if state == guessed.get(pane):
                continue
            if state:
                tmux("set-option", "-p", "-t", pane, "@walle_state", state, ";", "set-option", "-p", "-t", pane, "@walle_guess", "1")
            else:
                tmux("set-option", "-p", "-u", "-t", pane, "@walle_state", ";", "set-option", "-p", "-u", "-t", pane, "@walle_guess")
        live["guessed"] = {p: s for p, s in wanted.items() if s}

    def settle(live, pane, state="idle"):
        """Replace a state the hooks left behind (with idle, unless told), on the pane too, so the window names follow.
        Only after a scan, whose dicts in live aren't swapped in yet."""
        if live["states"].get(pane) not in (None, state):
            tmux("set-option", "-p", "-t", pane, "@walle_state", state, ";", "set-option", "-p", "-t", pane, "@walle_main", state)
            live["states"][pane], live["seen"][pane] = state, (state, time.time())

    logged = {}

    def note(live):
        """When each running session got its mark, for the time on its row; in the workspace, changes go to the log."""
        running = [x for x in live.get("all", []) if x["isLive"]]
        states = {x["ref"]: state_for(x, live) for x in running}
        marks = {ref: mark_of(state, True) for ref, state in states.items()}
        prompts = live.get("asked", {})
        asked = {ref: prompts[pane] for ref, pane in live.get("pane_of", {}).items() if pane in prompts}
        live["entered"] = note_marks(live.get("entered", {}), marks, time.time(), asked)
        if tmux_mode:
            rows, now = statelog.changes(logged, {x["id"]: states[x["ref"]] for x in running})
            logged.clear()
            logged.update(now)
            statelog.write(rows, {x["id"]: x["cwd"] for x in live["all"]})

    def state_for(s, live=view):
        pane = live.get("pane_of", {}).get(s["ref"])
        hook, since = live["seen"][pane] if pane in live.get("states", {}) else (None, 0)
        return session_state(s, hook, since, live.get("checked", 0))

    def shown():
        if view["tab"] == "issues":
            return issue_rows(view["issues"], view["query"], view["folds"])
        q = view["query"].lower()
        sessions = [s for s in view["all"]
                    if (not q or q in " ".join(str(s.get(k) or "") for k in ("title", "project", "cwd", "branch", "firstPrompt")).lower())]
        listed = {p: [(n, f) for n, f in wts if not q or q in n.lower()] for p, wts in view.get("worktrees", {}).items()}
        return tree(sessions, view.get("roots", []), listed)

    def unfold_for(ref, items):
        """Unfold the milestone in items that hides the issue ref; True when one did."""
        fold = next((x["ref"] for x in items if x.get("folded") and any(i["ref"] == ref for i in x["issues"])), None)
        if fold:
            view["folds"][fold] = False
        return bool(fold)

    git_cache, git_busy = {}, set()

    def git_for(cwd, every=GIT_REFRESH):
        """Git state of cwd from the cache, refreshed in the background after every seconds (untracked files can take a
        second)."""
        state, at = git_cache.get(cwd, (None, 0))
        if cwd and cwd not in git_busy and time.time() - at > every and not being_removed(cwd):
            git_busy.add(cwd)

            def work():
                try:
                    g = git_state(cwd)
                    if g and g["gone"]:
                        g["merged"] = merged(cwd, g["branch"])
                    git_cache[cwd] = (g, time.time())
                finally:
                    git_busy.discard(cwd)
            threading.Thread(target=work, daemon=True).start()
        return state, cwd in git_busy and cwd not in git_cache

    def confirm(stdscr, items, question):
        """Ask question and wait for its key, with a removal's own question out of sight; True on y."""
        view["msg"], view["question"] = question, False
        draw(stdscr, items)
        # Keys pressed while the list was busy mustn't answer the question.
        curses.flushinp()
        answers = []
        while True:
            try:
                return next_key(stdscr, -1, answers) in ("y", "Y")
            except curses.error:
                if not answers:
                    raise
                answers.clear()

    def start_removal(job, stage, work):
        """Check a worktree or remove it in the background; what work returns, or why it can't, waits in job["out"]."""
        def run():
            try:
                out = work(), None
            except WalleError as e:
                out = None, str(e)
            except Exception:
                out = None, f"Something went wrong; details in {log_error()}"
            with lock:
                job["out"] = out
                view["gen"] += 1
        job.update(stage=stage, out=None, thread=threading.Thread(target=run, daemon=True))
        view["removal"] = job
        job["thread"].start()

    def check_removal():
        """Pick up what a removal's background step left: the question, or how it ended. Not while you type a search,
        pick a repo or read the help, where the next key would clear it or count as the answer."""
        job = view["removal"]
        free = view["typing"] is None and not view["help"] and not view.get("picking")
        if job and job["out"] and free:
            (found, error), job["out"] = job["out"], None
            if job["stage"] == "check" and not error:
                job.update(stage="ask", plan=found)
            else:
                view["removal"], view["msg"] = None, error or found
                view["keep_until"] = time.time() + 2
                if job["stage"] == "remove":
                    signal.signal(signal.SIGINT, job["sigint"])
                    reload()
        return bool(job) and job["stage"] == "ask" and free

    def answer_removal(ch):
        """y, n or esc on the removal's question."""
        job, plan = view["removal"], view["removal"]["plan"]
        if ch not in ("y", "Y"):
            view["removal"], view["msg"] = None, "Kept it."
            return

        def work():
            # Since the check a session may have started there, or gone to the Trash. The list knows the ones in its
            # panes, but can be old.
            ended_sessions(plan["wt"], view["all"])
            asked = {s["ref"] for s in plan["sessions"]}
            plan["sessions"] = [s for s in ended_sessions(plan["wt"], all_sessions()) if s["ref"] in asked]
            return do_cleanup(plan)
        # Ctrl-C would stop its git half-way, as that's in the terminal's process group; ignored, git ignores it too.
        job["sigint"] = signal.signal(signal.SIGINT, signal.SIG_IGN)
        start_removal(job, "remove", work)

    def being_removed(cwd):
        job = view["removal"]
        return bool(job) and job["stage"] == "remove" and inside(cwd, job["cwd"])

    def may_open(cwd):
        """Whether something can open in cwd: not in a worktree being removed; in one only checked, the check is given up."""
        job = view["removal"]
        if being_removed(cwd):
            view["msg"] = f"{job['name']} is being removed."
            return False
        if job and inside(cwd, job["cwd"]):
            view["removal"] = None
        return True

    def follow(answers):
        """Take on the theme of the terminal's answers; True when it changed."""
        new = theme_of(answers.pop().encode()) if answers else None
        answers.clear()
        if not new or new == view["theme"]:
            return False
        view["theme"] = new
        palette.update(make_palette(curses, new))
        if tmux_mode:
            tmux("source-file", str(DATA / f"{new}.conf"))
        return True

    def fit(text, room, selected):
        """The part of text that fits in room: a cut one ends in "…", a selected one scrolls through once."""
        over = width(text) - room
        if over <= 0 or room < 2:
            return cut(text, room)
        if selected:
            t, run = time.time() - view["marquee"][1] - MARQUEE_DELAY, over / MARQUEE_SPEED
            if t < 0:
                view["wake"] = min(view["wake"], -t)
            elif t < run + MARQUEE_HOLD:
                view["wake"] = min(view["wake"], 1 / MARQUEE_SPEED if t < run else run + MARQUEE_HOLD - t)
                start = min(over, int(t * MARQUEE_SPEED))
                return cut(skip(text, start), room)
        return cut(text, room - 1) + "…"

    def issue_details(cur, C, spread, room):
        """Below the Issues tab: a line each for an issue's status, priority and milestone, its repo, its last update; when a
        heading was checked; what a milestone is for and its link."""
        if cur["row"] == "heading":
            error = [(cur["error"], C["error"], False)] if cur.get("error") else []
            if view["fetching"]:
                when = [(SPINNER[int(time.time() * 4) % len(SPINNER)], C["accent"], False)]
            elif cur.get("at"):
                when = [("✕ " if error else "✓ ", C["error"] if error else C["success"], False), (age(cur["at"]), C["muted"], False)]
            else:
                when = []
            return spread(error, when) if error or when else []
        if cur["row"] == "milestone":
            return [[(line, C["soft"])] for line in wrap(cur["about"] or "", room, 3)] + flow([(cur["url"] or "", C["muted"], False)], room, 2)
        icon, role = status_look(cur)
        status = [(f"{icon} ", C[role]), (cur["status"], C["soft"])]
        if cur.get("priority") in PRIORITIES:
            icon, word, role = PRIORITIES[cur["priority"]]
            status += [("  ", C["rule"]), (f"{icon} {word}", C[role])]
        if cur.get("milestone"):
            status += [("  ", C["rule"]), ("⚑ ", C["muted"]), (cur["milestone"], C["soft"])]
            if cur.get("due"):
                days = days_until(cur["due"])
                due = due_in(days)
                status += [(" ", C["rule"]), (due if due == "overdue" else f"due {due}", C[days_role(days)])]
        root, (folder, _) = issue_root(cur), issue_session(cur)
        # The repo its worktree goes in: green until it exists; ? when ⏎ will ask.
        where = [("⑂ ", C["tag"] if folder else C["success"]), (repo_name(root) if root else "?", C["text"])]
        return [status, where] + ([[("◷ ", C["muted"]), (ago(cur["updated"]), C["muted"])]] if cur.get("updated") else [])

    def draw(real, items):
        with lock:
            paint(real, items)

    def paint(real, items):
        real.erase()
        stdscr = SafeScreen(real)
        h, w = stdscr.getmaxyx()
        C = palette
        states = {s["ref"]: state_for(s) for s in items if s["row"] == "session"}
        view["spinning"] = "working" in states.values()
        beside = view.get("beside")
        shown_ref = next((ref for ref, pane in view.get("pane_of", {}).items() if beside and pane == beside), None)
        # Header: the search line while typing; else the tabs with their counts, and a kept search on the row below
        issues_tab = view["tab"] == "issues"
        loading = "checked" not in view  # load() sets it, so it's missing until the first one is in
        count = sum(len(x["issues"]) if x.get("folded") else x["row"] in ("session", "issue") for x in items)
        cursor = None
        if view["typing"] is not None:
            stdscr.addnstr(0, 1, "/ ", 2, C["accent"])
            room = max(1, w - 4 - len(str(count)) - 2)
            typed = skip(view["query"], width(view["query"]) - room)
            stdscr.addnstr(0, 3, typed, room, C["chosen"])
            stdscr.addnstr(0, w - 1 - len(str(count)), str(count), len(str(count)), C["muted"])
            cursor = (0, 3 + width(typed))
        else:
            total = sum(len(s.get("items", [])) for s in view["issues"]["sources"].values())
            x = 1
            for name, n, active in (("Sessions", "" if loading else len(view["all"]) if issues_tab else count, not issues_tab),
                                    ("Issues", count if issues_tab else total, issues_tab)):
                stdscr.addnstr(0, x, name, max(0, w - 1 - x), C["title"] if active else C["muted"])
                number = f" {n}".rstrip()
                stdscr.addnstr(0, x + len(name), number, max(0, w - 1 - x - len(name)), C["muted"])
                x += len(name) + len(number) + 3
            if view["query"]:
                clear = [("esc", C["key"]), (" clear", C["label"])]
                right = w - 1 - sum(len(t) for t, _ in clear)
                stdscr.addnstr(1, 1, "/ ", 2, C["accent"])
                stdscr.addnstr(1, 3, view["query"], max(0, right - 5), C["accent"])
                for text, attr in clear:
                    stdscr.addnstr(1, right, text, len(text), attr)
                    right += len(text)
        cols = max(1, (w - 1) // 13)
        picking = view.get("picking")
        bar = ISSUE_BAR if issues_tab else BAR
        bar_rows = [bar[i:i + cols] for i in range(0, len(bar), cols)]
        if picking:
            team = picking["issue"].get("team")
            bar_rows = [[("enter", f"start, remember for {team}" if picking["team"] else "start there"), ("esc", "cancel")]]
        bottom = h - len(bar_rows) - 1
        if view["help"]:
            rows, room = help_rows(view["tab"], w, prefix), max(1, h - 5)
            view["help_top"] = top = max(0, min(view["help_top"], len(rows) - room))
            for y, row in enumerate(rows[top:top + room], 2):
                for x, text, role in row:
                    stdscr.addnstr(y, x, text, w - 1 - x, C[role])
            for n, (key, what) in enumerate(([("j k", "scroll")] if len(rows) > room else []) + [("esc", "back")]):
                stdscr.addnstr(h - 2, 1 + n * 13, key, 5, C["key"])
                stdscr.addnstr(h - 2, 2 + n * 13 + len(key), what, 12 - len(key) - 1, C["label"])
            stdscr.refresh()
            view["redraw_at"] = float("inf")
            return
        # Details of the highlighted session, wrapped to the width: folder, then git state, messages and cost
        def spread(left, right):
            """left at the start of the row and right at its end; both flowed on when they don't fit side by side."""
            lw, rw, room = sum(width(x[0]) for x in left), sum(width(x[0]) for x in right), max(1, w - 2)
            if not left or lw + 3 + rw > room:
                return flow(left + ([("   ", C["rule"], True)] if left else []) + right, room, 2)
            return [[(x[0], x[1]) for x in left] + [(" " * (room - lw - rw), C["rule"])] + [(x[0], x[1]) for x in right]]

        def folder_line(cur):
            """The folder, only where the list doesn't already say it: a project or worktree, a session in a
            subfolder of its heading's folder, or one whose folder is gone."""
            cwd = (cur["cwd"] or "").rstrip("/")
            gone = bool(cwd) and not os.path.isdir(cwd)
            if cur["row"] == "session" and cwd and not gone:
                if (cur.get("worktreePath") or cur["folder"]) == cwd:
                    return []
            pieces = cwd.replace(str(HOME), "~").split("/") if cwd else []
            if not pieces:
                return [("no folder", C["muted"], False)]
            return ([(piece + "/", C["muted"], False) for piece in pieces[:-1]] + [(pieces[-1], C["text"], False)]
                    + ([("  gone", C["tag"], False)] if gone else []))

        details = []
        cur = items[view["sel"]] if items else None
        if view.get("marquee", (None,))[0] != (cur and cur["ref"]):
            view["marquee"] = (cur and cur["ref"], time.time())
        view["wake"] = float("inf")
        if cur and issues_tab:
            details += issue_details(cur, C, spread, max(1, w - 2))
        elif cur:
            g, checking = git_for(cur["cwd"])
            gap = ("  ", C["rule"], True)
            branch, changes = [], []
            if g:
                branch.append((g["branch"], C["branch"], False))
                if g["ahead"]:
                    branch.append((f"  ↑{g['ahead']}", C["sync"], False))
                if g["behind"]:
                    branch.append((f"  ↓{g['behind']}", C["sync"], False))
                if not g["upstream"] and not g["branch"].startswith("detached"):
                    branch.append(("  not pushed yet", C["muted"], False))
                for key, icon, colour in (("conflicts", "✖", "conflict"), ("staged", "+", "staged"),
                                          ("modified", "✎", "dirty"), ("deleted", "✘", "deleted"),
                                          ("untracked", "?", "untracked")):
                    if g[key]:
                        changes += [gap, (f"{icon}{g[key]}", C[colour], False)]
            elif checking:
                branch = [("checking git…", C["muted"], False)]
            if g and g["gone"]:
                branch.append(("  merged", C["success"], False) if g.get("merged") else ("  gone upstream", C["tag"], False))
            if branch:
                branch = [("⎇ ", C["muted"], LABEL)] + branch
            lead, extra = [], []
            if cur["row"] == "session":
                # What Claude is doing is left to the mark in the list and the window names.
                usd = cur.get("costUSD") or 0
                near = (" ", C["rule"], True)
                if cur.get("model"):
                    lead.append((short_model(cur["model"]), C["soft"], False))
                if cur.get("effort"):
                    lead += [near, ({"medium": "med"}.get(cur["effort"], cur["effort"]), C[EFFORT_ROLES.get(cur["effort"], "muted")], False)]
                ctx = cur.get("context")
                if ctx:
                    lead += [gap, (f"{tokens(ctx)} ctx", C[context_role(ctx, cur.get("contextShare"), cur.get("model"))], False)]
                if cur.get("compactions"):
                    lead += [near, (f"↻{cur['compactions']}", C["cost"], False)]
                if lead and lead[0][2]:
                    lead.pop(0)
                extra = [(f"${usd:.2f}", C["costly"] if usd >= 10 else C["cost"] if usd >= 1 else C["muted"], False)] if usd else []
            room = max(1, w - 2)
            details += flow(folder_line(cur), room, 3) + flow(branch + changes, room, 2) + spread(lead, extra)
            done = done_issue(view["issues"], cur["title"], cur["root"]) if cur["row"] == "worktree" else None
            if done:
                live = any(why_kept(x) for x in view["all"] if x.get("worktreePath") == cur["cwd"])
                details += flow([(text, C[role], kind) for text, role, kind in done_line(cur["title"], done, g, live)], room, 2)
        if view["msg"] != view.get("msg_shown"):
            view["msg_shown"], view["msg_at"] = view["msg"], time.time()
        job, line = view["removal"], ""
        if job and job["stage"] == "ask":
            line = f"{job['plan']['summary']} y/n" if view["question"] else ""
        elif job:
            line = f"{SPINNER[int(time.time() * 4) % len(SPINNER)]} {'Checking' if job['stage'] == 'check' else 'Removing'} {job['name']}…"
            if job["stage"] == "check" and view["typing"] is None and not picking:
                line += " esc gives up"
        notes = wrap(line, max(1, w - 2), 6) + wrap(view["msg"], max(1, w - 2), 4)
        # Body: a project row, its sessions, then each worktree row with its sessions indented
        twins = {}
        for x in items:
            if x["row"] == "session":
                twins[(x["folder"], x["title"])] = twins.get((x["folder"], x["title"]), 0) + 1
        body_top = 3 if view["query"] and view["typing"] is None else 2
        body_h = max(1, bottom - 2 - body_top - len(details) - len(notes))
        at = view["sel"]
        if at < view["top"]:
            top = at
            for above in (("milestone",), ("project", "heading")):
                top -= top > 0 and items[top - 1]["row"] in above
            view["top"] = max(top, at - body_h + 1)
        elif at >= view["top"] + body_h:
            view["top"] = at - body_h + 1
        widths = {}
        for x in (i for x in items for i in (x["issues"] if x.get("folded") else [x])):
            if x["row"] == "issue":
                widths[x["group"]] = max(widths.get(x["group"], 0), width(x["label"]))
        if picking:
            issue = picking["issue"]
            ask = f"Start {issue.get('team')} issues in which repo?" if picking["team"] else f"Start {issue['label']} in which repo?"
            stdscr.addnstr(body_top, 3, ask, w - 4, C["project"])
            now = None if picking["team"] else issue_root(issue)
            longest = max(width(project) for project, _ in picking["choices"])
            for n, (project, root) in enumerate(picking["choices"][:max(0, body_h - 1)]):
                chosen, y = n == picking["i"], body_top + 1 + n
                stdscr.addnstr(y, 1, "❯" if chosen else " ", 1, C["selection"])
                stdscr.addnstr(y, 3, project, w - 4, C["selected"] if chosen else C["text"])
                if root == now and 3 + longest + 2 + 9 <= w - 1:
                    stdscr.addnstr(y, 3 + longest + 2, "⑂", 1, C["tag"] if worktree_of(issue, root) else C["success"])
                    stdscr.addnstr(y, 3 + longest + 4, "current", 7, C["muted"])
        needing = {s["worktreePath"] for s in view["all"] if issues_tab and s["isLive"] and s.get("worktreePath")
                   and mark_of(state_for(s), True) == "!"}
        for row, s in enumerate([] if picking else items[view["top"]:view["top"] + body_h]):
            y = body_top + row
            selected = view["top"] + row == view["sel"]
            stdscr.addnstr(y, 1, "❯" if selected else " ", 1, C["accent"])
            if s["row"] == "heading":
                title = fit(s["title"], w - 4, selected)
                stdscr.addnstr(y, 3, title, w - 4, C["project"])
                x = 3 + width(title)
                ends = C[ends_role(s.get("ends"))]
                for text, attr in ((f"  {s['note']}", C["note"]), (f"  {until(s['ends'])}" if s.get("ends") else "", ends),
                                   (f"  {s['error']}" if s.get("error") else "", C["error"])):
                    if text and x + width(text) <= w - 1:
                        stdscr.addnstr(y, x, text, width(text), attr)
                        x += width(text)
                continue
            if s["row"] == "milestone":
                if s["folded"] and needing and any(worktree_of(i, issue_root(i)) in needing for i in s["issues"]):
                    stdscr.addnstr(y, 3, "!", 1, C["badge"])
                stdscr.addnstr(y, 5, "▸" if s["folded"] else "▾", 1, C["muted"])
                title = fit(s["title"], w - 8, selected)
                stdscr.addnstr(y, 7, title, w - 8, C["project"])
                x = 7 + width(title)
                due = [(due_in(days := days_until(s["due"])), C[days_role(days)])] if s.get("due") else []
                for text, attr in (*due, (progress(s), C["muted"])):
                    if text and x + 2 + len(text) <= w - 1:
                        stdscr.addnstr(y, x + 2, text, len(text), attr)
                        x += 2 + len(text)
                continue
            if s["row"] == "issue":
                folder, sess = issue_session(s)
                state = state_for(sess) if sess else None
                if state == "working":
                    stdscr.addnstr(y, 3, SPINNER[int(time.time() * 4) % len(SPINNER)], 1, C["accent"])
                    view["spinning"] = True
                elif state in ("permission", "asking"):
                    stdscr.addnstr(y, 3, "!", 1, C["badge"])
                elif sess and sess["isLive"]:
                    stdscr.addnstr(y, 3, "●", 1, C["muted"])
                if folder:
                    stdscr.addnstr(y, 5, "⑂", 1, C["tag"])
                if s.get("priority") in PRIORITIES:
                    icon, _, role = PRIORITIES[s["priority"]]
                    stdscr.addnstr(y, 7, icon, 1, C[role])
                icon, role = status_look(s)
                stdscr.addnstr(y, 9, icon, 1, C[role])
                stdscr.addnstr(y, 11, s["label"], w - 12, C["muted"])
                x = 11 + widths[s["group"]] + 2
                stdscr.addnstr(y, x, fit(s["title"], w - x - 1, selected), w - x - 1, C["chosen"] if selected else C["text"])
                continue
            if s["row"] == "project":
                stdscr.addnstr(y, 3, fit(s["title"], w - 4, selected), w - 4, C["project"])
                continue
            if s["row"] == "worktree":
                g, _ = git_for(s["cwd"], GIT_REFRESH if selected else GIT_RESTING)
                name = fit(s["title"], w - 8, selected)
                stdscr.addnstr(y, 5, "⑂ ", 2, C["tag"])
                stdscr.addnstr(y, 7, name, w - 8, C["chosen"] if selected else C["text"] if s["count"] else C["muted"])
                x = 7 + width(name)
                for text, role in worktree_badges(g, s["title"], done_issue(view["issues"], s["title"], s["root"])):
                    text = "  " + text
                    if x + width(text) > w - 1:
                        break
                    stdscr.addnstr(y, x, text, width(text), C[role])
                    x += width(text)
                continue
            pad = 2 * s.get("depth", 0)
            stdscr.addnstr(y, 2, "•" if s["ref"] in view["marked"] else " ", 1, C["mark"])
            state = states.get(s["ref"])
            if state == "working":
                stdscr.addnstr(y, 3, SPINNER[int(time.time() * 4) % len(SPINNER)], 1, C["accent"])
            elif state in ("permission", "asking"):
                stdscr.addnstr(y, 3, "!", 1, C["badge"])
            else:
                stdscr.addnstr(y, 3, "●" if s["isLive"] else " ", 1, C["muted"])
            since = shown_since(s, mark_of(state, s["isLive"]), view.get("entered", {}))
            stdscr.addnstr(y, 5 + pad, f"{age(since):>4}", 4, C["muted"])
            x = 11 + pad
            if w >= 90:
                cost = f"${s['costUSD']:.2f}" if s.get("costUSD") else ""
                stdscr.addnstr(y, x, f"{size(s['sizeBytes']):>5} {cost:>8}", 14, C["muted"])
                x += 16
            this = "  (this session)" if s["isCurrent"] else ""
            title = s["title"] + this
            # Labels for look-alike rows, longest first; the title always comes first.
            labels = []
            if twins.get((s["folder"], s["title"]), 0) > 1:
                short = f"#{s['id'][:4]}"
                labels = [f"  {short}"] if s["messageCount"] else [f"  (empty) {short}", f"  {short}"]
            elif s["messageCount"] == 0:
                labels = ["  (empty)"]
            # The session shown on the right has an orange title.
            attr = C["accent"] if s["ref"] == shown_ref else C["chosen"] if selected else (C["text"] if s["isLive"] else C["soft"])
            room = w - x - 1
            shown_title = fit(title, room, selected)
            stdscr.addnstr(y, x, shown_title, room, attr)
            x2, left = x + width(shown_title), room - width(shown_title)
            extra = next((l for l in labels if len(l) <= left), "")
            if extra:
                stdscr.addnstr(y, x2, extra, len(extra), C["muted"])
        if not items and not picking:
            if view["query"]:
                empty = "Nothing matches the search."
            elif issues_tab:
                empty = "Looking for issues…" if view["fetching"] else "No issues. Setting up Linear and GitHub: walle help"
            else:
                empty = "Looking for sessions…" if loading else "No sessions."
            stdscr.addnstr(body_top, 2, empty, w - 3, C["muted"])
        for n, row in enumerate(details):
            x = 1
            for text, attr in row:
                stdscr.addnstr(bottom - 1 - len(notes) - len(details) + n, x, text, width(text), attr)
                x += width(text)
        for n, line in enumerate(notes):
            stdscr.addnstr(bottom - 1 - len(notes) + n, 1, line, w - 2, C["note"])
        stdscr.addnstr(bottom - 1, 0, "─" * (w - 1), w - 1, C["rule"])
        for n, row in enumerate(bar_rows):
            x = 1
            for c, (key, what) in enumerate(row):
                if picking:
                    # Two keys with longer words: laid out one after the other, not in the grid.
                    stdscr.addnstr(bottom + n, x, key, len(key), C["key"])
                    stdscr.addnstr(bottom + n, x + len(key) + 1, what, max(0, w - x - len(key) - 2), C["label"])
                    x += len(key) + 1 + width(what) + 2
                    continue
                x = 1 + c * 13
                stdscr.addnstr(bottom + n, x, key, 5, C["key"])
                stdscr.addnstr(bottom + n, x + len(key) + 1, what, 12 - len(key) - 1, C["label"])
        stdscr.addnstr(h - 1, 0, "─" * (w - 1), w - 1, C["rule"])
        if cursor:
            curses.curs_set(1)
            real.move(*cursor)
        else:
            curses.curs_set(0)
        stdscr.refresh()
        # Redraw soon while a git check runs or a session works, so the result and the spinner show without a key press.
        wait = 250 if git_busy or view["fetching"] or (job and job["stage"] != "ask") or (tmux_mode and view["spinning"]) else (1000 if tmux_mode else -1)
        if view["wake"] < float("inf"):
            soon = max(30, int(view["wake"] * 1000) + 1)
            wait = soon if wait < 0 else min(wait, soon)
        view["redraw_at"] = time.time() + wait / 1000 if wait >= 0 else float("inf")

    def run(stdscr):
        curses.curs_set(0)
        stdscr.keypad(True)
        if curses.has_colors():
            curses.use_default_colors()
        palette.update(make_palette(curses, view["theme"]))
        draw(stdscr, [])
        try:
            live = {}
            load(live)
            publish(live)
            fetch_issues()
            check_origins()
            record_tokens()
        except Exception:
            view["msg"] = f"Something went wrong; details in {log_error()}"
        threading.Thread(target=worker, daemon=True).start()
        try:
            while True:
                try:
                    step(stdscr)
                    items = view.get("items") or []
                    # After tab, the rows are still the other tab's; switch_tab already put back this tab's selection.
                    if items and view["items_tab"] == view["tab"]:
                        view["selref"] = items[min(view["sel"], len(items) - 1)]["ref"]
                        if view["tab"] == "issues" and view["selref"] != view["jumped"][0]:
                            view["jumped"] = (None, None)
                except SystemExit:
                    raise
                except Exception:
                    # Keep the list alive; the details go to a log file.
                    view["msg"] = f"Something went wrong; details in {log_error()}"
                if view.get("done"):
                    return None if view["done"][0] == "quit" else view["done"]
        finally:
            stop.set()
            wake.set()

    def select_after(ticket, ref=None, msg=None):
        """Once the reload asked for as ticket is in, select ref if it's there, and show msg."""
        view["want"] = (ticket, ref, msg)

    def check_popup():
        """Pick up what the new-worktree popup did once it wrote it down, or why it couldn't open."""
        proc, path = view.get("popup") or (None, None)
        if not proc:
            return
        try:
            text = Path(path).read_text()
        except OSError:
            text = ""
        if not text and proc.poll() is None:
            return
        view.pop("popup")
        try:
            os.unlink(path)
        except OSError:
            pass
        if text:
            done = json.loads(text)
            view["msg"] = done["msg"]
            may_open(done["selref"].split(":", 1)[1])
            select_after(reload(soon=True), done["selref"])
        elif proc.returncode:
            view["msg"] = "The worktree popup couldn't open: " + proc.stderr.read().strip()[:150]

    def open_form(stdscr, root, preset=None):
        """The new-worktree form: a popup in tmux, else over the list; Claude starts in the worktree it makes."""
        job = view["removal"]
        if job and job["stage"] == "remove" and inside(job["plan"]["root"], root):
            # The form reuses a worktree that's there, so it could start Claude in this one.
            view["msg"] = f"{job['name']} is being removed."
            return
        if tmux_mode and popup_ok():
            if view.get("popup"):
                view["msg"] = "The worktree popup is already open."
                return
            fd, path = tempfile.mkstemp(prefix="walle-worktree-", suffix=".json")
            os.close(fd)
            view["popup"] = (open_popup(root, repo_name(root), path, preset), path)
            return
        from .popup import worktree_form
        made = worktree_form(stdscr, root, repo_name(root), palette, preset)
        if not made:
            return
        if not tmux_mode:
            view["done"] = ("start", made)
            return
        may_open(made["cwd"])
        view["msg"] = (tmux_open(None, new=True, cwd=made["cwd"], label=made["label"], prompt=made["prompt"])
                       or " ".join([f"Started “{made['label']}”."] + made["notes"]))
        select_after(reload(soon=True), f"worktree:{made['cwd']}")

    def start_claude_in(cwd, label, prompt):
        if not tmux_mode:
            view["done"] = ("start", {"cwd": cwd, "label": label, "prompt": prompt})
            return
        view["msg"] = tmux_open(None, new=True, cwd=cwd, label=label, prompt=prompt) or f"Started “{label}”."
        reload(soon=True)

    def start_issue(stdscr, issue, here=False):
        """⏎ on an issue: its worktree, else the form filled in from it; n: Claude in its repo. A Linear team's repo
        is asked for once."""
        root = issue_root(issue)
        if not root:
            return pick_repo(issue, here, for_team=True)
        if not os.path.isdir(root):
            view["msg"] = f"{root} is gone."
            return
        label = f"{issue['key']}: " + " ".join(re.sub(r"[^\w\s.,:()'/-]", "", issue["title"]).split())
        prompt = ticket_prompt(issue["url"], root, issue["number"]) if issue.get("number") else ticket_prompt(issue["key"], root)
        if here:
            return start_claude_in(root, label, prompt)
        folder, sess = issue_session(issue)
        if folder and not may_open(folder):
            return
        if folder and sess:
            if not tmux_mode:
                view["done"] = ("resume", sess)
                return
            view["msg"] = tmux_open(sess) or ""
            reload()
        elif folder:
            start_claude_in(folder, label, None)
        else:
            open_form(stdscr, root, {"name": worktree_name(issue), "type": branch_type(issue, branch_types(root)), "prompt": prompt})

    def fold_key(ch, cur, items):
        """⏎, ← and → on a milestone; ← on an issue or a folded milestone goes to its heading."""
        folded = cur.get("folded")
        if ch == curses.KEY_LEFT and folded is not False:
            above = ("milestone", "heading") if cur["row"] == "issue" else ("heading",) if folded else ()
            view["sel"] = next((n for n in range(view["sel"] - 1, -1, -1) if items[n]["row"] in above), view["sel"])
        elif cur["row"] == "milestone" and not (ch == curses.KEY_RIGHT and not folded):
            if view["query"]:
                view["msg"] = "A search shows every match; esc clears it."
            else:
                view["folds"][cur["ref"]] = not folded

    def issue_key(stdscr, ch, cur, items):
        """A key on the Issues tab other than moving and searching."""
        if ch == "r":
            view["msg"] = "Looking for issues…"
            fetch_issues(force=True)
        elif ch in (curses.KEY_LEFT, curses.KEY_RIGHT) or ch in ("\n", "\r", curses.KEY_ENTER, "o") and cur and cur["row"] == "milestone":
            if cur:
                fold_key(ch, cur, items)
        elif ch == "b" and cur and cur["row"] == "milestone" and cur["url"]:
            subprocess.run(["open", cur["url"]])
            view["msg"] = f"Opened {cur['title']} in the browser."
        elif ch in ("\n", "\r", curses.KEY_ENTER, "o", "n", "b", "p"):
            if not cur or cur["row"] != "issue":
                view["msg"] = "Pick an issue."
            elif ch == "p":
                pick_repo(cur)
            elif ch == "b":
                subprocess.run(["open", cur["url"]])
                view["msg"] = f"Opened {cur['label']} in the browser."
            else:
                start_issue(stdscr, cur, here=ch == "n")
        elif ch in ("t", "s", "x", "w", "e", " ", curses.KEY_BACKSPACE, curses.KEY_DC, "\x7f", "\b"):
            view["msg"] = "That key works on sessions; tab switches."

    def pick_repo(issue, here=False, for_team=False):
        """The repo picker: for a Linear team's first issue, remembered for the team; on p, for this issue only."""
        seen = list(dict.fromkeys(s["folder"] for s in view["all"]))
        repos = short_names(view.get("repos") or view.get("roots", []))
        choices = sorted(((name, root) for root, name in repos.items()), key=lambda c: seen.index(c[1]) if c[1] in seen else len(seen))
        if not choices:
            view["msg"] = "walle knows no repo yet; start a session in one first."
            return
        now = issue_root(issue)
        at = next((n for n, (_, root) in enumerate(choices) if root == now), 0)
        view["picking"] = {"issue": issue, "here": here, "choices": choices, "i": at, "team": for_team}

    def pick_key(stdscr, ch):
        p = view["picking"]
        if ch in (curses.KEY_DOWN, "j"):
            p["i"] = min(len(p["choices"]) - 1, p["i"] + 1)
        elif ch in (curses.KEY_UP, "k"):
            p["i"] = max(0, p["i"] - 1)
        elif ch == "\x1b":
            view.pop("picking")
            view["msg"] = "Not started."
        elif ch in ("\n", "\r", curses.KEY_ENTER):
            view.pop("picking")
            root = p["choices"][p["i"]][1]
            if p["team"]:
                remember_team(p["issue"]["team"], root)
                view["teams"][p["issue"]["team"].upper()] = root
            else:
                view["issue_roots"][p["issue"]["ref"]] = root
            start_issue(stdscr, p["issue"], p["here"])

    def jump_to_needing(items):
        """!: open the next session marked ! after the selected row on the right, and select it, or its issue."""
        issues_tab = view["tab"] == "issues"
        with lock:
            rows = tree(view["all"], view.get("roots", []), view.get("worktrees", {}))
            marks = {s["ref"]: mark_of(state_for(s), True) for s in view["all"] if s["isLive"] and not s["isCurrent"]}
            if issues_tab:
                # On the first visit the first row is selected, but selref isn't set yet.
                selected = items[view["sel"]]["ref"] if items else None
                # A fetch can swap in other issues at any moment, so the rows all come from these.
                issues = view["issues"]
                every = issue_rows(issues, view["query"])
                screen = [(x["ref"], [s["ref"] for s in issue_sessions(x)[1]] if x["row"] == "issue" else []) for x in every]
                found, issue, last = next_on_issues(screen, rows, marks, selected, view["jumped"][1])
            else:
                found = next_needing(rows, marks, view.get("selref"))
        if not found:
            view["msg"] = "No session needs you."
            return
        if issues_tab:
            view["selrefs"]["sessions"] = found["ref"]
            if issue:
                unfold_for(issue, issue_rows(issues, view["query"], view["folds"]))
                items = view["items"] = issue_rows(issues, view["query"], view["folds"])
                view["selref"], view["sel"] = issue, [x["ref"] for x in items].index(issue)
            view["jumped"] = (issue or selected, last)
        else:
            if found["ref"] not in {x["ref"] for x in items}:
                view["query"] = ""
                with lock:
                    items = view["items"] = shown()
            view["selref"], view["sel"] = found["ref"], [x["ref"] for x in items].index(found["ref"])
        more = sum(1 for m in marks.values() if m == "!") - 1
        rest = f"{more} more need you; ! goes on." if more else ""
        if not tmux_mode:
            view["msg"] = f"“{cut(found['title'], 40)}” needs you; it runs elsewhere. {rest}".strip()
            return
        view["msg"] = tmux_open(found) or rest
        reload()

    def switch_tab():
        view["selrefs"][view["tab"]] = view.get("selref")
        view["tab"] = "issues" if view["tab"] == "sessions" else "sessions"
        view["selref"], view["sel"], view["top"], view["query"] = view["selrefs"].get(view["tab"]), 0, 0, ""

    def step(stdscr):
        if True:
            check_popup()
            with lock:
                items = shown()
                # After a fetch another milestone can come first, which would fold the one you're in.
                if view["tab"] == "issues" and unfold_for(view.get("selref"), items):
                    items = shown()
                view["items"], view["items_tab"] = items, view["tab"]
                refs = [x["ref"] for x in items]
                ticket, ref, msg = view.get("want") or (None, None, None)
                if ref in refs:
                    view["selref"], view["want"] = ref, (ticket, None, msg)
                if ticket and asks["done"] >= ticket:
                    view.pop("want")
                    view["msg"] = msg or view["msg"]
                if view.get("selref") in refs:
                    view["sel"] = refs.index(view["selref"])
                view["sel"] = min(view["sel"], max(0, len(items) - 1))
                asked, view["question"] = view["question"], check_removal()
                draw(stdscr, items)
                if view["question"] and not asked:
                    # Keys pressed before the question showed mustn't answer it.
                    curses.flushinp()
                drawn = view["gen"]
            answers = []
            while True:
                ask = questions and questions.due(view.get("looks"), time.time())
                if ask:
                    os.write(sys.stdout.fileno(), ask)
                left = view["redraw_at"] - time.time()
                try:
                    ch = next_key(stdscr, max(1, min(POLL, int(left * 1000))) if left < float("inf") else POLL, answers)
                    break
                except KeyboardInterrupt:
                    if tmux_mode:
                        return
                    view["done"] = ("quit", None)
                    return
                except curses.error:
                    if follow(answers):
                        return
                    if tmux_mode and view["msg"] and time.time() - view.get("msg_at", 0) >= MESSAGE_FOR:
                        view["msg"] = ""
                        return
                    if view["gen"] != drawn or time.time() >= view["redraw_at"]:
                        return
            if time.time() >= view.get("keep_until", 0):
                view["msg"] = ""
            h, _ = stdscr.getmaxyx()
            cur = items[view["sel"]] if items else None
            if view["help"]:
                # The drawing keeps the scroll in range; any key that doesn't scroll goes back.
                page = max(1, h - 5)
                moves = {curses.KEY_DOWN: 1, "j": 1, curses.KEY_UP: -1, "k": -1, curses.KEY_NPAGE: page, " ": page,
                         curses.KEY_PPAGE: -page, "g": -view["help_top"], "G": 10 ** 6, curses.KEY_RESIZE: 0}
                if ch in moves:
                    view["help_top"] = max(0, view["help_top"] + moves[ch])
                else:
                    view["help"] = False
                return
            if view.get("picking"):
                return pick_key(stdscr, ch)
            if view["typing"] is not None:
                # Each key filters at once; ⏎ keeps the search, esc puts back the one from before.
                if ch in ("\n", "\r", curses.KEY_ENTER):
                    view["typing"] = None
                elif ch == "\x1b":
                    view["query"], view["typing"] = view["typing"], None
                elif ch in ("\x7f", "\b", curses.KEY_BACKSPACE):
                    view["query"] = view["query"][:-1]
                elif ch == "\x15":
                    view["query"] = ""
                elif ch in (curses.KEY_DOWN, curses.KEY_UP):
                    view["sel"] = max(0, min(len(items) - 1, view["sel"] + (1 if ch == curses.KEY_DOWN else -1)))
                elif isinstance(ch, str) and ch.isprintable():
                    view["query"] += ch
                else:
                    return
                view["sel"], view["top"] = (view["sel"], view["top"]) if ch in (curses.KEY_DOWN, curses.KEY_UP) else (0, 0)
                return
            if view["question"] and ch in ("y", "Y", "n", "N", "\x1b"):
                return answer_removal(ch)
            if ch == "\x1b" and view["removal"] and view["removal"]["stage"] == "check":
                view["msg"], view["removal"] = f"Gave up on removing {view['removal']['name']}.", None
                return
            if ch == "\t":
                return switch_tab()
            if view["tab"] == "issues" and not (ch in NAV or isinstance(ch, int) and ch not in (
                    curses.KEY_ENTER, curses.KEY_BACKSPACE, curses.KEY_DC, curses.KEY_LEFT, curses.KEY_RIGHT)):
                return issue_key(stdscr, ch, cur, items)
            if ch == "\x1b" and view["query"]:
                view["query"], view["sel"], view["top"] = "", 0, 0
            elif ch == "!":
                jump_to_needing(items)
            elif ch == "?":
                view["help"], view["help_top"] = True, 0
            elif ch in ("q", "\x1b") and not tmux_mode:
                view["done"] = ("quit", None)
                return
            elif ch == "q":
                view["msg"] = f"q is off in tmux; {prefix} [ hides the list"
            elif ch in (curses.KEY_DOWN, "j"):
                view["sel"] = min(len(items) - 1, view["sel"] + 1)
            elif ch in (curses.KEY_UP, "k"):
                view["sel"] = max(0, view["sel"] - 1)
            elif ch == curses.KEY_NPAGE:
                view["sel"] = min(len(items) - 1, view["sel"] + h - 5)
            elif ch == curses.KEY_PPAGE:
                view["sel"] = max(0, view["sel"] - (h - 5))
            elif ch in (curses.KEY_HOME, "g"):
                view["sel"] = 0
            elif ch in (curses.KEY_END, "G"):
                view["sel"] = max(0, len(items) - 1)
            elif ch in ("\n", "\r", curses.KEY_ENTER, "o", "n", "s", "w") and cur and not may_open(cur["cwd"]):
                return
            elif ch in ("\n", "\r", curses.KEY_ENTER, "o", "n") and cur:
                new = ch == "n" or cur["row"] != "session"
                if new and not (cur.get("cwd") and os.path.isdir(cur["cwd"])):
                    view["msg"] = "That folder is gone; t makes a worktree, s opens a shell."
                    return
                if not tmux_mode:
                    view["done"] = ("new" if new else "resume", cur)
                    return
                where = cur["title"] if cur["row"] == "worktree" else cur["project"]
                view["msg"] = tmux_open(cur, new=new) or ("Started a new session in " + where if new else "")
                reload(soon=new or not cur["isLive"])
            elif ch == "t" and cur:
                root = cur.get("root") or repo_root(cur.get("cwd"))
                if not root:
                    view["msg"] = f"{cur['project']} isn't a git repo; n starts Claude there."
                    return
                open_form(stdscr, root)
            elif ch == "x" and cur:
                if cur["row"] != "session":
                    view["msg"] = "x closes a session; pick one."
                    return
                if cur["isCurrent"]:
                    view["msg"] = "That's the session this list runs in."
                    return
                if not cur["isLive"]:
                    view["msg"] = "That session isn't running." if cur["isLive"] is False else f"Can't close it: it {why_kept(cur)}."
                    return
                if confirm(stdscr, items, f"Close “{cut(cur['title'], 36)}”? It stays resumable. y/n"):
                    view["msg"] = close_session(cur)
                    reload(soon=True)
                else:
                    view["msg"] = "Left running."
            elif ch == "s":
                if not tmux_mode:
                    subprocess.run(["open", "-a", "Terminal", cur["cwd"] if cur and cur.get("cwd") and os.path.isdir(cur["cwd"]) else str(HOME)])
                    view["msg"] = "Opened a Terminal window there."
                    return
                view["msg"] = tmux_open(cur, shell=True) or "Shell on the right: cd anywhere, then run claude."
                reload()
            elif ch == "w" and cur and cur["row"] == "session":
                try:
                    cmd_resume(cur, quiet=True)
                    view["msg"] = f"Opened in a new Terminal window: {cut(cur['title'], 50)}"
                except (subprocess.CalledProcessError, OSError) as e:
                    view["msg"] = f"Couldn't open Terminal: {e}"
            elif ch == " " and cur:
                if cur["row"] == "session":
                    view["marked"] ^= {cur["ref"]}
                view["sel"] = min(len(items) - 1, view["sel"] + 1)
            elif ch == "e":
                empty = {s["ref"] for s in items if s["row"] == "session" and s["messageCount"] == 0
                         and not why_kept(s)}
                view["marked"] |= empty
                view["msg"] = f"Marked {len(empty)} empty session(s). Press ⌫ to delete them."
            elif ch in (curses.KEY_BACKSPACE, curses.KEY_DC, "\x7f", "\b") and cur and cur["row"] == "worktree" and not view["marked"]:
                if view["removal"]:
                    view["msg"] = "One worktree at a time."
                    return
                sessions = view["all"]
                start_removal({"name": cur["title"], "cwd": cur["cwd"]}, "check", lambda: cleanup_plan(cur["cwd"], sessions, quiet_git))
            elif ch in (curses.KEY_BACKSPACE, curses.KEY_DC, "\x7f", "\b") and cur:
                if cur["row"] == "project" and not view["marked"]:
                    view["msg"] = "A project stays; ⌫ on a worktree or a session removes that."
                    return
                targets = [s for s in items if s["ref"] in view["marked"]] or [cur]
                blocked = [s for s in targets if why_kept(s)]
                unsure = [s for s in blocked if s["isLive"] is None and not s["isCurrent"]]
                todo = [s for s in targets if s not in blocked]
                if not todo:
                    view["msg"] = (f"Kept: it {why_kept(unsure[0])}." if unsure
                                   else "Running sessions and this session can't be deleted.")
                    return
                skipped = f" ({len(blocked)} running{' or may run' if unsure else ''}, skipped)" if blocked else ""
                one = f"“{cut(todo[0]['title'], 40)}”" if len(todo) == 1 else f"{len(todo)} sessions"
                # While you read the question, so the y finds them read.
                record_tokens([p for s in todo for p in s["paths"][:1]])
                if confirm(stdscr, items, f"Move {one} to the Trash{skipped}? y/n"):
                    done, errors = move_to_trash(todo)
                    view["marked"] -= {s["ref"] for s in todo}
                    reload()
                    view["msg"] = f"Moved {done} session(s) to the Trash." + (f" {errors[0]}" if errors else "")
                else:
                    view["msg"] = "Nothing trashed."
            elif ch == "/":
                view["typing"] = view["query"]
            elif ch == "r":
                view["msg"] = "Loading…"
                select_after(reload(), msg="Refreshed.")
            elif ch == curses.KEY_RESIZE:
                pass

    os.environ.setdefault("ESCDELAY", "25")
    if tmux_mode:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    done, job = curses.wrapper(run), view["removal"]
    if job and job["stage"] == "remove":
        # Its thread would end with walle, or with the Claude that takes its place, and leave the worktree half removed.
        print(f"Removing {job['name']}…", flush=True)
        job["thread"].join()
        signal.signal(signal.SIGINT, job["sigint"])
        print(" ".join(filter(None, job["out"])))
    return done
