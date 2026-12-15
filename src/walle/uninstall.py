"""`walle uninstall`: remove walle and everything it left on this machine. Files go to the Trash; your worktrees in
other repos and your Claude sessions stay."""

import os
import shlex
import shutil
import subprocess
from pathlib import Path

from .common import HOME, WalleError
from .issues import LINEAR_KEY, known_repos, run
from .sessions import all_sessions
from .statelog import STATE
from .update import CLONE, is_clone
from .workspace import describe_panes, in_tmux, tmux, workspace_panes
from .worktrees import git, repo_root

CACHE = HOME / ".cache" / "walle"
CONFIG = HOME / ".config" / "walle"
EXCLUDES = ("/.worktrees/", "/vendor/bundle")
INTERNAL = ("WALLE_BIN", "WALLE_HOOKS")


def inside(path, folder):
    path, folder = os.path.realpath(path), os.path.realpath(folder)
    return path == folder or path.startswith(folder.rstrip("/") + "/")


def short(path):
    p, home = str(path), str(HOME)
    return "~" + p[len(home):] if p == home or p.startswith(home + "/") else p


def to_trash(path):
    r = subprocess.run(["/usr/bin/trash", str(path)], capture_output=True, text=True)
    if r.returncode:
        raise WalleError((r.stderr or r.stdout).strip()[:200] or "trash failed")


def has_key():
    # Without -w it reads only the item's attributes, so the keychain never asks.
    r = run(["security", "find-generic-password", "-s", LINEAR_KEY])
    return bool(r) and r.returncode == 0


def delete_key():
    # One item per call; there can be several with the same service.
    deleted = 0
    while deleted < 10:
        r = run(["security", "delete-generic-password", "-s", LINEAR_KEY])
        if not r or r.returncode:
            break
        deleted += 1
    if not deleted:
        raise WalleError("security delete-generic-password refused")


def walle_config(cwd, scope):
    """[(key, value)] of the walle.* settings in one git config file: --local in a repo, or --global."""
    r = git(cwd, "config", scope, "-z", "--get-regexp", r"^walle\.", timeout=10)
    if r.returncode:
        return []
    return [tuple(entry.partition("\n")[::2]) for entry in r.stdout.split("\0") if entry]


def unset_config(cwd, scope, keys):
    kept = [key for key in dict.fromkeys(keys) if git(cwd, "config", scope, "--unset-all", key, timeout=10).returncode]
    # Unsetting leaves an empty [walle] behind.
    git(cwd, "config", scope, "--remove-section", "walle", timeout=10)
    if kept:
        raise WalleError(f"git config kept {' '.join(kept)}")


def exclude_file(root):
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir", timeout=10).stdout.strip()
    return Path(common) / "info" / "exclude" if common else None


def drop_excludes(path):
    # Every other byte stays as it was: line endings, and text that isn't UTF-8.
    with open(path, newline="", errors="surrogateescape") as f:
        lines = f.read().splitlines(keepends=True)
    with open(path, "w", newline="", errors="surrogateescape") as f:
        f.write("".join(line for line in lines if line.rstrip("\r\n") not in EXCLUDES))


def worktrees_in(root):
    try:
        return sum(1 for p in (Path(root) / ".worktrees").iterdir() if p.is_dir())
    except OSError:
        return 0


def repo_leftovers(roots, clone=None):
    """What walle wrote into each repo: its git config and its lines in .git/info/exclude."""
    out = []
    for root in sorted(set(roots)):
        if clone and inside(root, clone):
            continue
        exclude = exclude_file(root)
        try:
            lines = [x for x in exclude.read_text(errors="surrogateescape").splitlines() if x in EXCLUDES] if exclude else []
        except OSError:
            lines = []
        config = walle_config(root, "--local")
        if config or lines:
            out.append({"root": root, "config": config, "exclude": exclude, "lines": lines,
                        "worktrees": worktrees_in(root) if lines else 0})
    return out


def install_root(clone=CLONE):
    """The clone walle runs from; its main checkout when this runs from one of its worktrees."""
    return Path(os.path.realpath(repo_root(str(clone)) or clone))


def links(clone):
    """Every `walle` on PATH that's a link to this clone's launcher."""
    launcher = os.path.realpath(clone / "walle")
    out, seen = [], set()
    for folder in os.environ.get("PATH", "").split(os.pathsep):
        if not folder or os.path.realpath(folder) in seen:
            continue
        seen.add(os.path.realpath(folder))
        p = Path(folder).expanduser() / "walle"
        if p.is_symlink() and os.path.realpath(p) == launcher:
            out.append(p)
    return out


def clone_notes(clone):
    """The work in the clone that goes to the Trash with it."""
    notes = []
    ahead = git(clone, "rev-list", "--count", "--branches", "--not", "--remotes", timeout=10).stdout.strip()
    if ahead.isdigit() and int(ahead):
        notes.append(f"{ahead} commit(s) on no remote")
    if git(clone, "status", "--porcelain", timeout=10).stdout.strip():
        notes.append("local changes")
    listed = git(clone, "worktree", "list", "--porcelain", timeout=10).stdout
    worktrees = sum(line.startswith("worktree ") for line in listed.splitlines()) - 1
    if worktrees > 0:
        notes.append(f"{worktrees} worktree(s)")
    stashes = len(git(clone, "stash", "list", timeout=10).stdout.splitlines())
    if stashes:
        notes.append(f"{stashes} stash(es)")
    return notes


def package_note(path=Path(__file__).resolve()):
    if "/Cellar/walle/" in str(path):
        return "Now remove walle itself: brew uninstall walle"
    return "Now remove walle itself the way you installed it."


def running_panes():
    try:
        return workspace_panes()
    except OSError:  # no tmux, so no workspace to stop
        return None


def plan(repos=None, clone=CLONE):
    had_cache = CACHE.exists()
    if repos is None:
        repos = known_repos(all_sessions()).values()
        # Reading the sessions writes walle's index; one written just now isn't a leftover.
        if not had_cache:
            shutil.rmtree(CACHE, ignore_errors=True)
    clone = install_root(clone) if is_clone(clone) else None
    return {
        "panes": running_panes(),
        "repos": repo_leftovers(repos, clone),
        "global": walle_config(HOME, "--global"),
        "key": has_key(),
        "config": CONFIG if CONFIG.exists() else None,
        "cache": CACHE if CACHE.exists() else None,
        "state": STATE if STATE.exists() else None,
        "links": links(clone) if clone else [],
        "clone": clone,
        "clone_notes": clone_notes(clone) if clone else [],
        "package": None if clone else package_note(),
        "env": sorted(k for k in os.environ if k.startswith("WALLE_") and k not in INTERNAL),
    }


def describe(p):
    """[(what, details)], one row per thing to remove."""
    rows = []
    if p["panes"] is not None:
        rows.append(("workspace", f"stop it with its {describe_panes(p['panes'])}; the sessions stay resumable"))
    for r in p["repos"]:
        for key, value in r["config"]:
            rows.append(("git config", f"{short(r['root'])}  {key} {shlex.quote(value)}"))
        if r["lines"]:
            left = f"  its {r['worktrees']} worktree(s) then show in git status" if r["worktrees"] else ""
            rows.append(("git exclude", f"{short(r['root'])}  {' '.join(r['lines'])}{left}"))
    for key, value in p["global"]:
        rows.append(("git config", f"global  {key} {shlex.quote(value)}"))
    if p["key"]:
        rows.append(("keychain", f"your Linear key ({LINEAR_KEY})"))
    if p["config"]:
        rows.append(("settings", f"{short(p['config'])} to the Trash"))
    if p["cache"]:
        rows.append(("cache", f"{short(p['cache'])} to the Trash"))
    if p["state"]:
        rows.append(("state log", f"{short(p['state'])} to the Trash"))
    for link in p["links"]:
        rows.append(("link", short(link)))
    if p["clone"]:
        notes = f" with its {', '.join(p['clone_notes'])}" if p["clone_notes"] else ""
        rows.append(("clone", f"{short(p['clone'])} to the Trash{notes}"))
    return rows


def remove(p):
    """Remove everything in the plan, the workspace first so the list can't write its cache again and the clone last.
    Returns (what was done, what failed); one failure doesn't stop the rest."""
    done, failed = [], []

    def step(what, action):
        try:
            action()
            done.append(what)
        except (WalleError, OSError) as e:
            failed.append(f"{what}: {e}")

    def kill():
        r = tmux("kill-server")
        if r.returncode:
            raise WalleError((r.stderr or r.stdout).strip()[:120] or "tmux kill-server failed")

    if p["panes"] is not None:
        step("stopped the workspace", kill)
    for r in p["repos"]:
        if r["config"]:
            step(f"git config in {short(r['root'])}", lambda r=r: unset_config(r["root"], "--local", [k for k, _ in r["config"]]))
        if r["lines"]:
            step(f"git exclude in {short(r['root'])}", lambda r=r: drop_excludes(r["exclude"]))
    if p["global"]:
        step("global git config", lambda: unset_config(HOME, "--global", [k for k, _ in p["global"]]))
    if p["key"]:
        step("the Linear key", delete_key)
    if p["config"]:
        step(f"{short(p['config'])} to the Trash", lambda: to_trash(p["config"]))
    for link in p["links"]:
        step(f"link {short(link)}", lambda link=link: os.unlink(link))
    # Late, so a pane still exiting after kill-server is less likely to write them again.
    if p["cache"]:
        step(f"{short(p['cache'])} to the Trash", lambda: to_trash(p["cache"]))
    if p["state"]:
        step(f"{short(p['state'])} to the Trash", lambda: to_trash(p["state"]))
    if p["clone"]:
        step(f"{short(p['clone'])} to the Trash", lambda: to_trash(p["clone"]))
    return done, failed


def cmd_uninstall(yes):
    if in_tmux():
        raise SystemExit("walle: uninstall stops the workspace it would run in; run it from a terminal outside walle")
    p = plan()
    rows = describe(p)
    if rows:
        width = max(len(what) for what, _ in rows)
        print("walle uninstall removes:")
        for what, details in rows:
            print(f"  {what:<{width}}  {details}")
        print("Your worktrees in other repos and your Claude sessions stay.")
        if not yes and input("Uninstall walle? [y/N] ").strip().lower() != "y":
            return print("Kept walle.")
        done, failed = remove(p)
        if done:
            print("Removed: " + ", ".join(done) + ".")
        for f in failed:
            print(f"Couldn't remove {f}")
        if any("to the Trash" in d for d in done):
            print("Finder can put anything back from the Trash.")
    else:
        print("walle left nothing on this machine.")
    if p["package"]:
        print(p["package"])
    if p["env"]:
        print(f"Your shell still sets {' '.join(p['env'])}; remove them from your shell profile.")
    if p["clone"] and not p["clone"].exists() and os.environ.get("PWD") and inside(os.environ["PWD"], p["clone"]):
        print("Your shell is still in the removed folder: cd ~")
