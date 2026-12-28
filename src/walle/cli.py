"""Run Claude Code in tmux and git worktrees; list, resume and trash its sessions.

  walle                      open (or reattach) the workspace: the sessions list on the left, Claude on the right
  walle sessions             the sessions list on its own, in this terminal
  walle list [--json] [--project TEXT]
  walle resume ID [--print]
  walle trash ID... [--yes]
  walle prune [--empty] [--older-than 30d] [--project TEXT] [--yes]
  walle issues [--json]      your Linear cycle and the GitHub issues of the repos walle knows
  walle new [TICKET|name [title...]] [--type TYPE] [--branch NAME] [--no-start]
                             Claude in a worktree <repo>/.worktrees/<name> of the repo you're in
                             (created if needed); without a name or outside git, Claude right here
  walle clean NAME|PATH [--yes]
                             remove a worktree with its DerivedData and sessions (to the Trash);
                             its branch goes too if merged (also squashed) or its commits are on a remote
  walle sidebar              show or hide the list on the left of the current tmux window
  walle stop [--yes]         stop the workspace and every Claude and shell in it; the sessions stay resumable
  walle update               move walle's clone to the newest release
  walle uninstall [--yes]    remove walle and everything it left (to the Trash); your worktrees and sessions stay
  walle --version
  walle help                 the manual

ID is `claude:<uuid>` or a unique prefix of the uuid.
Trashed sessions go to the macOS Trash, so they can be restored from Finder.

Keys, worktrees and settings: walle help.
"""

import json
import os
import shlex
import sys
import time
from pathlib import Path

from .common import HOME, WalleError, parse_duration, sh_quote
from .sessions import all_sessions, cmd_resume, find, resume_command, table, trash, why_kept
from .workspace import (
    CLAUDE_MISSING, cmd_fit, cmd_sidebar, cmd_statusline, cmd_stop, cmd_tmux, reload_workspace, with_hooks
)

# Every session runs `_statusline` again and again: what it does not need is imported where it is used.

MANUAL = Path(__file__).resolve().parent / "data" / "walle.1"


def interactive():
    if not sys.stdout.isatty():
        return table(all_sessions())
    from .tui import tui
    picked = tui()
    if not picked:
        return
    what, s = picked
    if what in ("new", "start"):
        return start_claude(s["cwd"], s.get("label"), s.get("prompt"))
    command, cwd = resume_command(s)
    if s["cwd"] and not cwd:
        print(f"note: {s['cwd']} no longer exists; starting from your home folder", file=sys.stderr)
    os.chdir(cwd or HOME)
    if s.get("kind") == "background" and s["isLive"]:
        argv = ["claude", "attach", s["id"]]
    else:
        argv = ["claude", "--resume", s["id"]]
    print(f"$ cd {cwd or HOME} && {shlex.join(argv)}")
    exec_claude(with_hooks(argv))


def start_claude(cwd, label=None, prompt=None):
    """Replace walle with a new Claude session in cwd, named label, prompt its first message."""
    cwd = cwd if cwd and os.path.isdir(cwd) else str(HOME)
    argv = ["claude", "-n", label] if label else ["claude"]
    tail = [prompt] if prompt else []
    os.chdir(cwd)
    print(f"$ cd {sh_quote(cwd)} && {shlex.join(argv + tail)}")
    exec_claude(with_hooks(argv) + tail)


def exec_claude(argv):
    try:
        os.execvp(argv[0], argv)
    except FileNotFoundError:
        raise SystemExit(CLAUDE_MISSING)


def cmd_new(words, no_start, kind=None, branch=None):
    from .worktrees import create_worktree, parse_spec, repo_root, ticket_prompt
    here = os.getcwd()
    if not words:
        if no_start:
            raise SystemExit("walle: --no-start needs a ticket or name")
        return start_claude(here)
    root = repo_root(here)
    if not root:
        print("walle: not in a git repo, so no worktree; starting Claude here", file=sys.stderr)
        return start_claude(here, " ".join(words))
    spec = parse_spec(" ".join(words))
    target = os.path.join(root, ".worktrees", spec["name"]) if spec else None
    existed = bool(target) and os.path.isdir(target)
    try:
        wt, label, notes = create_worktree(root, " ".join(words), kind, branch)
    except WalleError as e:
        raise SystemExit(f"walle: {e}")
    fresh = not existed and wt == target
    print(f"{wt.replace(str(HOME), '~')}: " + " ".join(notes))
    if not no_start:
        start_claude(wt, label, ticket_prompt(spec["ticket"], root) if fresh else None)


def cmd_issues(as_json):
    from .issues import days_until, due_in, known_repos, load_cache, progress, refresh, rows, until
    cache = refresh(known_repos(all_sessions()), load_cache())
    if as_json:
        json.dump(cache["sources"], sys.stdout)
        return print()
    found = rows(cache)
    if not found:
        print("No issues: store a Linear key or use a repo with a GitHub remote (walle help, ISSUES).")
    pad = "  "
    for r in found:
        if r["row"] == "heading":
            pad = "  "
            ends = f"  {until(r['ends'])}" if r.get("ends") else ""
            error = f"  ({r['error']})" if r.get("error") else ""
            print(f"\n\033[1m{r['title']}\033[0m  {r['note']}{ends}{error}")
        elif r["row"] == "milestone":
            pad = "    "
            due = due_in(days_until(r["due"])) if r.get("due") else ""
            print("  " + "  ".join(filter(None, [f"\033[1m{r['title']}\033[0m", due, progress(r)])))
        else:
            print(f"{pad}{r['label']:<12} {r['status'][:12]:<12} {r['title'][:70]}")


def cmd_clean(target, yes):
    from .worktrees import cleanup_plan, do_cleanup, inside, repo_root
    folder = target if os.path.isdir(target) and ("/" in target or target in (".", "..")) else None
    if not folder:
        root = repo_root(os.getcwd())
        if not root:
            raise SystemExit("walle: run it inside the repo, or pass the worktree's path")
        folder = os.path.join(root, ".worktrees", target)
    try:
        plan = cleanup_plan(os.path.abspath(folder), all_sessions())
    except WalleError as e:
        raise SystemExit(f"walle: {e}")
    print(plan["summary"])
    for c in plan["caches"]:
        print(f"  DerivedData {c}")
    for s in plan["sessions"]:
        print(f"  session {s['ref']}  {s['title'][:60]}")
    if not yes and input("[y/N] ").strip().lower() != "y":
        return print("Kept it.")
    try:
        print(do_cleanup(plan))
    except WalleError as e:
        raise SystemExit(f"walle: {e}")
    if inside(os.environ.get("PWD", ""), plan["wt"]):
        print(f"Your shell is still in the removed folder: cd {sh_quote(plan['root'])}")


def ask_yes(question):
    try:
        return input(question).strip().lower() == "y"
    except EOFError:
        print()
        return False


def cmd_update():
    from .update import update
    try:
        message, moved = update(ask=ask_yes if sys.stdin.isatty() else None)
    except WalleError as e:
        raise SystemExit(f"walle: {e}")
    print(message)
    if moved and reload_workspace():
        print("Restarted the list and reloaded the tmux settings; your Claudes keep running.")


def main():
    if len(sys.argv) == 1:
        return cmd_tmux()
    if sys.argv[1] == "--version":
        from .update import version
        return print(f"walle {version()}")
    if sys.argv[1] == "_statusline":
        # Claude's status line in walle's tmux (with_hooks passes it); not for typing.
        return cmd_statusline()
    import argparse
    if sys.argv[1] == "_worktree":
        # The new-worktree popup the list opens; not for typing.
        wp = argparse.ArgumentParser(prog="walle _worktree")
        wp.add_argument("root")
        wp.add_argument("--pane", required=True)
        wp.add_argument("--result", required=True)
        wp.add_argument("--preset")
        a = wp.parse_args(sys.argv[2:])
        from .popup import popup_main
        return popup_main(a.root, a.pane, a.result, json.loads(a.preset) if a.preset else None)
    ap = argparse.ArgumentParser(prog="walle", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--json", action="store_true")
    p.add_argument("--project")
    p = sub.add_parser("resume")
    p.add_argument("id")
    p.add_argument("--print", action="store_true", help="print the command instead of opening Terminal")
    p = sub.add_parser("trash")
    p.add_argument("ids", nargs="+")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("prune")
    p.add_argument("--empty", action="store_true", help="sessions without a single prompt")
    p.add_argument("--older-than")
    p.add_argument("--project")
    p.add_argument("--yes", action="store_true", help="trash them; without it, only print")
    p = sub.add_parser("issues", help="your Linear cycle and the GitHub issues of the repos walle knows")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("new", help="Claude in a worktree <repo>/.worktrees/<name> of this repo (plain Claude without a name)")
    p.add_argument("words", nargs="*", metavar="TICKET|name [title]")
    p.add_argument("--type", help="type of a new branch (feature, bugfix…); the first of WALLE_BRANCH_TYPES by default")
    p.add_argument("--branch", help="the branch to use or create, instead of looking for one")
    p.add_argument("--no-start", action="store_true", help="only prepare the worktree")
    p = sub.add_parser("clean", help="remove a worktree with its DerivedData, sessions and (if merged) branch")
    p.add_argument("target", metavar="NAME|PATH")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("sessions", help="the sessions list on its own, in this terminal")
    sp = sub.add_parser("sidebar", help="show or hide the list on the left of the current tmux window (^A [)")
    sp.add_argument("window", nargs="?", help="tmux window id; the current one by default")
    sub.add_parser("fit", help="set the list back to its width and hidden windows to the size beside it (tmux runs it)")
    p = sub.add_parser("stop", help="stop the workspace and everything running in it; sessions stay resumable")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("update", help="move walle's clone to the newest release")
    p = sub.add_parser("uninstall", help="remove walle and everything it left; your worktrees and sessions stay")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("help", help="the manual: keys, worktrees and settings")
    a = ap.parse_args()

    if a.cmd == "help":
        # A path, so man shows this copy without it being on MANPATH.
        os.execvp("man", ["man", str(MANUAL)])
    if a.cmd == "sessions":
        return interactive()
    if a.cmd == "sidebar":
        return cmd_sidebar(a.window)
    if a.cmd == "fit":
        return cmd_fit()
    if a.cmd == "new":
        return cmd_new(a.words, a.no_start, a.type, a.branch)
    if a.cmd == "clean":
        return cmd_clean(a.target, a.yes)
    if a.cmd == "stop":
        return cmd_stop(a.yes)
    if a.cmd == "update":
        return cmd_update()
    if a.cmd == "uninstall":
        from .uninstall import cmd_uninstall
        return cmd_uninstall(a.yes)

    if a.cmd == "issues":
        return cmd_issues(a.json)
    if a.cmd == "list":
        sessions = all_sessions(a.project)
        if a.json:
            json.dump(sessions, sys.stdout)
            print()
        else:
            table(sessions)
    elif a.cmd == "resume":
        cmd_resume(find(all_sessions(), a.id), a.print)
    elif a.cmd == "trash":
        sessions = all_sessions()
        trash([find(sessions, i) for i in a.ids], a.yes)
    elif a.cmd == "prune":
        if not (a.empty or a.older_than):
            raise SystemExit("walle: prune needs --empty and/or --older-than")
        cutoff = time.time() * 1000 - parse_duration(a.older_than) * 1000 if a.older_than else None
        picked = [s for s in all_sessions(a.project)
                  if (not a.empty or s["messageCount"] == 0) and (cutoff is None or s["lastActivity"] < cutoff)]
        if not a.yes:
            todo = [s for s in picked if not why_kept(s)]
            table(todo, empty_worktrees=False)
            kept = f" {len(picked) - len(todo)} running or may run, kept." if len(todo) < len(picked) else ""
            print(f"\n{len(todo)} session(s) would be trashed.{kept} Add --yes to trash them.")
        else:
            trash(picked, yes=True)
