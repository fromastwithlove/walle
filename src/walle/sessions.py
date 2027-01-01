"""Claude Code sessions: finding, state, listing, resuming and trashing them."""

import glob
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from .common import (
    CLAUDE, CURRENT, HOME, WalleError, age, clean_prompt, dir_size, iso_ms, sh_quote, short_names, size, text_of, where_of
)


CACHE = HOME / ".cache" / "walle" / "claude-index.json"
CACHE_VERSION = 4
CLAUDE_JSON = HOME / ".claude.json"
CONTEXT = HOME / ".cache" / "walle" / "context.json"
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
QUESTION_TOOLS = "AskUserQuestion|ExitPlanMode"
TURN_ENDS = ("turn_duration", "stop_hook_summary", "local_command")
# What a running session is doing, for its mark in the list and in the tmux window names.
STATES = {"working": "working", "permission": "needs your OK", "asking": "asks you", "idle": "waiting for you"}
SPINNER = "·✢✳✶✻✽✻✶✳✢"  # Claude's own, there and back
MARKS = {"working": "✻", "permission": "!", "asking": "!"}
FINISHED = ("exited", "completed", "stopped", "done", "failed")
AGENTS_TIMEOUT = 20  # seconds


# ---------- Claude ----------

def turn_state(o):
    """What a transcript entry says Claude does next: 'working', 'tool' (a tool runs or waits for your OK),
    'asking' (a question or plan for you), 'idle', or None when it doesn't tell."""
    msg = o.get("message") or {}
    content = msg.get("content")
    parts = [p for p in content if isinstance(p, dict)] if isinstance(content, list) else [{"type": "text", "text": content or ""}]
    if o["type"] == "assistant":
        if msg.get("stop_reason") == "end_turn":
            return "idle"
        tools = [p.get("name") for p in parts if p.get("type") == "tool_use"]
        return ("asking" if set(tools) & set(QUESTION_TOOLS.split("|")) else "tool") if tools else "working"
    if o.get("isMeta"):
        return None
    text = " ".join(str(p.get("text") or "") for p in parts)
    if text.startswith("[Request interrupted") or "<local-command-stdout>" in text:
        return "idle"
    return None if text.startswith("<command-name>") else "working"


def last_turn(path, size=65536):
    """turn_state of the transcript's last entry that tells, read from the end of the file only."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.path.getsize(path) - size))
            lines = f.read().splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        try:
            o = json.loads(raw)
        except ValueError:
            continue
        if o.get("type") == "system" and o.get("subtype") in TURN_ENDS:
            return "idle"
        if o.get("type") in ("user", "assistant") and not o.get("isSidechain"):
            state = turn_state(o)
            if state:
                return state
    return None


def parse_claude(path):
    info = {"cwd": None, "branch": None, "firstPrompt": None, "aiTitle": None, "name": None, "custom": None,
            "messages": 0, "costUSD": None, "startedAt": None, "turn": None,
            "model": None, "effort": None, "context": None, "compactions": 0}
    with open(path, "rb") as f:
        for raw in f:
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            t = o.get("type")
            if t in ("user", "assistant"):
                if o.get("isSidechain"):
                    continue
                info["cwd"] = info["cwd"] or o.get("cwd")
                info["branch"] = o.get("gitBranch") or info["branch"]
                info["startedAt"] = info["startedAt"] or o.get("timestamp")
                if t == "user" and not o.get("isMeta"):
                    text = clean_prompt(text_of((o.get("message") or {}).get("content")))
                    if text:
                        info["messages"] += 1
                        info["firstPrompt"] = info["firstPrompt"] or text[:300]
                elif t == "assistant":
                    info["messages"] += 1
                    msg = o.get("message") or {}
                    info["model"] = o.get("requestedModel") or msg.get("model") or info["model"]
                    info["effort"] = o.get("effort") or info["effort"]
                    u = msg.get("usage") or {}
                    if u:
                        info["context"] = sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                info["turn"] = turn_state(o) or info["turn"]
            elif t == "system" and o.get("subtype") in TURN_ENDS:
                info["turn"] = "idle"
            elif t == "system" and o.get("subtype") == "compact_boundary":
                info["compactions"] += 1
            elif t == "ai-title":
                info["aiTitle"] = o.get("aiTitle") or info["aiTitle"]
            elif t == "agent-name":
                info["name"] = o.get("agentName") or info["name"]
            elif t == "custom-title":
                info["custom"] = o.get("customTitle") or info["custom"]
            elif t == "cost-state":
                info["costUSD"] = o.get("totalCostUSD", info["costUSD"])
            elif t == "attachment" and not info["cwd"]:
                info["cwd"] = o.get("cwd")
    return info


_agents_error = None
_last_live = {}  # claude_live()'s last good answer


def agents_error():
    """Why the last `claude agents` failed (an older Claude Code doesn't have it), else None."""
    return _agents_error


def load_context():
    """What walle's status line saw: per session Claude's own share of the window it compacts at, with the model and
    tokens it belongs to, and per model that window."""
    try:
        data = json.loads(CONTEXT.read_text())
    except (OSError, ValueError):
        data = {}
    data = data if isinstance(data, dict) else {}
    return {key: data[key] if isinstance(data.get(key), dict) else {} for key in ("sessions", "models")}


def save_context(sid, model, tokens, percent, window=None):
    data = load_context()
    entry = {"model": model, "tokens": tokens, "percent": percent}
    if data["sessions"].get(sid) == entry and (not window or data["models"].get(model) == window):
        return
    data["sessions"][sid] = entry
    if window:
        data["models"][model] = window
    try:
        CONTEXT.parent.mkdir(parents=True, exist_ok=True)
        # Each Claude runs its own status line: one temporary file per process.
        tmp = CONTEXT.with_name(f"{CONTEXT.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data))
        tmp.replace(CONTEXT)
    except OSError:
        pass


def context_share(context, sid, model, tokens):
    """The share of the window Claude compacts at that `tokens` fill: Claude's own while it's about these tokens,
    else from the window seen for the model; None when walle doesn't know the window."""
    try:
        seen = context["sessions"].get(sid) or {}
        if tokens and seen.get("model") == model and seen.get("tokens") == tokens:
            return seen["percent"] / 100
        window = context["models"].get(model)
        return tokens / window if tokens and window else None
    except (AttributeError, KeyError, TypeError, ZeroDivisionError):
        return None


def claude_live():
    """sessionId -> (status, pid, kind, waitingFor); status 'busy', 'waiting', 'idle', ... or one of FINISHED for finished background ones.
    None, with agents_error() saying why, when Claude Code doesn't tell."""
    global _agents_error, _last_live
    try:
        r = subprocess.run(["claude", "agents", "--json", "--all"], capture_output=True, text=True, timeout=AGENTS_TIMEOUT)
        if r.returncode:
            said = (r.stderr or r.stdout).strip().splitlines()
            _agents_error = said[0] if said else f"exit {r.returncode}"
            return None
        rows = json.loads(r.stdout)
        if not isinstance(rows, list):
            raise ValueError
        live = {}
        for r in rows:
            sid, status, pid = r.get("sessionId"), r.get("status"), r.get("pid")
            if not status:
                status = r["state"] if pid is None and r.get("state") in FINISHED else "running"
            # A finished background session that was reopened is listed twice, in no promised order: the running one counts.
            if sid and (sid not in live or status not in FINISHED):
                live[sid] = (status, pid, r.get("kind"), r.get("waitingFor"))
        _last_live = live
        _agents_error = None
        return _last_live
    except subprocess.TimeoutExpired:
        _agents_error = f"no answer in {AGENTS_TIMEOUT} s"
    except OSError as e:
        _agents_error = e.strerror or str(e)
    except (ValueError, TypeError, AttributeError):
        _agents_error = "its answer isn't a JSON list of sessions"
    return None


def alive(pid):
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def folder_name(cwd):
    """Claude's name in ~/.claude/projects for a session's folder; past 200 characters it cuts it and adds a hash."""
    return re.sub(r"[^A-Za-z0-9]", "-", cwd)


def unread_in(folder, sessions):
    """A transcript, or a whole folder of them, of a Claude started in folder or below that walle can't read, so nothing
    tells whether it runs; None without one."""
    name, listed = folder_name(folder), {p for s in sessions for p in s["paths"]}
    for d in glob.glob(os.path.join(glob.escape(str(CLAUDE / "projects")), "*")):
        found = os.path.basename(d)
        if found == name or found.startswith(name[:200] if len(name) > 200 else name + "-"):
            for p in [d, *glob.glob(os.path.join(glob.escape(d), "*.jsonl"))]:
                if p not in listed and os.path.exists(p) and not os.access(p, os.R_OK):
                    return p
    return None


def claude_records():
    """Claude's own records of the running sessions, in ~/.claude/sessions. None when they can't tell: an older Claude
    Code doesn't keep them, or a running one's can't be read."""
    records = []
    try:
        for name in os.listdir(CLAUDE / "sessions"):
            pid, ext = os.path.splitext(name)
            if ext != ".json" or not pid.isdecimal() or not alive(int(pid)):
                continue
            r = json.loads((CLAUDE / "sessions" / name).read_text())
            if not isinstance(r["sessionId"], str) or not isinstance(r["cwd"], str):
                return None
            records.append({**r, "pid": int(pid), "startedAt": float(r.get("startedAt") or 0), "folder": folder_name(r["cwd"])})
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return records


def live_without_agents(records):
    """claude_live() when `claude agents` failed: its last good answer, with what the records say now."""
    live = {sid: row for sid, row in _last_live.items() if row[1] is None or alive(row[1])}
    for r in records or ():
        sid, status, kind = r["sessionId"], r.get("status") or "running", r.get("kind")
        waiting_for = r.get("waitingFor") or (live[sid][3] if status == "waiting" and sid in live else None)
        live[sid] = (status, r["pid"], kind if kind in (None, "interactive") else "background", waiting_for)
    return live


def may_run(path, written, records, jobs):
    """Whether a session that doesn't run by live_without_agents() could run all the same; path is its transcript,
    written its last write (epoch ms), jobs the names in ~/.claude/jobs."""
    # A background session can be at work without a process, so without a record.
    if records is None or any(path.stem.startswith(job) for job in jobs):
        return True
    # After /clear an older Claude Code's record keeps the id from before it; the transcript's folder stays the same.
    name = path.parent.name
    return any(written >= r["startedAt"] and (name == r["folder"] or len(r["folder"]) > 200 and name.startswith(r["folder"][:200]))
               for r in records)


def claude_sessions():
    try:
        cache = json.loads(CACHE.read_text())
        if cache.get("version") != CACHE_VERSION:
            cache = {}
    except (OSError, ValueError):
        cache = {}
    entries = cache.get("entries", {})
    fresh = {}
    live, records, jobs = claude_live(), [], []
    failed = live is None
    if failed:
        records = claude_records()
        live = live_without_agents(records)
        try:
            jobs = os.listdir(CLAUDE / "jobs")
        except OSError:
            pass
    context = load_context()
    sessions = []
    # Path.glob raises when a folder goes away meanwhile, before Python 3.13.
    for path in map(Path, glob.glob(os.path.join(glob.escape(str(CLAUDE / "projects")), "*", "*.jsonl"))):
        sid = path.stem
        if not UUID.match(sid):
            continue
        try:
            st = path.stat()
            key = f"{st.st_mtime_ns}:{st.st_size}"
            hit = entries.get(str(path))
            info = hit["info"] if hit and hit["key"] == key else parse_claude(path)
        except OSError:  # another user's, a link to a file that's gone, or deleted meanwhile
            continue
        fresh[str(path)] = {"key": key, "info": info}
        side = path.with_suffix("")
        extra = [p for p in (side, CLAUDE / "file-history" / sid, CLAUDE / "session-env" / sid) if os.path.isdir(p)]
        folder, worktree, root, wt_path = where_of(info["cwd"])
        status, pid, kind, waiting_for = live.get(sid, (None, None, None, None))
        is_live = status not in (None, *FINISHED)
        if failed and not is_live and may_run(path, st.st_mtime * 1000, records, jobs):
            is_live = None
        sessions.append({
            "id": sid, "ref": f"claude:{sid}",
            "title": info.get("custom") or info["name"] or info["aiTitle"] or info["firstPrompt"] or "(no prompt)",
            "firstPrompt": info["firstPrompt"], "cwd": info["cwd"], "folder": folder,
            "worktree": worktree, "root": root, "worktreePath": wt_path, "branch": info["branch"],
            "startedAt": iso_ms(info["startedAt"]) or int(getattr(st, "st_birthtime", st.st_mtime) * 1000),
            "lastActivity": int(st.st_mtime * 1000), "sizeBytes": st.st_size + sum(map(dir_size, extra)),
            "messageCount": info["messages"], "costUSD": info["costUSD"],
            "model": info["model"], "effort": info["effort"], "context": info["context"], "compactions": info["compactions"],
            "contextShare": context_share(context, sid, info["model"], info["context"]), "status": status, "pid": pid, "kind": kind, "isLive": is_live,
            "waitingFor": waiting_for, "turn": info.get("turn"), "isCurrent": sid == CURRENT, "paths": [str(path)] + [str(p) for p in extra],
        })
    name_projects(sessions)
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps({"version": CACHE_VERSION, "entries": fresh}))
    except OSError:
        pass
    return sessions


def projects_of(folders):
    """folder -> its project's folder: another one only inside a project of the same name, like my-app/src/my-app, and
    for a linked worktree, kept elsewhere, of a repo of the same name."""
    same, out = {}, {folder: folder for folder in folders}
    for folder in sorted(out, key=len):
        same.setdefault(os.path.basename(folder), []).append(folder)
    for name, group in same.items():
        for folder in group if len(group) > 1 else ():
            git = os.path.join(folder, ".git")
            if not os.path.exists(git):
                outer = next((o for o in reversed(group) if folder.startswith(o + "/")), folder)
                out[folder] = out[outer]
                continue
            try:
                with open(git) as f:
                    main = re.match(r"gitdir: (.+)/\.git/worktrees/[^/]+$", f.read().strip())
            except (OSError, ValueError):  # a main checkout's is a folder
                continue
            main = main and os.path.normpath(os.path.join(folder, main.group(1)))
            if main and os.path.basename(main) == name:
                out[folder] = main
    return out


def name_projects(sessions):
    """Give each session its project's name, and one without a folder in its transcript yet its project."""
    homes = projects_of(s["folder"] for s in sessions if s["folder"])
    for s in sessions:
        s["folder"] = homes.get(s["folder"])
    unknown = [s for s in sessions if not s["folder"]]
    if unknown:
        known = {folder_name(s["folder"]): s["folder"] for s in sessions if s["folder"]}
        for s in unknown:
            # Claude's folder name for the project: it's that of a known one, or still ends with its name.
            slug = re.split("--(?:claude-)?worktrees-", os.path.basename(os.path.dirname(s["paths"][0])))[0]
            s["folder"] = known.get(slug) or (
                slug.rsplit("-Projects-", 1)[-1] if "-Projects-" in slug else slug.strip("-").rsplit("-", 1)[-1])
    names = short_names(s["folder"] for s in sessions)
    for s in sessions:
        s["project"] = names[s["folder"]]


def answered(s, asked):
    """Claude's status once you answered the permission prompt it showed at asked (epoch seconds), else None.
    No hook fires on the answer, but Claude rewrites its own record in ~/.claude/sessions at once."""
    try:
        record = json.loads((CLAUDE / "sessions" / f"{int(s['pid'])}.json").read_text())
        status, at = record.get("status"), record.get("statusUpdatedAt")
        # asked is the hook's whole second; Claude writes "waiting" just before the hook, so a later status is the answer.
        fresh = record.get("sessionId") == s["id"] and at / 1000 >= asked
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None
    return status if fresh and status in ("busy", "idle") else None


def session_state(s, hook=None, since=0, checked=0):
    """A running session's key in STATES, or None when nothing tells. hook is the state walle's hooks left on its
    pane, first seen at since; checked is when Claude's own status was read."""
    if not s["isLive"]:
        return None
    turn, status = s.get("turn"), s.get("status")
    if hook in STATES:
        # No hook fires on Esc: the transcript's "[Request interrupted…]", or Claude going idle, ends the state.
        if hook != "idle" and turn == "idle" and s["lastActivity"] / 1000 > since:
            return "idle"
        if hook == "working" and status == "idle" and checked > since + 5:
            return "idle"
        return hook
    if status == "waiting" or s.get("waitingFor"):
        return "asking" if "input" in str(s.get("waitingFor")) else "permission"
    if turn == "asking":
        return "asking"
    if status == "busy":
        return "working"
    if status == "idle":
        # Idle in the middle of a tool call: the call waits for your OK.
        return "permission" if turn == "tool" else "idle"
    return {"working": "working", "tool": "working", "idle": "idle"}.get(turn)


def mark_of(state, live):
    """A session's mark in the list: ✻, !, ● for running and waiting for you, else a space."""
    return MARKS.get(state, "●" if live else " ")


def note_marks(entered, marks, now, asked=None):
    """ref -> (mark, since) for the running sessions in marks: since is when the list saw the mark change (epoch
    seconds), or None for a mark that was already showing when the list first saw the session, unless asked
    (ref -> epoch seconds of a permission prompt) tells when its ! began."""
    out = {}
    for ref, mark in marks.items():
        old = entered.get(ref)
        if old and old[0] == mark:
            out[ref] = old
        else:
            out[ref] = (mark, now if old else (asked or {}).get(ref) if mark == "!" else None)
    return out


def next_needing(rows, marks, after=None):
    """The first session row after the row whose ref is after whose mark (ref -> mark) is !, going round to the top;
    after itself comes last, so a lone ! is found again. None when no session needs you."""
    at = next((i for i, r in enumerate(rows) if r["ref"] == after), -1)
    return next((r for r in rows[at + 1:] + rows[:at + 1] if r["row"] == "session" and marks.get(r["ref"]) == "!"), None)


def next_on_issues(screen, rows, marks, selected, last=None):
    """The session ! opens on the Issues tab, the issue it belongs to (None without one on screen), and the last to pass
    the next time. screen is (ref, its sessions' refs) per row of the tab, rows the Sessions tab's, selected a row's ref.
    A round is the issues below the row it began at, round to that row, then the sessions without an issue."""
    sessions = [r for r in rows if r["row"] == "session"]
    start, at = last if last and last[1] in {r["ref"] for r in sessions} else (selected, None)
    issue_of = {}
    for issue, refs in screen:
        for ref in refs:
            issue_of.setdefault(ref, issue)
    order = [ref for ref, _ in screen]
    below = order.index(start) + 1 if start in order else 0
    rank = {ref: n for n, ref in enumerate(order[below:] + order[:below])}
    found = next_needing(sorted(sessions, key=lambda r: rank.get(issue_of.get(r["ref"]), len(rank))), marks, at)
    return (found, issue_of.get(found["ref"]), (start, found["ref"])) if found else (None, None, None)


def session_to_open(sessions, marks):
    """Which of an issue's sessions, the latest first, its row stands for: one that needs you, else a running one (marks
    has the running ones' marks by ref), else the latest."""
    return next((s for s in sessions if marks.get(s["ref"]) == "!"),
                next((s for s in sessions if s["ref"] in marks), sessions[0] if sessions else None))


def shown_since(s, mark, entered):
    """When a row's time counts from (epoch ms): for ! and ● the moment the session got that mark, where the list saw
    it; else, and until then, Claude's last write to the transcript."""
    seen, since = entered.get(s["ref"], (None, None))
    return since * 1000 if mark in ("!", "●") and seen == mark and since else s["lastActivity"]


# ---------- commands ----------

def all_sessions(project=None):
    sessions = claude_sessions()
    if project:
        p = project.lower()
        sessions = [s for s in sessions if p in (s["project"] or "").lower() or p in (s["cwd"] or "").lower()]
    return sorted(sessions, key=lambda s: s["lastActivity"], reverse=True)


def find(sessions, ref):
    sid = ref.removeprefix("claude:")
    hits = [s for s in sessions if s["id"].startswith(sid)]
    if len(hits) != 1:
        raise SystemExit(f"walle: {'no' if not hits else 'more than one'} session matches {ref!r}")
    return hits[0]


def open_argv(s):
    """Claude on session s: a background one goes on in Claude's background service, instead of as a second session here."""
    return ["claude", "attach" if s.get("kind") == "background" else "--resume", s["id"]]


def resume_command(s):
    cmd = f"claude --resume {s['id']}"
    cwd = s["cwd"] if s["cwd"] and os.path.isdir(s["cwd"]) else None
    return (f"cd {sh_quote(cwd)} && {cmd}" if cwd else cmd), cwd


def cmd_resume(s, print_only=False, quiet=False):
    command, cwd = resume_command(s)
    if s["cwd"] and not cwd and not quiet:
        print(f"note: {s['cwd']} no longer exists; resuming from your home folder", file=sys.stderr)
    if print_only:
        print(command)
        return
    script = 'tell application "Terminal"\nactivate\ndo script "{}"\nend tell'.format(command.replace("\\", "\\\\").replace('"', '\\"'))
    subprocess.run(["osascript", "-e", script], check=True, capture_output=True)
    if not quiet:
        print(f"Opened a Terminal window: {command}")


def why_kept(s):
    """Why a session can't be deleted, or None when it can. isLive is None when nothing tells whether it runs."""
    if s["isCurrent"]:
        return "this session"
    if s["isLive"] is None:
        return "may still run, as claude agents failed" + (f": {_agents_error}" if _agents_error else "")
    return "still running" if s["isLive"] else None


def trash(sessions, yes=False):
    blocked = [s for s in sessions if why_kept(s)]
    for s in blocked:
        print(f"skip  {s['ref']}  ({why_kept(s)}): {s['title'][:60]}")
    todo = [s for s in sessions if s not in blocked]
    if not todo:
        return 0
    for s in todo:
        print(f"trash {s['ref']}  {s['project']}  {age(s['lastActivity'])}  {size(s['sizeBytes'])}  {s['title'][:60]}")
    if not yes and input(f"Move {len(todo)} session(s) to the Trash? [y/N] ").strip().lower() != "y":
        print("Nothing trashed.")
        return 0
    done, errors = move_to_trash(todo)
    for e in errors:
        print(e)
    print(f"Moved {done} session(s) to the Trash.")
    return done


def to_trash(*paths):
    """Move files and folders to the Trash, with the command in WALLE_TRASH if it's set."""
    import shlex
    if not paths:
        return
    try:
        command = shlex.split(os.environ.get("WALLE_TRASH", "")) or ["/usr/bin/trash"]
    except ValueError as e:
        raise WalleError(f"WALLE_TRASH: {e}")
    try:
        r = subprocess.run([*command, *map(str, paths)], capture_output=True, text=True)
    except OSError as e:
        raise WalleError(str(e))
    if r.returncode:
        raise WalleError((r.stderr or r.stdout).strip()[:200] or "trash failed")


def move_to_trash(todo):
    """Trash the sessions that why_kept() lets go; returns (count, error lines)."""
    from .tokenlog import record
    done, errors, unlogged = 0, [], []
    todo = [s for s in todo if not why_kept(s)]
    try:
        record([s["paths"][0] for s in todo])
    except WalleError as e:
        unlogged.append(str(e))
    for s in todo:
        if s["status"]:
            # A finished background session: let Claude Code drop it from its list and remove its worktree safely.
            # By its full id: before 2.1.354, which refuses that, another session's uncommitted changes could go along.
            r = subprocess.run(["claude", "rm", s["id"]], capture_output=True, text=True)
            if r.returncode != 0:
                errors.append(f"kept {s['ref']}: claude rm refused: {(r.stderr or r.stdout).strip()}")
                continue
        try:
            to_trash(*(p for p in s["paths"] if os.path.exists(p)))
            done += 1
        except WalleError as e:
            errors.append(f"error {s['ref']}: {e}")
    return done, errors + unlogged  # last, as the list shows only the first


def project_roots(sessions):
    """The projects' folders that are a repo's main checkout, as far as the sessions tell."""
    roots = dict.fromkeys(s["root"] for s in sessions if s.get("root"))
    for folder in dict.fromkeys(s["folder"] for s in sessions if s.get("cwd")):
        if folder not in roots and os.path.isdir(os.path.join(folder, ".git")):
            roots[folder] = None
    return list(roots)


def claude_folders():
    """Every folder Claude has run in: ~/.claude.json keeps them after their transcripts are deleted. Its format isn't
    documented, so anything unexpected gives none."""
    try:
        projects = json.loads(CLAUDE_JSON.read_text()).get("projects")
    except (OSError, ValueError, AttributeError):
        return []
    return [p for p in projects if isinstance(p, str)] if isinstance(projects, dict) else []


def listed_worktrees(roots):
    """root -> [(name, folder)] of every <root>/.worktrees/<name>, sessions or not."""
    out = {}
    for root in roots:
        d = Path(root) / ".worktrees"
        try:
            out[root] = [(p.name, str(p)) for p in sorted(d.iterdir()) if p.is_dir()]
        except OSError:
            pass
    return out


def tree(sessions, roots, worktrees):
    """Rows of the list: a project, its main-checkout sessions, then each worktree followed by its sessions."""
    projects = {}
    for s in sessions:
        p = projects.setdefault(s["folder"], {"name": s["project"], "main": [], "wts": {}})
        if s.get("worktreePath"):
            p["wts"].setdefault(s["worktreePath"], {"name": s["worktree"], "root": s.get("root"), "sessions": []})["sessions"].append(s)
        else:
            p["main"].append(s)
    for root, listed in worktrees.items():
        if root in projects:
            for name, path in listed:
                projects[root]["wts"].setdefault(path, {"name": name, "root": root, "sessions": []})
    order = lambda x: (x["title"].lower(), -x["startedAt"])
    rows = []
    for folder, p in sorted(projects.items(), key=lambda kv: kv[1]["name"].lower()):
        project, root = p["name"], folder if folder in roots else None
        total = len(p["main"]) + sum(len(w["sessions"]) for w in p["wts"].values())
        rows.append({"row": "project", "ref": f"project:{folder}", "project": project, "folder": folder, "title": project, "root": root,
                     "cwd": root or next((s["cwd"] for s in p["main"] if s["cwd"]), None), "count": total})
        for s in sorted(p["main"], key=order):
            s["row"], s["depth"] = "session", 0
            rows.append(s)
        for path, w in sorted(p["wts"].items(), key=lambda kv: kv[1]["name"].lower()):
            rows.append({"row": "worktree", "ref": f"worktree:{path}", "project": project, "folder": folder, "title": w["name"],
                         "worktree": w["name"], "cwd": path, "root": w["root"] or root, "count": len(w["sessions"])})
            for s in sorted(w["sessions"], key=order):
                s["row"], s["depth"] = "session", 1
                rows.append(s)
    return rows


def table(sessions, empty_worktrees=True):
    roots = project_roots(sessions)
    for r in tree(sessions, roots, listed_worktrees(roots) if empty_worktrees else {}):
        if r["row"] == "project":
            print(f"\n\033[1m{r['title']}\033[0m")
        elif r["row"] == "worktree":
            print(f"    ⑂ {r['title']}" + ("" if r["count"] else "  (no sessions)"))
        else:
            mark = mark_of(session_state(r), r["isLive"])
            cost = f" ${r['costUSD']:.2f}" if r.get("costUSD") else ""
            pad = "  " * r["depth"]
            print(f"  {pad}{mark} {age(r['lastActivity']):>4} {size(r['sizeBytes']):>5}{cost}  {r['title'][:70]}")
