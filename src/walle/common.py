"""Paths and small helpers the other modules share."""

import os
import re
import time
from pathlib import Path


HOME = Path.home()
CLAUDE = HOME / ".claude"
CURRENT = os.environ.get("CLAUDE_CODE_SESSION_ID")
WORKTREE_PATTERNS = [
    re.compile(r"^(?P<root>.+?)/\.claude/worktrees/(?P<wt>[^/]+)"),
    re.compile(r"^(?P<root>.+?)/\.worktrees/(?P<wt>[^/]+)"),
]


def where_of(cwd):
    """(project folder, worktree name, repo root, worktree folder) for a session's cwd; the last three can be None."""
    if not cwd:
        return None, None, None, None
    for pattern in WORKTREE_PATTERNS:
        m = pattern.search(cwd)
        if m:
            root = m.group("root")
            return root, m.group("wt"), root, cwd[:m.end()]
    return cwd.rstrip("/") or cwd, None, None, None


def short_names(folders):
    """folder -> its name, with as many parent folders before it as tell it from the others called the same."""
    same, out = {}, {}
    for folder in dict.fromkeys(folders):
        same.setdefault(os.path.basename(folder), []).append(folder.split("/"))
    for paths in same.values():
        for path in paths:
            n = 1
            while n < len(path) and any(other is not path and other[-n:] == path[-n:] for other in paths):
                n += 1
            folder = "/".join(path)
            out[folder] = "/".join(path[-n:]) or folder
    return out


def dir_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


def clean_prompt(text):
    text = re.sub(r"<(system-reminder|local-command-caveat|local-command-stdout|timestamp)>.*?</\1>", "", text, flags=re.S)
    m = re.search(r"<command-name>(.*?)</command-name>", text, re.S)
    if m:
        args = re.search(r"<command-args>(.*?)</command-args>", text, re.S)
        text = m.group(1) + (" " + args.group(1) if args and args.group(1).strip() else "")
    text = re.sub(r"</?user_query>", "", text)
    return " ".join(text.split())


def text_of(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        if any(isinstance(p, dict) and p.get("type") == "tool_result" for p in content):
            return ""
        return " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
    return ""


def iso_ms(text):
    from datetime import datetime
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp() * 1000)
    except (AttributeError, ValueError):
        return None


def age(ms):
    s = max(0, time.time() - ms / 1000)
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n:
            return f"{int(s // n)}{unit}"
    return "now"


def size(n):
    for unit in ("B", "K", "M", "G"):
        if n < 1024:
            return f"{n:.0f}{unit}"
        n /= 1024
    return f"{n:.0f}T"


def turned_on(setting):
    return os.environ.get(setting, "on").strip().lower() not in ("off", "0", "no", "false")


def append(path, text, limit):
    """Add text to a log only you can read; one of limit bytes first moves to <name>.1<suffix>, replacing the one there.
    Never raises: walle goes on without."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            if path.stat().st_size >= limit:
                os.replace(path, path.with_name(path.stem + ".1" + path.suffix))
        except FileNotFoundError:
            pass
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, text.encode(errors="backslashreplace"))
        finally:
            os.close(fd)
    except OSError:
        pass


def sh_quote(p):
    return "'" + p.replace("'", "'\\''") + "'"


def parse_duration(text):
    m = re.fullmatch(r"(\d+)([dhw])", text)
    if not m:
        raise SystemExit("walle: --older-than takes e.g. 30d, 12h or 2w")
    return int(m.group(1)) * {"h": 3600, "d": 86400, "w": 604800}[m.group(2)]


# ---------- worktrees ----------

class WalleError(Exception):
    pass
