"""The state log: one JSON line each time the list sees a running session change state, kept on this machine."""

import json
import os
import time
from pathlib import Path

from .common import HOME


def state_home():
    # The XDG spec says to ignore a relative path.
    xdg = os.environ.get("XDG_STATE_HOME", "")
    return Path(xdg) if os.path.isabs(xdg) else HOME / ".local" / "state"


STATE = state_home() / "walle"
LOG = STATE / "states.jsonl"
LIMIT = 5 * 1024 * 1024  # bytes before the log moves to states.1.jsonl, replacing the one there


def enabled():
    return os.environ.get("WALLE_STATE_LOG", "on").strip().lower() not in ("off", "0", "no", "false")


def changes(before, sessions):
    """([(session, from, to)], what to pass as before next time). before is {id: state} from the last call; sessions
    is {id: state} of the running sessions, None where nothing tells. from None: not seen before; to None: stopped."""
    out, now = [], {}
    for sid, state in sessions.items():
        old = before.get(sid)
        now[sid] = state or old
        if state and state != old:
            out.append((sid, old, state))
    out += [(sid, old, None) for sid, old in before.items() if old and sid not in sessions]
    return out, {sid: state for sid, state in now.items() if state}


def write(rows, cwds, now=None, path=None):
    """Append one line per (session, from, to) in rows; cwds is {id: folder}. Never raises: the list goes on without."""
    if not rows or not enabled():
        return
    path = path or LOG
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now))
    text = "".join(json.dumps({"time": stamp, "session": sid, "cwd": cwds.get(sid), "from": old, "to": new}) + "\n"
                   for sid, old, new in rows)
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            if path.stat().st_size >= LIMIT:
                os.replace(path, path.with_name(path.stem + ".1" + path.suffix))
        except FileNotFoundError:
            pass
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, text.encode())
        finally:
            os.close(fd)
    except OSError:
        pass
