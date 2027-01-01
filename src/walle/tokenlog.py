"""The token log: what each reply of Claude's spent, kept on this machine after its transcript is gone."""

import glob
import json
import os
from contextlib import closing

from .common import CLAUDE, WalleError, iso_ms, turned_on
from .sessions import UUID
from .statelog import STATE

DB = STATE / "tokens.db"
LIMIT = 50 * 1024 * 1024  # bytes before the oldest tenth of the replies goes
SCHEMA = """
CREATE TABLE IF NOT EXISTS transcripts (path TEXT PRIMARY KEY, key TEXT);
CREATE TABLE IF NOT EXISTS origins (
    origin INTEGER PRIMARY KEY, session TEXT, cwd TEXT, branch TEXT, model TEXT, speed TEXT, subagent INTEGER,
    UNIQUE (session, cwd, branch, model, speed, subagent));
CREATE TABLE IF NOT EXISTS replies (
    id INTEGER PRIMARY KEY, origin INTEGER, time INTEGER,
    input INTEGER, cache_5m INTEGER, cache_1h INTEGER, cache_read INTEGER, output INTEGER);
CREATE VIEW IF NOT EXISTS tokens AS
    SELECT session, cwd, branch, model, speed, subagent, time, input, cache_5m, cache_1h, cache_read, output
    FROM replies JOIN origins USING (origin);
"""
# A reply can be logged half-written first, so the line with the most tokens counts.
ADD = """
INSERT INTO replies VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (id) DO UPDATE SET
    origin = excluded.origin, input = excluded.input, cache_5m = excluded.cache_5m, cache_1h = excluded.cache_1h,
    cache_read = excluded.cache_read, output = excluded.output
WHERE excluded.input + excluded.cache_5m + excluded.cache_1h + excluded.cache_read + excluded.output
    > replies.input + replies.cache_5m + replies.cache_1h + replies.cache_read + replies.output
"""


def counts(usage):
    """(input, cache_5m, cache_1h, cache_read, output) of a usage entry."""
    def n(entry, key):
        value = entry.get(key)
        return value if type(value) is int and 0 <= value < 2 ** 40 else 0
    written = n(usage, "cache_creation_input_tokens")
    # The split can be missing or cover only a part, so the total decides.
    hour = min(written, n(usage.get("cache_creation") or {}, "ephemeral_1h_input_tokens"))
    return n(usage, "input_tokens"), written - hour, hour, n(usage, "cache_read_input_tokens"), n(usage, "output_tokens")


def row_id(text):
    import hashlib  # 4 ms, and the list imports this module
    return int.from_bytes(hashlib.blake2b(text.encode(), digest_size=8).digest(), "big", signed=True)


def spent(path, subagent):
    """[(id, (cwd, branch, model, speed, subagent), time, counts)] of a transcript's replies, a repeated line each time."""
    out = []
    with open(path, "rb") as f:
        for raw in f:
            if b'"usage"' not in raw:
                continue
            try:
                o = json.loads(raw)
                if o["type"] != "assistant":
                    continue
                msg, side = o["message"], int(subagent or bool(o.get("isSidechain")))
                time, where = iso_ms(o["timestamp"]) // 1000, (o.get("cwd") or "", o.get("gitBranch") or "")
                parts = [(msg["id"], msg["model"], msg["usage"])]
                # An advisor's tokens aren't in the reply's own.
                parts += [(f"{msg['id']} {n}", x["model"], x) for n, x in enumerate(msg["usage"].get("iterations") or ())
                          if x["type"] == "advisor_message"]
                found = []
                for mid, model, usage in parts:
                    speed = usage.get("speed")
                    origin = (*where, model, speed if isinstance(speed, str) else "")
                    "".join(origin).encode()  # raises on what SQLite can't store
                    found.append((row_id(mid), (*origin, side), time, counts(usage)))
            except (ValueError, TypeError, KeyError, AttributeError):
                continue
            out += [x for x in found if any(x[3])]
    return out


def files_of(transcript):
    side = glob.escape(os.path.splitext(transcript)[0])
    return [transcript, *glob.glob(os.path.join(side, "subagents", "**", "*.jsonl"), recursive=True)]


def record(transcripts=None):
    """Add the replies in these sessions' transcripts, every session's by default, and in their subagents'; a file that
    hasn't changed since it was read is skipped."""
    if not turned_on("WALLE_TOKEN_LOG"):
        return
    try:
        import sqlite3
    except ImportError:  # some builds of Python come without it
        return
    found = transcripts
    if found is None:
        found = glob.glob(os.path.join(glob.escape(str(CLAUDE / "projects")), "*", "*.jsonl"))
    files = []
    for transcript in map(str, found):
        sid = os.path.splitext(os.path.basename(transcript))[0]
        for path in files_of(transcript) if UUID.match(sid) else ():
            try:
                st = os.stat(path)
            except OSError:
                continue
            files.append((path != transcript, getattr(st, "st_birthtime", st.st_mtime), path, sid, f"{st.st_mtime_ns}:{st.st_size}"))
    if not files:
        return
    try:
        DB.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.close(os.open(DB, os.O_WRONLY | os.O_CREAT, 0o600))
        with closing(sqlite3.connect(DB, timeout=2)) as db:
            db.executescript(SCHEMA)
            # The first file with a reply keeps it: a session before its forks, and before a subagent that repeats it.
            add(db, sorted(files))
            if transcripts is None:
                with db:
                    gone = {path for path, in db.execute("SELECT path FROM transcripts")} - {f[2] for f in files}
                    db.executemany("DELETE FROM transcripts WHERE path = ?", [(path,) for path in gone])
            if os.path.getsize(DB) > LIMIT:
                drop_oldest(db)
    except (OSError, sqlite3.Error) as e:
        raise WalleError(f"Couldn't write the token log: {e}")


def add(db, files):
    read = dict(db.execute("SELECT path, key FROM transcripts"))
    for subagent, _, path, sid, key in files:
        if read.get(path) == key:
            continue
        try:
            replies = spent(path, subagent)
        except OSError:
            continue
        with db:
            origins = {}
            for where in {x[1] for x in replies}:
                db.execute("INSERT OR IGNORE INTO origins VALUES (NULL, ?, ?, ?, ?, ?, ?)", (sid, *where))
                origins[where], = db.execute("SELECT origin FROM origins WHERE (session, cwd, branch, model, speed, subagent) "
                                             "= (?, ?, ?, ?, ?, ?)", (sid, *where)).fetchone()
            db.executemany(ADD, ((mid, origins[where], time, *tokens) for mid, where, time, tokens in replies))
            db.execute("REPLACE INTO transcripts VALUES (?, ?)", (path, key))


def drop_oldest(db):
    with db:
        db.execute("DELETE FROM replies WHERE time <= (SELECT time FROM replies ORDER BY time "
                   "LIMIT 1 OFFSET (SELECT count(*) / 10 FROM replies))")
        db.execute("DELETE FROM origins WHERE origin NOT IN (SELECT origin FROM replies)")
    db.execute("VACUUM")
