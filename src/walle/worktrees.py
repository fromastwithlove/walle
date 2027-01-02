"""Git worktrees per ticket: creating them and cleaning them up with their caches and sessions."""

import hashlib
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path

from .common import HOME, WalleError, size
from .sessions import move_to_trash, unread_in, why_kept


def git(cwd, *args, timeout=120):
    try:
        return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(args, 124, "", f"git {args[0]} timed out")


def quiet_git(root, *args, timeout=30):
    """git() for the background. Where it would ask for a password it fails instead: in a session of its own neither
    git nor ssh has a terminal, and the settings rule out the windows they would open."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "", "SSH_ASKPASS_REQUIRE": "never", "LC_ALL": "C"}
    with subprocess.Popen(["git", "-C", root, "-c", "credential.interactive=false", *args], stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", env=env,
                          start_new_session=True) as p:
        try:
            out, err = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            # The whole group, so its ssh goes too; not SIGKILL, which would leave git's lock files behind.
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:  # git is done already, and only something it left behind still holds its output
                pass
            return subprocess.CompletedProcess(args, 124, "", f"git {args[0]} timed out")
    return subprocess.CompletedProcess(args, p.returncode, out, err)


def repo_root(path):
    """Main checkout of the repo that path is in (from a worktree too), or None outside git."""
    if not path or not os.path.isdir(path):
        return None
    r = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir", timeout=10)
    common = Path(r.stdout.strip()) if r.returncode == 0 else None
    return str(common.parent) if common and common.name == ".git" else None


def xcode_container(folder):
    """The workspace Xcode opens in folder, else its project, else None."""
    for pattern in ("*.xcworkspace", "*.xcodeproj"):
        found = sorted(Path(folder).glob(pattern))
        if found:
            return found[0]
    return None


def derived_data_root():
    if os.environ.get("WALLE_DERIVED_DATA_ROOT"):
        return Path(os.environ["WALLE_DERIVED_DATA_ROOT"]).expanduser()
    try:
        r = subprocess.run(["defaults", "read", "com.apple.dt.Xcode", "IDECustomDerivedDataLocation"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            return Path(r.stdout.strip()).expanduser()
    except (OSError, subprocess.TimeoutExpired):
        pass
    return HOME / "Library" / "Developer" / "Xcode" / "DerivedData"


def xcode_folder(container):
    """The DerivedData folder Xcode and xcodebuild use for a workspace or project: its name, then its path's MD5 as
    two halves of 14 base-26 letters."""
    digest = hashlib.md5(str(container).encode()).digest()
    letters = ""
    for half in (digest[:8], digest[8:]):
        n, part = int.from_bytes(half, "big"), ""
        for _ in range(14):
            n, r = divmod(n, 26)
            part = chr(ord("a") + r) + part
        letters += part
    return derived_data_root() / f"{Path(container).stem}-{letters}"


def walle_derived_data(root, name):
    """The DerivedData folder older walle versions pointed fastlane at for worktree `name` of `root`."""
    return derived_data_root() / f"walle-{Path(root).name}-{name}"


def inside(path, folder):
    if not path or not folder:
        return False
    for a, b in ((path, folder), (os.path.realpath(path), os.path.realpath(folder))):
        b = b.rstrip("/")
        if a == b or a.startswith(b + "/"):
            return True
    return False


BRANCH_TYPES = ["feature", "bugfix", "hotfix", "chore", "release"]
TICKET_PROMPT = "Read ticket {ticket} and sum up what it asks for. Don't change any code yet."
# Apple's title style keeps these lowercase unless they're the first or last word.
MINOR_WORDS = {"a", "an", "the", "and", "but", "or", "nor", "for", "so", "yet", "as", "at", "by", "in", "of", "off",
               "on", "to", "up", "via", "from", "into", "onto", "over", "with"}
TICKET_AT_START = re.compile(r"^([A-Z][A-Z0-9_]*-\d+)(?:-(.*))?$", re.I)


def branch_types(root=None):
    """The branch types to offer, the default first: git config walle.branchTypes, then $WALLE_BRANCH_TYPES."""
    text = git(root, "config", "--get", "walle.branchTypes", timeout=10).stdout if root else ""
    types = [t.strip("/") for t in re.split(r"[\s,]+", text.strip() or os.environ.get("WALLE_BRANCH_TYPES", ""))]
    return [t for t in types if t] or list(BRANCH_TYPES)


def clean_name(text):
    """Text as it may go into a folder or branch name: letters, digits, - and _; spaces become -, never two in a row."""
    text = re.sub(r"[^A-Za-z0-9_-]", "", re.sub(r"\s+", "-", text))
    return re.sub(r"-{2,}", "-", text).lstrip("-")


def branch_rest(text, ticket=None):
    """The branch name after its type: lowercase, except the ticket it starts with."""
    text = clean_name(text).lower()
    if ticket and text.upper().startswith(ticket):
        text = ticket + text[len(ticket):]
    return text


def clean_branch(text, ticket=None):
    """A whole branch name as typed: what clean_name allows plus / between parts; lowercase except the ticket."""
    text = re.sub(r"[^A-Za-z0-9_/-]", "", re.sub(r"\s+", "-", text))
    text = re.sub(r"-{2,}", "-", re.sub(r"/{2,}", "/", text)).lower()
    if ticket:
        text = re.sub(rf"(?<![a-z0-9]){re.escape(ticket.lower())}(?!\d)", ticket, text)
    return text


def parse_spec(spec):
    """"ABC-123 login screen" or "try new parser" -> folder name, ticket, branch name after its type."""
    text = clean_name(spec).strip("-_")
    if not text:
        return None
    m = TICKET_AT_START.match(text)
    if m:
        ticket, title = m.group(1).upper(), (m.group(2) or "").strip("-_")
        return {"name": ticket, "ticket": ticket, "branch": branch_rest(f"{ticket}-{title}" if title else ticket, ticket)}
    name = text.lower()[:40].rstrip("-_")
    return {"name": name, "ticket": None, "branch": name}


def title_case(words):
    """Apple's title-style capitalization; words that aren't all lowercase (API, iOS, 2024) stay as they are."""
    last = len(words) - 1
    return [w if not w.islower() or (w in MINOR_WORDS and 0 < i < last) else w[0].upper() + w[1:]
            for i, w in enumerate(words)]


def session_label(branch, ticket=None):
    """The Claude session's name from its branch: "ABC-123: Fix Crash on Login", "ABC-123" or "Try New Parser"."""
    last = branch.rsplit("/", 1)[-1]
    if ticket:
        last = re.sub(rf"(?<![A-Za-z0-9]){re.escape(ticket)}(?!\d)", "", last, flags=re.I)
    title = " ".join(title_case([w for w in re.split(r"[-_]+", last) if w]))
    if ticket:
        return f"{ticket}: {title}" if title else ticket
    return title or branch


def ticket_prompt(ticket, root=None, number=None):
    """Claude's first message in a new ticket worktree: git config walle.ticketPrompt, else $WALLE_TICKET_PROMPT
    ("" turns it off), else the default. {ticket} is ABC-123 (or an issue's URL), {number} only its 123."""
    config = git(root, "config", "--get", "walle.ticketPrompt", timeout=10) if root else None
    text = config.stdout.rstrip("\n") if config and config.returncode == 0 else os.environ.get("WALLE_TICKET_PROMPT", TICKET_PROMPT)
    if not ticket or not text.strip():
        return None
    return text.replace("{ticket}", ticket).replace("{number}", str(number or ticket.rsplit("-", 1)[-1]))


def add_exclude(root, line):
    """Ignore `line` in this clone only (.git/info/exclude is shared by all its worktrees, never committed)."""
    common = git(root, "rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip()
    path = Path(common) / "info" / "exclude"
    text = path.read_text() if path.exists() else ""
    if line not in text.splitlines():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + ("\n" if text and not text.endswith("\n") else "") + line + "\n")


def has_origin(root):
    return "origin" in git(root, "remote", timeout=10).stdout.split()


def origin_settings(root):
    """origin's fetch settings that write under refs/remotes/origin/, with those that leave branches out; [] when none
    writes there. The others can write, and with --prune delete, your own branches and tags."""
    settings = git(root, "config", "--get-all", "remote.origin.fetch", timeout=10).stdout.splitlines()
    own = [s for s in settings if s.partition(":")[2].startswith("refs/remotes/origin/")]
    return own and own + [s for s in settings if s.startswith("^")]


def fetch_origin(root, run=git):
    """True when origin was fetched (through run: git or quiet_git), False when that failed, None without an origin or
    a setting for its refs."""
    settings = origin_settings(root)
    if not settings:
        return None
    # Named even when they're all there is: without them, fetch.pruneTags deletes your own tags. A submodule would be
    # pruned by its own settings.
    if run(root, "fetch", "-q", "--prune", "--no-recurse-submodules", "--refmap=", "origin", *settings, timeout=60).returncode:
        return False
    # Git sets a missing origin/HEAD itself, but not when the settings are named.
    if base_of(root) == "HEAD" and git(root, "config", "remote.origin.followRemoteHEAD", timeout=10).stdout.strip() != "never":
        run(root, "remote", "set-head", "origin", "--auto", timeout=60)
    return True


def prune_deleted(root):
    """Drop origin's refs of checked-out branches that were deleted there, once its default branch is fetched to see if
    they're merged; True when it dropped any. A dry run asks: it gets only those branches from the host (ls-remote gets
    all). The other refs stay, as moving them unseen would defeat `git push --force-with-lease`."""
    refs = quiet_git(root, "for-each-ref", "--format=%(refname)%09%(objectname)%09%(symref)%09%(upstream)%09"
                     "%(upstream:remotename)%09%(upstream:remoteref)%09%(worktreepath)", "refs/heads", "refs/remotes/origin").stdout
    rows = [line.split("\t", 6) for line in refs.splitlines()]
    default = next((target for ref, _, target, *_ in rows if ref == "refs/remotes/origin/HEAD"), "")
    known = {ref: commit for ref, commit, target, *_ in rows
             if ref.startswith("refs/remotes/origin/") and not target and ref != default}
    branches = {there: upstream for _, _, _, upstream, remote, there, folder in rows
                if folder and remote == "origin" and upstream in known}
    if not default or not branches or git(root, "config", "--type=bool", "walle.checkOrigin", timeout=10).stdout.strip() == "false":
        return False
    fetch = ("fetch", "-q", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head", "--no-auto-maintenance",
             "--refmap=")
    dropped = False
    while branches:
        # Git names only the first one missing.
        missing = re.search(r"couldn't find remote ref (\S+)", quiet_git(root, *fetch, "--dry-run", "origin", *branches).stderr)
        upstream = missing and branches.pop(missing[1], None)
        if not upstream:
            break
        if not dropped and quiet_git(root, *fetch, *(f"--refmap={s}" for s in origin_settings(root)), "origin",
                                     default.replace("refs/remotes/origin/", "refs/heads/", 1), timeout=300).returncode:
            break
        dropped = git(root, "update-ref", "-d", upstream, known[upstream], timeout=10).returncode == 0 or dropped
    return dropped


def base_of(root):
    """Where a new branch starts: origin's default branch, or HEAD without one."""
    return git(root, "symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD", timeout=10).stdout.strip() or "HEAD"


def checked_out(root):
    """branch -> folder of every checkout of the repo, the main one included."""
    out, folder = {}, None
    for line in git(root, "worktree", "list", "--porcelain", timeout=10).stdout.splitlines():
        if line.startswith("worktree "):
            folder = line[9:]
        elif line.startswith("branch refs/heads/"):
            out[line[18:]] = folder
    return out


def read_refs(root):
    """The repo's branches at once: {"local", "remote" (origin's, without origin/), "base" (as base_of), "where"
    (as checked_out)}. Origin's are only as fresh as the last fetch."""
    refs = {"local": [], "remote": [], "base": "HEAD", "where": checked_out(root)}
    out = git(root, "for-each-ref", "--format=%(refname) %(symref)", "refs/heads", "refs/remotes/origin", timeout=10).stdout
    for line in out.splitlines():
        ref, target = line.split(" ", 1)
        if ref == "refs/remotes/origin/HEAD":
            refs["base"] = target.replace("refs/remotes/", "", 1) or "HEAD"
        elif ref.startswith("refs/heads/"):
            refs["local"].append(ref[11:])
        else:
            refs["remote"].append(ref[20:])
    return refs


def branch_entry(refs, name):
    """{"name", "remote" (to track, or None), "worktree" (where it's checked out, or None)} of a branch that exists,
    a local one before origin's, else None."""
    if name in refs["local"]:
        return {"name": name, "remote": None, "worktree": refs["where"].get(name)}
    return {"name": name, "remote": f"origin/{name}", "worktree": None} if name in refs["remote"] else None


def matching(refs, spec):
    """The branches that belong to spec, local ones first, as branch_entry gives them."""
    if spec["ticket"]:
        hit = re.compile(rf"(?<![A-Za-z0-9]){re.escape(spec['ticket'])}(?!\d)", re.I).search
    else:
        hit = lambda b: b.rsplit("/", 1)[-1] == spec["branch"]
    return [branch_entry(refs, b) for b in dict.fromkeys(filter(hit, refs["local"] + refs["remote"]))]


def lookup(root, spec):
    return matching(read_refs(root), spec)


def valid_branch(root, name):
    return git(root, "check-ref-format", "--branch", name, timeout=10).returncode == 0


def branch_of(folder):
    return git(folder, "branch", "--show-current", timeout=10).stdout.strip()


def copy_local_files(root, wt):
    """Bring over the gitignored files a worktree needs: Claude's local settings and whatever .worktreeinclude lists."""
    wanted = [".claude/settings.local.json"]
    include = Path(root) / ".worktreeinclude"
    if include.is_file():
        r = git(root, "ls-files", "--others", "--ignored", f"--exclude-from={include}")
        wanted += r.stdout.splitlines()
    copied = 0
    for rel in dict.fromkeys(wanted):
        src, dst = Path(root) / rel, Path(wt) / rel
        if src.is_file() and not dst.exists():
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            copied += 1
    return copied


def link_bundle(root, wt):
    """Share the main checkout's gems, a git-ignored vendor/bundle, instead of a bundle install in each worktree."""
    src, dst = Path(root) / "vendor" / "bundle", Path(wt) / "vendor" / "bundle"
    if not src.is_dir() or dst.exists() or dst.is_symlink():
        return False
    if git(root, "check-ignore", "-q", "vendor/bundle").returncode != 0:
        return False
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.symlink_to(src)
    # A link isn't a directory to git, so a `vendor/bundle/` rule doesn't ignore it.
    if git(wt, "check-ignore", "-q", "vendor/bundle").returncode != 0:
        add_exclude(root, "/vendor/bundle")
    return True


def add_worktree(root, spec, branch, notes, base=None):
    """git worktree add <root>/.worktrees/<name> with branch: a branch_entry, or the name of a new branch,
    which starts from base (default: base_of)."""
    wt = Path(root) / ".worktrees" / spec["name"]
    if isinstance(branch, str):
        name = branch
        if git(root, "rev-parse", "-q", "--verify", f"refs/heads/{name}").returncode == 0:
            args = [str(wt), name]
            notes.append(f"Branch {name} (it already existed).")
        elif git(root, "rev-parse", "-q", "--verify", f"refs/remotes/origin/{name}").returncode == 0:
            args = ["--track", "-b", name, str(wt), f"origin/{name}"]
            notes.append(f"Branch {name}, tracking origin/{name}.")
        else:
            if base and git(root, "rev-parse", "-q", "--verify", f"{base}^{{commit}}").returncode:
                raise WalleError(f"No branch, tag or commit {base} to start from.")
            base = base or base_of(root)
            args = ["--no-track", "-b", name, str(wt), base]
            notes.append(f"New branch {name} from {base}.")
    elif branch["remote"]:
        name = branch["name"]
        args = ["--track", "-b", name, str(wt), branch["remote"]]
        notes.append(f"Branch {name}, tracking {branch['remote']}.")
    else:
        name = branch["name"]
        args = [str(wt), name]
        notes.append(f"Branch {name} (it already existed).")
    add_exclude(root, "/.worktrees/")
    r = git(root, "worktree", "add", *args)
    if r.returncode:
        raise WalleError("git worktree add failed: " + (r.stderr or r.stdout).strip().splitlines()[-1][:200])
    if copy_local_files(root, wt):
        notes.append("Copied the local settings.")
    if link_bundle(root, wt):
        notes.append("Linked the gems in vendor/bundle.")
    return str(wt), session_label(name, spec["ticket"])


def create_worktree(root, text, kind=None, branch=None):
    """Make (or reuse) <root>/.worktrees/<name> without asking: the first branch that belongs to it, else a new
    <kind>/<name> (kind: the first branch type), or `branch` when given. A branch checked out in another folder
    opens that one instead. Returns (folder, session name, notes)."""
    spec = parse_spec(text)
    if not spec:
        raise WalleError("Give a ticket (ABC-123 [title]) or a name.")
    wt = Path(root) / ".worktrees" / spec["name"]
    if wt.is_dir():
        return str(wt), session_label(branch_of(wt) or spec["branch"], spec["ticket"]), [f"Reusing .worktrees/{spec['name']}."]
    notes = []
    if branch is None:
        if fetch_origin(root) is False:
            notes.append("Couldn't fetch origin; the branch starts from what's here.")
        found = lookup(root, spec)
        branch = found[0] if found else f"{kind or branch_types(root)[0]}/{spec['branch']}"
    elif not valid_branch(root, branch):
        raise WalleError(f"{branch} isn't a valid branch name.")
    name = branch if isinstance(branch, str) else branch["name"]
    elsewhere = checked_out(root).get(branch) if isinstance(branch, str) else branch["worktree"]
    if elsewhere:
        return elsewhere, session_label(name, spec["ticket"]), notes + [f"It already had {name} checked out."]
    folder, label = add_worktree(root, spec, branch, notes)
    return folder, label, notes


class CantTell(Exception):
    """Git ended with an error, which is neither a yes nor a no."""


def ask_git(root, *args, no=None):
    """What git prints, or None when it ends with `no`, its exit status for that; CantTell on any other error."""
    r = git(root, *args)
    if r.returncode and r.returncode != no:
        raise CantTell
    return None if r.returncode else r.stdout.strip()


def default_branch(root):
    """The full ref of origin's default branch, like refs/remotes/origin/main, or '' when origin/HEAD isn't set."""
    return ask_git(root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", no=1) or ""


def contains(root, default, commit):
    return ask_git(root, "merge-base", "--is-ancestor", commit, default, no=1) is not None


def squashed_into(root, commit, default):
    """Whether merging commit into default would change nothing: its changes came in squashed or rebased."""
    r = git(root, "merge-tree", "--write-tree", default, commit)
    # It ends with 1 for conflicts, but also for a name it can't read, and then prints no tree.
    if r.returncode not in (0, 1) or not r.stdout.strip():
        raise CantTell
    return r.returncode == 0 and r.stdout.split("\n", 1)[0] == ask_git(root, "rev-parse", f"{default}^{{tree}}")


def merged(root, branch):
    """Whether branch's work is in origin's default branch, merged, squashed or rebased; False when git can't tell."""
    ref = f"refs/heads/{branch}"
    try:
        default = default_branch(root)
        return bool(default) and (contains(root, default, ref) or squashed_into(root, ref, default))
    except CantTell:
        return False


def branch_fate(root, branch, commit):
    """(delete, why) for `branch` at commit: delete only when its work is on a remote, e.g. (True, "merged into
    origin/develop")."""
    try:
        default = default_branch(root)
        shown = default and default.replace("refs/remotes/", "", 1)
        if default and contains(root, default, commit):
            return True, f"merged into {shown}"
        if ask_git(root, "for-each-ref", "--format=%(upstream:track)", f"refs/heads/{branch}") != "[gone]":
            return False, "not merged"
        # The remote branch is gone after a merge, but also after a PR closed unmerged: then this may be the only copy.
        only_here = ask_git(root, "rev-list", "--count", commit, "--not", "--remotes")
        if only_here == "0":
            return True, "gone upstream, its commits are on a remote branch"
        if default and squashed_into(root, commit, default):
            return True, f"squashed or rebased into {shown}"
        return False, f"gone upstream, {only_here} commit(s) on no remote"
    except CantTell:
        return False, "couldn't tell whether it's merged"


def delete_branch(root, branch, commit):
    """Delete branch with its settings if it's still at commit; why it stays, or None. update-ref compares and deletes
    in one step, which `git branch -D` can't, but it doesn't mind a branch that another worktree uses."""
    ref = f"refs/heads/{branch}"
    # A fetch into the branch is refused as `git branch -D` is, also for one being rebased or bisected. Your settings
    # could forbid it, or have it write a commit graph in spite of --dry-run.
    r = quiet_git(root, "-c", "protocol.file.allow=always", "-c", "fetch.writeCommitGraph=false", "fetch", "-q", "--dry-run", "--no-tags", "--no-recurse-submodules", "--no-write-fetch-head",
                  "--no-auto-maintenance", ".", f"{ref}:{ref}")
    if "checked out at" in r.stderr:
        return "another worktree uses it"
    if r.returncode == 0:
        r = git(root, "update-ref", "--no-deref", "-d", ref, commit)
    if r.returncode == 0:
        git(root, "config", "--remove-section", f"branch.{branch}")
        return None
    now = git(root, "rev-parse", "-q", "--verify", ref).stdout.strip()
    return "it changed since the check" if now != commit else r.stderr.strip()[:80]


def xcode_derived_data_in(wt):
    """DerivedData folders Xcode made for workspaces inside wt (each records its WorkspacePath)."""
    import plistlib
    found = []
    for plist in derived_data_root().glob("*/info.plist"):
        try:
            workspace = plistlib.loads(plist.read_bytes()).get("WorkspacePath", "")
        except Exception:
            continue
        if inside(workspace, wt):
            found.append(plist.parent)
    return found


def du(paths):
    total = 0
    for p in paths:
        try:
            out = subprocess.run(["du", "-sk", str(p)], capture_output=True, text=True, timeout=120).stdout
            total += int(out.split()[0]) * 1024
        except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
            pass
    return total


def ended_sessions(wt, sessions):
    """The sessions in the worktree at wt, or WalleError when one runs there or may."""
    name = Path(wt).name
    mine = [s for s in sessions if inside(s.get("cwd"), wt)]
    running = [s for s in mine if s["isLive"] or s["isCurrent"]]
    if running:
        raise WalleError(f"{len(running)} session(s) still run in {name}; close them first (x).")
    unsure = [s for s in mine if why_kept(s)]
    if unsure:
        raise WalleError(f"{len(unsure)} session(s) in {name} {why_kept(unsure[0])}.")
    unread = unread_in(wt, sessions)
    if unread:
        raise WalleError(f"A session may still run in {name}, as walle can't read {unread}.")
    return mine


def clean_state(wt):
    """git_state of the worktree at wt, or WalleError when it can't be read or something there isn't committed."""
    name, g = Path(wt).name, git_state(wt, timeout=60)
    if g is None:
        raise WalleError(f"Couldn't read git status in {name}.")
    dirty = [f"{g[k]} {k}" for k in ("conflicts", "staged", "modified", "deleted", "untracked") if g[k]]
    if dirty:
        raise WalleError(f"{name} has uncommitted changes ({', '.join(dirty)}); commit or stash them first.")
    return g


def keep_rebase(name, git_dir):
    """WalleError when a rebase is under way in the worktree name: it can hold commits that nothing else has."""
    # rebase-apply alone can also be a `git am`.
    if any(os.path.exists(os.path.join(git_dir, d)) for d in ("rebase-merge", "rebase-apply/rebasing")):
        raise WalleError(f"{name} is in the middle of a rebase; finish or abort it first.")


def keep_lone_commit(wt, commit):
    """WalleError unless a branch, a tag or a remote branch has commit, the last one of the detached worktree at wt."""
    name, how = Path(wt).name, "make one there first: git branch NAME"
    try:
        alone = ask_git(wt, "rev-list", "-1", commit, "--not", "--branches", "--tags", "--remotes")
    except CantTell:
        raise WalleError(f"Couldn't tell whether a branch has the last commit of {name}; {how}")
    if alone:
        raise WalleError(f"{name} has a commit that no branch has; {how}")


def cleanup_plan(folder, sessions, run=git):
    """What removing the worktree at folder takes, or WalleError saying why it can't go. It fetches through run."""
    if not folder or not os.path.isdir(folder):
        raise WalleError(f"No worktree at {folder}.")
    r = git(folder, "rev-parse", "--path-format=absolute", "--git-dir", "--git-common-dir", "--show-toplevel")
    if r.returncode:
        raise WalleError(f"{folder} isn't in a git repo.")
    git_dir, common, wt = r.stdout.splitlines()[:3]
    if git_dir == common:
        raise WalleError("That's the main checkout, not a worktree.")
    root = str(Path(common).parent)
    name = Path(wt).name
    mine = ended_sessions(wt, sessions)
    g = clean_state(wt)
    keep_rebase(name, git_dir)
    branch = None if g["detached"] else g["branch"]
    if not branch:
        keep_lone_commit(wt, g["oid"])
    stale = bool(branch and g["upstream"]) and fetch_origin(root, run) is False
    delete, why = branch_fate(root, branch, g["oid"]) if branch else (False, None)
    if stale:
        why += " as of the last fetch; couldn't fetch origin"
    caches = xcode_derived_data_in(wt)
    container = xcode_container(wt)
    for own in ([xcode_folder(container)] if container else []) + [walle_derived_data(root, name)]:
        if own.is_dir() and own not in caches:
            caches.append(own)
    parts = ["folder"]
    if caches:
        parts.append(f"DerivedData {size(du(caches))}" + (f" ({len(caches)})" if len(caches) > 1 else ""))
    if mine:
        parts.append(f"{len(mine)} session(s) to the Trash")
    if branch:
        parts.append(f"branch {'deleted' if delete else 'kept'} ({why})")
    return {"root": root, "git_dir": git_dir, "wt": wt, "name": name, "branch": branch, "delete_branch": delete, "oid": g["oid"],
            "caches": caches, "sessions": mine, "summary": f"Remove {name}: " + ", ".join(parts) + "?"}


def do_cleanup(plan):
    """Remove the worktree first (it's what can still refuse), then its caches, sessions and maybe its branch. It may
    have changed since the plan, so look again."""
    g = clean_state(plan["wt"])
    if plan["branch"] != (None if g["detached"] else g["branch"]):
        raise WalleError(f"{plan['name']} changed since the check.")
    keep_rebase(plan["name"], plan["git_dir"])
    if g["detached"]:
        keep_lone_commit(plan["wt"], g["oid"])
    r = git(plan["root"], "worktree", "remove", plan["wt"])
    if r.returncode:
        raise WalleError("git worktree remove refused: " + (r.stderr or r.stdout).strip()[:200])
    git(plan["root"], "worktree", "prune")
    done = [f"Removed {plan['name']}"]
    for c in plan["caches"]:
        shutil.rmtree(c, ignore_errors=True)
    if plan["caches"]:
        done.append("its DerivedData")
    if plan["sessions"]:
        n, errors = move_to_trash(plan["sessions"])
        done.append(f"{n} session(s) to the Trash")
        for p in {os.path.dirname(x) for s in plan["sessions"] for x in s["paths"] if x.endswith(".jsonl")}:
            try:
                os.rmdir(p)
            except OSError:
                pass
        if errors:
            done.append(errors[0])
    if plan["branch"]:
        kept = plan["delete_branch"] and delete_branch(plan["root"], plan["branch"], plan["oid"])
        done.append(f"branch {plan['branch']} " + (f"kept ({kept})" if kept else "deleted" if plan["delete_branch"] else "kept"))
    return ", ".join(done) + "."


def git_state(cwd, timeout=5):
    """Branch, ahead/behind and file counts of a folder's git checkout, or None if it isn't one."""
    if not cwd or not os.path.isdir(cwd):
        return None
    try:
        # Without the option git status locks the index to save the file times it read, and a commit at that moment fails.
        r = subprocess.run(["git", "--no-optional-locks", "-C", cwd, "status", "--porcelain=v2", "--branch",
                            "--untracked-files=normal"], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    g = {"branch": "", "detached": False, "oid": "", "upstream": False, "ahead": 0, "behind": 0, "gone": False,
         "staged": 0, "modified": 0, "deleted": 0, "untracked": 0, "conflicts": 0}
    tracked = False
    for line in r.stdout.splitlines():
        if line.startswith("# branch.head "):
            g["branch"] = line[14:]
        elif line.startswith("# branch.oid "):
            g["oid"] = line[13:]
        elif line.startswith("# branch.upstream "):
            g["upstream"] = True
        elif line.startswith("# branch.ab "):
            ahead, behind = line[12:].split()
            g["ahead"], g["behind"] = int(ahead), -int(behind)
            tracked = True
        elif line[:2] in ("1 ", "2 "):
            staged, work = line[2], line[3]
            g["staged"] += staged != "."
            g["deleted"] += work == "D"
            g["modified"] += work in "MT"
        elif line.startswith("u "):
            g["conflicts"] += 1
        elif line.startswith("? "):
            g["untracked"] += 1
    # Git names the upstream but prints no ahead/behind once the remote branch is deleted (usually: merged).
    g["gone"] = g["upstream"] and not tracked
    if g["branch"] == "(detached)":
        g["detached"] = True
        g["branch"] = f"detached at {g['oid'][:7]}" if g["oid"] not in ("", "(initial)") else "detached"
    return g
