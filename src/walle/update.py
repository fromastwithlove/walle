"""walle's version, and `walle update`: move the clone walle runs from to its newest release."""

import re
import subprocess
from pathlib import Path

from . import __version__
from .common import WalleError


CLONE = Path(__file__).resolve().parents[2]
RELEASE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)$")
RELEASES = "https://github.com/fromastwithlove/walle/releases/tag/"


def git(clone, *args, timeout=15):
    try:
        return subprocess.run(["git", "-C", str(clone), *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(args, 1, "", str(e))


def is_clone(clone=CLONE):
    """True when walle runs from a git clone (the ./walle launcher), not from an installed package."""
    return (clone / ".git").exists() and (clone / "src" / "walle" / "__init__.py").is_file()


def version(clone=CLONE):
    """'0.2.0' on a release, '0.2.0-5-gabc1234' five commits after it; the package's version outside a clone."""
    if is_clone(clone):
        r = git(clone, "describe", "--tags", "--match", "v[0-9]*")
        if r.returncode == 0:
            return r.stdout.strip().removeprefix("v")
    return __version__


def newest_release(clone):
    tags = [t for t in git(clone, "tag", "--list", "v*").stdout.split() if RELEASE.match(t)]
    return max(tags, key=lambda t: tuple(int(n) for n in RELEASE.match(t).groups()), default=None)


def update(clone=CLONE):
    """Check out the newest release in a clone that follows releases. Returns (message, whether it moved)."""
    if not is_clone(clone):
        raise WalleError("this walle is an installed package, not a clone: update it the way you installed it")
    # --force: a release tag moved upstream would otherwise stop every later update.
    r = git(clone, "fetch", "--quiet", "--force", "--tags", "origin", timeout=60)
    branch = git(clone, "symbolic-ref", "--quiet", "--short", "HEAD").stdout.strip()
    if branch:
        newest = newest_release(clone)
        follow = f"\nTo follow releases instead: git -C {clone} checkout {newest}" if newest else ""
        return f"This clone is on the branch {branch}, for working on walle: update it with `git pull`.{follow}", False
    if r.returncode:
        raise WalleError(f"couldn't fetch the releases: {(r.stderr or r.stdout).strip()[:200]}")
    newest = newest_release(clone)
    if not newest:
        raise WalleError("there's no release yet")
    here = git(clone, "describe", "--tags", "--exact-match", "--match", "v[0-9]*", "HEAD").stdout.strip()
    if not RELEASE.match(here):
        raise WalleError(f"this clone isn't on a release (it's at {version(clone)}): "
                         f"`git -C {clone} checkout {newest}` to follow releases")
    if here == newest:
        return f"walle {here[1:]} is the newest release.", False
    if git(clone, "status", "--porcelain", "--untracked-files=no").stdout.strip():
        raise WalleError(f"{clone} has local changes; commit or undo them first")
    r = git(clone, "checkout", "--quiet", "--detach", newest)
    if r.returncode:
        raise WalleError(f"git checkout {newest} failed: {(r.stderr or r.stdout).strip()[:200]}")
    return f"walle {here[1:]} → {newest[1:]}  {RELEASES}{newest}", True
