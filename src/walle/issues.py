"""Issues to work on: your active Linear cycle and the GitHub issues of the repos walle knows, cached so the list
shows them at once and offline."""

import json
import os
import re
import subprocess
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path

from .common import HOME, iso_ms
from .sessions import claude_folders, listed_worktrees, project_roots
from .worktrees import MINOR_WORDS, repo_root

CACHE = HOME / ".cache" / "walle" / "issues.json"
LINEAR_KEY = "walle-linear"  # keychain item (service) holding a Linear personal API key
REFRESH = 300
TIMEOUT = 15
# The issues the worktrees are named after come in the same request, archived ones too: Linear archives what's finished.
LINEAR_QUERY = """query($named: IssueFilter, $any: Boolean!) { viewer { assignedIssues(first: 100, filter: {cycle: {isActive: {eq: true}},
  state: {type: {nin: ["completed", "canceled"]}}}) { nodes { identifier title url updatedAt priority state { name type }
  labels { nodes { name } } team { key } cycle { number endsAt } } } }
  issues(first: 250, includeArchived: true, filter: $named) @include(if: $any) {
  nodes { identifier completedAt canceledAt state { type } } } }"""
# Stands in for GET /user, which would only give the login.
GITHUB_QUERY = """query($owner: String!, $name: String!) { viewer { login } repository(owner: $owner, name: $name) { id %s } }"""
LINEAR_ENDED = {"completed": "done", "canceled": "canceled", "duplicate": "canceled"}
GITHUB_ENDED = {"NOT_PLANNED": "closed", "DUPLICATE": "closed"}
# A worktree's name when it's an issue's key; the digits stay within GraphQL's 32-bit Int.
ISSUE_KEY = re.compile(r"([A-Z][A-Z0-9_]*)-([1-9]\d{0,8})")
STAGES = {"started": 0, "unstarted": 1, "backlog": 2, "triage": 3}
GITHUB_REMOTE = re.compile(r"github\.com[:/]([^/\s]+)/([^/\s]+?)(?:\.git)?/?$")
GITHUB_PAGES = 5
NEXT_PAGE = re.compile(r'<([^>]+)>\s*;\s*rel="next"')


class SourceError(Exception):
    pass


class Refused(SourceError):
    """A credential that doesn't do; the next one may."""


def http_json(url, headers, body=None, pages=1):
    """The JSON answer; for a list, up to `pages` pages of it, following the next URL in the Link header."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {"User-Agent": "walle", **headers, **({"Content-Type": "application/json"} if data else {})}
    items = []
    for _ in range(pages):
        with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=headers), timeout=TIMEOUT) as r:
            got, link = json.loads(r.read()), NEXT_PAGE.search(r.headers.get("Link") or "")
        if pages == 1 or not isinstance(got, list):
            return got
        items += got
        if not link:
            break
        url = link.group(1)
    return items


def plain(text):
    """Text without emoji and other symbols: they take two cells in a terminal, which curses doesn't count."""
    kept = "".join(c for c in text or "" if unicodedata.category(c) not in ("So", "Cf", "Cs", "Co")
                   and not 0xFE00 <= ord(c) <= 0xFE0F and not 0x1F3FB <= ord(c) <= 0x1F3FF)
    return " ".join(kept.split())


def run(argv, **kw):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=10, **kw)
    except (OSError, subprocess.TimeoutExpired):
        return None


def keychain(service):
    r = run(["security", "find-generic-password", "-s", service, "-w"])
    return (r.stdout.strip() or None) if r and r.returncode == 0 else None


# ---------- Linear ----------

def numbers_by_prefix(names):
    """{"APP": [1, 2]} for the names that are issue keys."""
    out = {}
    for m in filter(None, map(ISSUE_KEY.fullmatch, sorted(names))):
        out.setdefault(m.group(1), []).append(int(m.group(2)))
    return out


def linear_issues(key, names=()):
    """Your issues in the active cycle, and how those that worktrees are named after ended: key -> {"word", "at"}."""
    named = [{"team": {"key": {"eq": team}}, "number": {"in": numbers}} for team, numbers in numbers_by_prefix(names).items()]
    asked = {"query": LINEAR_QUERY, "variables": {"any": bool(named), "named": {"or": named} if named else None}}
    try:
        d = http_json("https://api.linear.app/graphql", {"Authorization": key}, asked)
    except urllib.error.HTTPError as e:
        raise SourceError("the Linear key was refused" if e.code in (400, 401, 403) else f"Linear answered {e.code}")
    if d.get("errors"):
        raise SourceError("Linear: " + str(d["errors"][0].get("message", "error"))[:80])
    out = []
    for n in d["data"]["viewer"]["assignedIssues"]["nodes"]:
        cycle, team = n.get("cycle") or {}, n["team"]["key"]
        out.append({
            "ref": f"linear:{n['identifier']}", "key": n["identifier"], "label": n["identifier"], "title": plain(n["title"]),
            "url": n["url"], "status": n["state"]["name"], "stage": n["state"]["type"], "priority": n.get("priority") or 0,
            "labels": [x["name"] for x in n["labels"]["nodes"]], "updated": iso_ms(n["updatedAt"]), "team": team,
            "group": f"linear:{team}:{cycle.get('number')}", "heading": team,
            "note": f"Cycle {cycle.get('number')}", "ends": iso_ms(cycle.get("endsAt")),
        })
    done = {n["identifier"]: {"word": LINEAR_ENDED[n["state"]["type"]], "at": iso_ms(n["completedAt"] or n["canceledAt"])}
            for n in (d["data"].get("issues") or {}).get("nodes", []) if n["state"]["type"] in LINEAR_ENDED}
    # Linear's priority: 1 urgent … 4 low, 0 none, which goes last.
    return sorted(out, key=lambda i: (i["group"], STAGES.get(i["stage"], 9), i["priority"] or 5, -(i["updated"] or 0))), done


def team_roots(roots):
    """Linear team key -> the repo its worktrees go in, from `git config walle.linearTeam` in each repo."""
    out = {}
    for root in sorted(set(roots.values())):
        r = run(["git", "-C", root, "config", "--get-all", "walle.linearTeam"])
        for team in (r.stdout.split() if r and r.returncode == 0 else []):
            out.setdefault(team.upper(), root)
    return out


def remember_team(team, root):
    run(["git", "-C", root, "config", "--add", "walle.linearTeam", team])


def known_repos(sessions):
    """project -> main checkout of every repo walle knows: those of the sessions, from a subfolder too, and those of the
    folders Claude has run in, so a repo stays known after its transcripts are deleted."""
    repos = project_roots(sessions)
    for folder in dict.fromkeys([s["cwd"] for s in sessions if s.get("cwd")] + claude_folders()):
        root = repo_root(folder)
        if root and root not in repos.values():
            repos.setdefault(os.path.basename(root), root)
    return repos


# ---------- GitHub ----------

def github_repo(root):
    r = run(["git", "-C", root, "remote", "get-url", "origin"])
    m = GITHUB_REMOTE.search(r.stdout.strip()) if r and r.returncode == 0 else None
    return (m.group(1), m.group(2)) if m else None


def github_tokens(owner, name):
    """Tokens to try for a repo: the credential git uses for it, then gh's. Neither ever prompts."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true", "SSH_ASKPASS": "true", "GCM_INTERACTIVE": "never"}
    r = run(["git", "credential", "fill"], input=f"protocol=https\nhost=github.com\npath={owner}/{name}.git\n\n", env=env)
    if r and r.returncode == 0:
        token = next((line[9:] for line in r.stdout.splitlines() if line.startswith("password=")), "")
        if token:
            yield token
    r = run(["gh", "auth", "token", "--hostname", "github.com"])
    if r and r.returncode == 0 and r.stdout.strip():
        yield r.stdout.strip()


def open_milestone(issue):
    m = issue.get("milestone")
    return m if m and m.get("state") == "open" else None


def milestone_order(issue):
    """Open milestones first, those due soonest leading, then those without a due date, oldest first; then the rest."""
    m = open_milestone(issue)
    if not m:
        return (2, 0, 0)
    due = iso_ms(m.get("due_on"))
    return (0 if due else 1, due or 0, m.get("number") or 0)


def milestone_fields(m):
    # GitHub's due date is a day, sent as a time early on it in UTC: it's over at the end of that day where you are.
    due = iso_ms((m.get("due_on") or "")[:10] + "T23:59:59")
    return {"milestone": plain(m["title"]) or f"Milestone {m['number']}", "due": due,
            "plan": {"url": m.get("html_url"), "about": plain(m.get("description")),
                     "open": m.get("open_issues") or 0, "closed": m.get("closed_issues") or 0}}


def github_login(owner, name, headers, numbers):
    """Your login, and how the repo's issues with these numbers ended: key -> {"word", "at"}. A number that isn't an
    issue comes back null, with an error beside the data."""
    asked = " ".join(f"i{n}: issue(number: {n}) {{ state stateReason closedAt }}" for n in numbers)
    d = http_json("https://api.github.com/graphql", headers,
                  {"query": GITHUB_QUERY % asked, "variables": {"owner": owner, "name": name}})
    data = d.get("data") or {}
    if not data.get("viewer"):
        raise Refused("GitHub: " + str((d.get("errors") or [{}])[0].get("message", "error"))[:80])
    # An app's token: no issue is assigned to it, so its list would be empty.
    if data["viewer"]["login"].endswith("[bot]"):
        raise Refused("GitHub: the credential belongs to an app, not to you")
    found = {n: (data.get("repository") or {}).get(f"i{n}") for n in numbers}
    return data["viewer"]["login"], {
        f"GH-{n}": {"word": GITHUB_ENDED.get(i["stateReason"], "done"), "at": iso_ms(i["closedAt"])}
        for n, i in found.items() if i and i["state"] == "CLOSED"}


def github_headers(token):
    return {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def github_item(i, owner, name, root):
    return {
        "ref": f"github:{owner}/{name}#{i['number']}", "key": f"GH-{i['number']}", "label": f"#{i['number']}",
        "number": i["number"], "title": plain(i["title"]), "url": i["html_url"], "status": "open", "stage": "unstarted",
        "labels": [x["name"] for x in i.get("labels", [])], "updated": iso_ms(i["updated_at"]),
        "group": f"github:{root}", "heading": os.path.basename(root), "note": "GitHub", "root": root,
        **(milestone_fields(m) if (m := open_milestone(i)) else {}),
    }


def github_titled(root, number):
    """One issue of root's GitHub repo, whoever it's assigned to, or None when it can't be had."""
    owner, name = github_repo(root) or (None, None)
    for token in github_tokens(owner, name) if owner else ():
        try:
            i = http_json(f"https://api.github.com/repos/{owner}/{name}/issues/{number}", github_headers(token))
            return None if "pull_request" in i else github_item(i, owner, name, root)
        except urllib.error.HTTPError as e:
            if e.code not in (401, 403, 404):
                return None
        except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError):
            return None
    return None


def github_issues(root, names=()):
    """Open issues of root's GitHub repo: all of them when your account owns it, else those assigned to you; and how
    those that worktrees are named after ended. None when it isn't on GitHub or there's no credential for it."""
    repo = github_repo(root)
    if not repo:
        return None
    owner, name = repo
    refused = None
    for token in github_tokens(owner, name):
        h = github_headers(token)
        try:
            login, done = github_login(owner, name, h, numbers_by_prefix(names).get("GH", []))
            mine = "" if login.lower() == owner.lower() else f"&assignee={login}"
            found = http_json(f"https://api.github.com/repos/{owner}/{name}/issues?state=open&per_page=100{mine}", h,
                              pages=GITHUB_PAGES)
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 404):
                refused = Refused(f"GitHub refused the credentials ({e.code})")
                continue
            raise SourceError(f"GitHub answered {e.code}")
        except Refused as e:
            refused = e
            continue
        found = sorted((i for i in found if "pull_request" not in i), key=lambda i: (milestone_order(i), i["number"]))
        return [github_item(i, owner, name, root) for i in found], done
    if refused:
        raise refused
    return None


# ---------- cache ----------

def load_cache():
    try:
        data = json.loads(CACHE.read_text())
        return data if isinstance(data.get("sources"), dict) else {"sources": {}}
    except (OSError, ValueError):
        return {"sources": {}}


def save_cache(cache):
    try:
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE.with_suffix(".tmp")
        # Ticket titles are private: only you may read them.
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(cache, f)
        tmp.replace(CACHE)
    except OSError:
        pass


def attempt(fetch, before):
    """A source's fresh items and done issues, or on an error the ones from before with why."""
    try:
        got = fetch()
    except SourceError as e:
        error = str(e)
    except (urllib.error.URLError, OSError, ValueError, KeyError, TypeError):
        error = "offline"
    else:
        return None if got is None else {"items": got[0], "done": got[1], "at": int(time.time() * 1000), "error": None}
    return {**(before or {"items": [], "at": None}), "error": error}


def refresh(roots, cache):
    """Fetch every source again; roots is project -> repo folder. Returns the new cache, saved."""
    old, sources = cache.get("sources", {}), {}
    listed = listed_worktrees({root: root for root in roots.values()})
    names = {root: [name for name, _ in found] for root, found in listed.items()}
    key = keychain(LINEAR_KEY)
    if key:
        got = attempt(lambda: linear_issues(key, {n for found in names.values() for n in found}), old.get("linear"))
        if got:
            sources["linear"] = got
    for root in sorted(set(roots.values())):
        got = attempt(lambda: github_issues(root, names.get(root, [])), old.get(f"github:{root}"))
        if got:
            sources[f"github:{root}"] = got
    cache = {"sources": sources}
    save_cache(cache)
    return cache


def milestone_rows(gid, every, matching, folds):
    """The matching issues of a group, under a heading per milestone if any of the group's issues is in one. folds says
    by ref what you folded (True) or unfolded; the rest start folded but for the first and "No milestone". None: no folds."""
    def key(i):
        return (i.get("plan") or {}).get("url") or i.get("milestone")

    keys, out = list(dict.fromkeys(map(key, every))), []
    if not any(keys):
        return [{**i, "row": "issue"} for i in matching]
    for n, k in enumerate(keys):
        mine = [{**i, "row": "issue"} for i in matching if key(i) == k]
        if not mine:
            continue
        ref, plan = f"milestone:{gid}:{k or ''}", mine[0].get("plan") or {}
        folded = folds is not None and folds.get(ref, n > 0 and k is not None)
        out.append({"row": "milestone", "ref": ref, "title": mine[0].get("milestone") or "No milestone", "due": mine[0].get("due"),
                    "url": plan.get("url"), "about": plan.get("about"), "open": plan.get("open"), "closed": plan.get("closed"),
                    "folded": folded, "issues": mine})
        out += [] if folded else mine
    return out


def progress(milestone):
    """How far a milestone is, by GitHub's own counts, which include pull requests; without them, what a fold hides."""
    done, left = milestone.get("closed") or 0, milestone.get("open") or 0
    if done:
        return f"{done} of {done + left} done"
    left = left or (len(milestone["issues"]) if milestone["folded"] else 0)
    return f"{left} open" if left else ""


def rows(cache, query="", folds=None):
    """The Issues tab: a heading per Linear cycle and GitHub repo, then its issues, by milestone where it has any; a
    source that failed keeps its heading even when empty, so the error shows. A search shows what's folded too."""
    q, out = query.lower(), []
    order = sorted(cache.get("sources", {}).items(), key=lambda kv: (kv[0] != "linear", kv[0]))
    for sid, src in order:
        groups = {}
        for i in src.get("items", []):
            text = " ".join([i["key"], i["label"], i["title"], i["status"], i["heading"], *i["labels"]]).lower()
            if not q or q in text:
                groups.setdefault(i["group"], []).append(i)
        if not groups and src.get("error") and not q:
            groups[sid] = []
        for gid, items in groups.items():
            first = items[0] if items else {"heading": os.path.basename(sid.split(":", 1)[-1]), "note": "Linear" if sid == "linear" else "GitHub"}
            out.append({"row": "heading", "ref": f"group:{gid}", "title": first["heading"], "note": first["note"],
                        "ends": first.get("ends"), "error": src.get("error"),
                        "at": src.get("at"), "count": len(items)})
            every = [i for i in src.get("items", []) if i["group"] == gid]
            out += milestone_rows(gid, every, items, None if q else folds)
    return out


def worktree_of(issue, root):
    folder = Path(root) / ".worktrees" / issue["key"] if root else None
    return str(folder) if folder and folder.is_dir() else None


def done_issue(cache, name, root):
    """How the issue a worktree in root is named after ended, {"word", "at"}, or None while it's open or not known."""
    sources = cache.get("sources", {})
    # GH-5 is that repo's issue 5, and only a Linear team's where the repo has no GitHub issues.
    own = sources.get(f"github:{root}") if name.startswith("GH-") else None
    return ((own or sources.get("linear") or {}).get("done") or {}).get(name)


def titled(cache, root):
    """key -> issue for what a worktree in root can be named after: Linear's, and its own repo's on GitHub."""
    sources = cache.get("sources", {})
    return {i["key"]: i for sid in ("linear", f"github:{root}") for i in (sources.get(sid) or {}).get("items", [])}


def branch_type(issue, types):
    """bugfix for an issue labelled as a bug, when that type is offered; else the default type."""
    if any("bug" in x.lower() for x in issue["labels"]) and "bugfix" in types:
        return "bugfix"
    return types[0]


def worktree_name(issue):
    """What goes into the new-worktree form: the key, then the first words of the title."""
    words, kept = re.sub(r"[^A-Za-z0-9 _-]", " ", issue["title"]).split(), []
    for w in words:
        if len(" ".join(kept + [w])) > 40:
            break
        kept.append(w)
    while len(kept) > 1 and kept[-1].lower() in MINOR_WORDS:
        kept.pop()
    return " ".join([issue["key"]] + kept)


def until(ms):
    """When a cycle ends."""
    s = (ms or 0) / 1000 - time.time()
    if s <= 0:
        return "ended"
    for unit, n in (("d", 86400), ("h", 3600)):
        if s >= n:
            return f"ends in {int(s // n)}{unit}"
    return "ends today"


def days_until(ms):
    """Days by the calendar where you are, as one can last 23 or 25 hours; negative once that day is over."""
    from datetime import date
    return (date.fromtimestamp(ms / 1000) - date.fromtimestamp(time.time())).days


def due_in(days):
    """When a milestone is due, from days_until."""
    return "overdue" if days < 0 else f"in {days}d" if days else "today"
