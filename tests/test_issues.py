import json
import re
import time
import urllib.error
from datetime import datetime

import pytest

from conftest import git
from walle import cli, issues, sessions
from walle.tui import days_role
from walle.worktrees import ticket_prompt


def linear_node(key, state="Todo", kind="unstarted", updated="2026-12-01T10:00:00Z", labels=(), priority=0):
    return {"identifier": key, "title": f"Title of {key}", "url": f"https://linear.app/x/issue/{key}",
            "updatedAt": updated, "priority": priority, "state": {"name": state, "type": kind}, "labels": {"nodes": [{"name": n} for n in labels]},
            "team": {"key": key.split("-")[0]}, "cycle": {"number": 3, "endsAt": "2026-12-16T00:00:00Z"}}


def github_issue(n, pr=False):
    issue = {"number": n, "title": f"Issue {n}", "html_url": f"https://github.com/me/app/issues/{n}",
             "updated_at": "2026-12-01T10:00:00Z", "labels": [{"name": "bug"}] if n == 2 else []}
    return {**issue, "pull_request": {}} if pr else issue


class Calls(list):
    """The requests made as (url, headers, pages), and the body of each."""

    def __init__(self):
        super().__init__()
        self.bodies = []


DONE = {"word": "done", "at": issues.iso_ms("2026-12-02T10:00:00Z")}
GRAPHQL = "https://api.github.com/graphql"


def viewer(login, **found):
    """GitHub's GraphQL answer: who you are, and the issues asked for by number (i5=...)."""
    return {"data": {"viewer": {"login": login}, "repository": found}}


@pytest.fixture
def http(monkeypatch):
    """http_json answering from `answers` (url prefix -> value or exception), recording each request."""
    answers, calls = {}, Calls()

    def fake(url, headers, body=None, pages=1):
        calls.append((url, headers, pages))
        calls.bodies.append(body)
        hit = next(v for k, v in answers.items() if url.startswith(k))
        if isinstance(hit, Exception):
            raise hit
        return hit

    monkeypatch.setattr(issues, "http_json", fake)
    return answers, calls


def refused(code):
    return urllib.error.HTTPError("u", code, "no", {}, None)


def test_linear_issues_go_in_progress_first_then_newest(http):
    answers, _ = http
    answers["https://api.linear.app"] = {"data": {"viewer": {"assignedIssues": {"nodes": [
        linear_node("APP-1"), linear_node("APP-2", updated="2026-12-03T10:00:00Z"),
        linear_node("APP-3", "In Progress", "started")]}}}}
    found = issues.linear_issues("key")[0]
    assert [i["key"] for i in found] == ["APP-3", "APP-2", "APP-1"]
    assert (found[0]["team"], found[0]["note"]) == ("APP", "Cycle 3")


def test_linear_issues_of_a_stage_go_by_priority_then_none_last(http):
    answers, _ = http
    answers["https://api.linear.app"] = {"data": {"viewer": {"assignedIssues": {"nodes": [
        linear_node("APP-1", updated="2026-12-03T10:00:00Z"), linear_node("APP-2", priority=4),
        linear_node("APP-3", priority=1), linear_node("APP-4", "In Progress", "started", priority=4)]}}}}
    found = issues.linear_issues("key")[0]
    assert [(i["key"], i["priority"]) for i in found] == [("APP-4", 4), ("APP-3", 1), ("APP-2", 4), ("APP-1", 0)]


def test_a_refused_linear_key_says_so(http):
    http[0]["https://api.linear.app"] = refused(401)
    with pytest.raises(issues.SourceError, match="Linear key was refused"):
        issues.linear_issues("bad")


@pytest.mark.parametrize("login, query", [("me", "state=open&per_page=100"), ("someone", "assignee=someone")])
def test_github_lists_all_issues_of_your_own_repo_and_only_yours_elsewhere(http, monkeypatch, repo, login, query):
    git(repo, "remote", "set-url", "origin", "git@github.com:me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["t"]))
    answers, calls = http
    answers[GRAPHQL] = viewer(login)
    answers["https://api.github.com/repos/me/app/issues"] = [github_issue(2), github_issue(1), github_issue(3, pr=True)]
    found, _ = issues.github_issues(str(repo))
    assert [(i["key"], i["label"]) for i in found] == [("GH-1", "#1"), ("GH-2", "#2")]
    assert query in calls[-1][0] and (login == "someone") == ("assignee" in calls[-1][0])
    assert calls[-1][2] == issues.GITHUB_PAGES and calls[-1][1]["X-GitHub-Api-Version"] == "2022-11-28"


def test_github_issues_go_by_open_milestone_due_soonest_then_undated_oldest_then_none(http, monkeypatch, repo):
    git(repo, "remote", "set-url", "origin", "git@github.com:me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["t"]))
    answers, _ = http
    answers[GRAPHQL] = viewer("me")

    def milestone(number, due=None, state="open"):
        return {"number": number, "title": f"M{number}", "state": state, "due_on": due}

    older, newer = milestone(1), milestone(2)
    soon, sooner, done = milestone(3, "2027-02-01T08:00:00Z"), milestone(4, "2027-01-01T08:00:00Z"), milestone(5, state="closed")
    found = [(1, None), (2, older), (3, soon), (4, newer), (5, sooner), (6, done), (7, sooner), (8, older)]
    answers["https://api.github.com/repos/me/app/issues"] = [{**github_issue(n), "milestone": m} for n, m in found]
    got, _ = issues.github_issues(str(repo))
    assert [i["number"] for i in got] == [5, 7, 3, 2, 8, 4, 1, 6]
    assert (got[0]["milestone"], got[0]["due"]) == ("M4", issues.iso_ms("2027-01-01T23:59:59"))
    assert got[3]["milestone"] == "M1" and got[3]["due"] is None
    assert "milestone" not in got[-1] and "milestone" not in got[-2]


def test_a_github_issue_keeps_what_its_milestone_says_without_another_request(http, monkeypatch, repo):
    git(repo, "remote", "set-url", "origin", "git@github.com:me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["t"]))
    answers, calls = http
    answers[GRAPHQL] = viewer("me")
    full = {"number": 1, "title": "1.2 🚀", "state": "open", "due_on": None, "html_url": "https://github.com/me/app/milestone/1",
            "description": "Login 🔑 first,\r\nthen settings", "open_issues": 4, "closed_issues": 2}
    bare = {"number": 2, "title": "🚀", "state": "open", "due_on": None, "description": None}
    answers["https://api.github.com/repos/me/app/issues"] = [{**github_issue(1), "milestone": full}, {**github_issue(2), "milestone": bare}]
    (first, second), _ = issues.github_issues(str(repo))
    assert first["milestone"] == "1.2"
    assert first["plan"] == {"url": full["html_url"], "about": "Login first, then settings", "open": 4, "closed": 2}
    assert second["milestone"] == "Milestone 2" and second["plan"] == {"url": None, "about": "", "open": 0, "closed": 0}
    assert len(calls) == 2


def planned(*issues_of, root="/r/app"):
    """A cache with one repo's issues, given as (number, milestone or None), in the order they're fetched in."""
    items = [{"ref": f"github:me/app#{n}", "key": f"GH-{n}", "label": f"#{n}", "number": n, "title": f"Issue {n}", "status": "open",
              "labels": [], "group": f"github:{root}", "heading": "app", "note": "GitHub",
              **({"milestone": m, "due": None, "plan": {"url": f"u/{m}", "about": "", "open": 3, "closed": 1}} if m else {})}
             for n, m in issues_of]
    return {"sources": {f"github:{root}": {"items": items, "at": 1, "error": None}}}


def names(rows):
    return [r.get("label") or r["title"] for r in rows]


PLANNED = planned((12, "1.2"), (15, "1.2"), (8, "Later"), (3, None))
LATER, NO_MILESTONE = "milestone:github:/r/app:u/Later", "milestone:github:/r/app:"


def test_rows_put_a_heading_before_each_milestones_issues_and_those_in_none():
    assert names(issues.rows(PLANNED)) == ["app", "1.2", "#12", "#15", "Later", "#8", "No milestone", "#3"]
    assert [r["ref"] for r in issues.rows(PLANNED) if r["row"] == "milestone"][1:] == [LATER, NO_MILESTONE]


def test_rows_of_a_repo_without_milestones_have_no_milestone_heading():
    assert names(issues.rows(planned((1, None), (2, None)), folds={})) == ["app", "#1", "#2"]


def test_rows_name_repos_with_one_name_by_their_folders_and_a_search_finds_them():
    cache = {"sources": {**planned((1, None), root="/work/app")["sources"], **planned((2, None), root="/home/app")["sources"],
                         "github:/old/app": {"items": [], "at": None, "error": "offline"}, **planned((3, None), root="/home/web")["sources"]}}
    assert names(issues.rows(cache)) == ["home/app", "#2", "web", "#3", "old/app", "work/app", "#1"]
    assert names(issues.rows(cache, "work/app")) == ["work/app", "#1"]


def test_rows_start_with_every_milestone_folded_but_the_first_and_no_milestone():
    found = issues.rows(PLANNED, folds={})
    assert names(found) == ["app", "1.2", "#12", "#15", "Later", "No milestone", "#3"]
    later = next(r for r in found if r["ref"] == LATER)
    assert later["folded"] and names(later["issues"]) == ["#8"]


def test_rows_fold_and_unfold_what_was_chosen():
    folds = {LATER: False, NO_MILESTONE: True}
    assert names(issues.rows(PLANNED, folds=folds)) == ["app", "1.2", "#12", "#15", "Later", "#8", "No milestone"]


def test_a_search_shows_folded_matches_and_hides_milestones_without_any():
    assert names(issues.rows(PLANNED, "#8", {LATER: True})) == ["app", "Later", "#8"]
    assert names(issues.rows(PLANNED, "issue 3", {})) == ["app", "No milestone", "#3"]


def test_rows_group_the_milestones_of_a_cache_from_before_they_kept_their_details():
    cache = planned((12, "1.2"), (8, "Later"), (3, None))
    for i in cache["sources"]["github:/r/app"]["items"]:
        i.pop("plan", None)
    found = issues.rows(cache, folds={})
    assert names(found) == ["app", "1.2", "#12", "Later", "No milestone", "#3"]
    assert [issues.progress(r) for r in found if r["row"] == "milestone"] == ["", "1 open", ""]


@pytest.mark.parametrize("done, left, text", [(2, 4, "2 of 6 done"), (0, 9, "9 open"), (5, 0, "5 of 5 done")])
def test_progress_counts_what_is_done_once_something_is(done, left, text):
    assert issues.progress({"closed": done, "open": left, "folded": False, "issues": []}) == text


def test_the_issues_command_prints_milestones_with_every_issue(monkeypatch, capsys):
    monkeypatch.setattr(cli, "all_sessions", lambda: [])
    monkeypatch.setattr(issues, "known_repos", lambda sessions: [])
    monkeypatch.setattr(issues, "refresh", lambda roots, cache: PLANNED)
    cli.cmd_issues(False)
    lines = [re.sub(r"\x1b\[\d*m", "", line) for line in capsys.readouterr().out.splitlines()]
    assert [line.split("  ")[0] if line[:1] != " " else line.rstrip() for line in lines if line] == [
        "app", "  1.2  1 of 4 done", "    #12          open         Issue 12", "    #15          open         Issue 15",
        "  Later  1 of 4 done", "    #8           open         Issue 8", "  No milestone", "    #3           open         Issue 3"]


def test_the_issues_command_says_today_for_a_milestone_and_hours_for_a_cycle(monkeypatch, capsys):
    monkeypatch.setattr(issues.time, "time", lambda: 1_000_000)
    cache = planned((12, "1.2"))
    item = cache["sources"]["github:/r/app"]["items"][0]
    item["due"] = 1_000_000 * 1000
    cycle = {**item, "group": "linear:APP:3", "heading": "APP", "note": "Cycle 3",
             "ends": (1_000_000 + 3 * 3600) * 1000, "milestone": None, "plan": None}
    cache["sources"]["linear"] = {"items": [cycle], "at": 1, "error": None}
    monkeypatch.setattr(cli, "all_sessions", lambda: [])
    monkeypatch.setattr(issues, "known_repos", lambda sessions: [])
    monkeypatch.setattr(issues, "refresh", lambda roots, cached: cache)
    cli.cmd_issues(False)
    out = re.sub(r"\x1b\[\d*m", "", capsys.readouterr().out)
    assert "APP  Cycle 3  ends in 3h\n" in out and "  1.2  today  1 of 4 done\n" in out


@pytest.mark.parametrize("left, text", [
    (-1, "ended"), (60, "ends today"), (3 * 3600, "ends in 3h"), (5 * 86400, "ends in 5d")])
def test_until_says_when_a_cycle_ends(monkeypatch, left, text):
    monkeypatch.setattr(issues.time, "time", lambda: 1_000_000)
    assert issues.until((1_000_000 + left) * 1000) == text


@pytest.fixture
def at(monkeypatch):
    """Sets the time zone, as POSIX writes it (UTC-1 is an hour ahead), and the local time."""
    def set_to(zone, local):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        now = datetime.fromisoformat(local).timestamp()
        monkeypatch.setattr(time, "time", lambda: now)

    yield set_to
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize("zone", ["UTC0", "UTC-1", "UTC+8", "UTC-13"])
@pytest.mark.parametrize("due_on", ["2026-12-21T00:00:00Z", "2026-12-21T08:00:00Z"])
@pytest.mark.parametrize("local, text, role", [
    ("2026-12-17T09:00", "in 4d", "success"), ("2026-12-18T09:00", "in 3d", "note"), ("2026-12-20T00:00", "in 1d", "note"),
    ("2026-12-20T18:00", "in 1d", "note"), ("2026-12-21T00:00", "today", "error"), ("2026-12-21T18:00", "today", "error"),
    ("2026-12-22T00:00", "overdue", "error"),
])
def test_a_milestone_is_overdue_only_once_its_due_day_is_over_where_you_are(at, zone, due_on, local, text, role):
    at(zone, local)
    due = issues.milestone_fields({"number": 1, "title": "1.2", "due_on": due_on})["due"]
    days = issues.days_until(due)
    assert (issues.due_in(days), days_role(days)) == (text, role)


@pytest.mark.parametrize("day, local, text", [
    ("2027-10-31", "2027-10-31T00:30", "today"),  # 25 hours long
    ("2027-03-28", "2027-03-27T23:30", "in 1d"),  # 23 hours long
    ("2027-03-31", "2027-03-27T23:30", "in 4d"),
])
def test_a_day_when_the_clocks_change_counts_as_one(at, day, local, text):
    at("CET-1CEST,M3.5.0,M10.5.0/3", local)
    due = issues.milestone_fields({"number": 1, "title": "1.2", "due_on": f"{day}T00:00:00Z"})["due"]
    assert issues.due_in(issues.days_until(due)) == text


class Page:
    def __init__(self, body, link=None):
        self.body, self.headers = body, {"Link": link} if link else {}

    def read(self):
        return self.body.encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_a_list_follows_the_next_page_links_up_to_the_limit(monkeypatch):
    asked = []

    def urlopen(request, timeout):
        asked.append(request.full_url)
        n = len(asked)
        return Page(f"[{n}]", f'<https://api.github.com/x?page={n + 1}>; rel="next", <https://api.github.com/x?page=9>; rel="last"')

    monkeypatch.setattr(issues.urllib.request, "urlopen", urlopen)
    assert issues.http_json("https://api.github.com/x?page=1", {}, pages=3) == [1, 2, 3]
    assert asked == [f"https://api.github.com/x?page={n}" for n in (1, 2, 3)]
    asked.clear()
    monkeypatch.setattr(issues.urllib.request, "urlopen", lambda request, timeout: asked.append(1) or Page("[1, 2]"))
    assert issues.http_json("https://api.github.com/x", {}, pages=3) == [1, 2] and len(asked) == 1
    assert issues.http_json("https://api.github.com/x", {}) == [1, 2]


def test_github_tries_the_next_credential_when_one_is_refused(http, monkeypatch, repo):
    git(repo, "remote", "set-url", "origin", "https://github.com/me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["work", "personal"]))
    answers, calls = http

    def user(url, headers, body=None, pages=1):
        calls.append(headers["Authorization"])
        if headers["Authorization"] == "Bearer work":
            raise refused(404)
        return viewer("me") if url == GRAPHQL else [github_issue(1)]

    monkeypatch.setattr(issues, "http_json", user)
    assert [i["key"] for i in issues.github_issues(str(repo))[0]] == ["GH-1"]
    assert calls[0] == "Bearer work" and calls[-1] == "Bearer personal"


@pytest.mark.parametrize("answer, error", [
    ({"data": None, "errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}, "API rate limit exceeded"),
    (viewer("helper[bot]"), "belongs to an app"),
])
def test_github_tries_the_next_credential_when_one_gives_no_login_of_yours(monkeypatch, repo, answer, error):
    git(repo, "remote", "set-url", "origin", "https://github.com/me/app.git")
    monkeypatch.setattr(issues, "http_json", lambda url, headers, body=None, pages=1: [github_issue(1)] if url != GRAPHQL else (
        answer if headers["Authorization"] == "Bearer first" else viewer("me")))
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["first", "second"]))
    assert [i["key"] for i in issues.github_issues(str(repo))[0]] == ["GH-1"]
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["first"]))
    with pytest.raises(issues.SourceError, match=error):
        issues.github_issues(str(repo))


def test_github_is_left_out_without_a_github_remote_or_credentials(monkeypatch, repo):
    assert issues.github_issues(str(repo)) is None
    git(repo, "remote", "set-url", "origin", "https://github.com/me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter([]))
    assert issues.github_issues(str(repo)) is None


def test_repos_come_from_sessions_their_subfolders_and_the_folders_claude_ran_in(monkeypatch, repo, tmp_path):
    other, plain_folder = tmp_path / "other", tmp_path / "notes"
    git(tmp_path, "init", "-q", str(other))
    (other / "src").mkdir()
    plain_folder.mkdir()
    folders = [str(other / "src"), str(plain_folder), str(tmp_path / "gone"), str(repo)]
    monkeypatch.setattr(sessions, "CLAUDE_JSON", tmp_path / ".claude.json")
    sessions.CLAUDE_JSON.write_text(json.dumps({"projects": {f: {} for f in folders}}))
    (repo / "src").mkdir()
    in_subfolder = {"folder": str(repo / "src"), "cwd": str(repo / "src"), "root": None, "worktreePath": None}
    assert issues.known_repos([in_subfolder]) == [str(repo), str(other)]
    assert issues.known_repos([{**in_subfolder, "folder": str(repo), "root": str(repo)}]) == [str(repo), str(other)]


def test_repos_with_one_name_are_all_known(monkeypatch, tmp_path):
    roots = [tmp_path / side / "api" for side in ("work", "home", "old")]
    for root in roots:
        git(tmp_path, "init", "-q", str(root))
    monkeypatch.setattr(issues, "claude_folders", lambda: [str(roots[2])])
    found = [{"folder": str(root), "cwd": str(root), "root": None, "worktreePath": None} for root in roots[:2]]
    gone = str(tmp_path / "gone" / "api")
    found.append({"folder": gone, "cwd": f"{gone}/.worktrees/APP-1", "root": gone, "worktreePath": f"{gone}/.worktrees/APP-1"})
    assert issues.known_repos(found) == list(map(str, roots))


@pytest.mark.parametrize("text", ["[]", '"text"', '{"projects": ["/a"]}', '{"projects": null}', "not json"])
def test_claude_folders_are_none_when_its_file_looks_unexpected(monkeypatch, tmp_path, text):
    monkeypatch.setattr(sessions, "CLAUDE_JSON", tmp_path / ".claude.json")
    sessions.CLAUDE_JSON.write_text(text)
    assert sessions.claude_folders() == []
    monkeypatch.setattr(sessions, "CLAUDE_JSON", tmp_path / "missing.json")
    assert sessions.claude_folders() == []


def test_a_failed_refresh_keeps_the_cached_issues_with_the_error(monkeypatch):
    monkeypatch.setattr(issues, "keychain", lambda service: "key")
    monkeypatch.setattr(issues, "linear_issues", lambda key, names: ([{"key": "APP-1"}], {"APP-2": DONE}))
    first = issues.refresh([], {"sources": {}})
    assert first["sources"]["linear"]["items"] == [{"key": "APP-1"}] and issues.load_cache() == first
    assert issues.CACHE.stat().st_mode & 0o077 == 0

    def offline(key, names):
        raise urllib.error.URLError("no network")

    monkeypatch.setattr(issues, "linear_issues", offline)
    second = issues.refresh([], first)["sources"]["linear"]
    assert second["items"] == [{"key": "APP-1"}] and second["at"] == first["sources"]["linear"]["at"]
    assert second["error"] == "offline"
    assert second["done"] == {"APP-2": DONE}


def test_linear_is_left_out_without_a_key(monkeypatch):
    monkeypatch.setattr(issues, "keychain", lambda service: None)
    assert issues.refresh([], {"sources": {"linear": {"items": [], "at": 1, "error": None}}}) == {"sources": {}}


def test_rows_put_linear_first_and_search_keys_titles_and_labels(http):
    http[0]["https://api.linear.app"] = {"data": {"viewer": {"assignedIssues": {"nodes": [linear_node("APP-1", labels=["Bug"])]}}}}
    cache = {"sources": {
        "github:/r/app": {"items": [{**github_issue(5), "key": "GH-5", "label": "#5", "title": "Fix login", "status": "open",
                                     "labels": [], "group": "github:/r/app", "heading": "app", "note": "GitHub"}],
                          "at": 1, "error": None},
        "linear": {"items": issues.linear_issues("key")[0], "at": 1, "error": None},
        "github:/r/gone": {"items": [], "at": None, "error": "offline"},
    }}
    assert [(r["row"], r.get("key") or r["title"]) for r in issues.rows(cache)] == [
        ("heading", "APP"), ("issue", "APP-1"), ("heading", "app"), ("issue", "GH-5"), ("heading", "gone")]
    assert [r.get("key") for r in issues.rows(cache, "bug")] == [None, "APP-1"]
    assert [r.get("key") for r in issues.rows(cache, "#5")] == [None, "GH-5"]


def test_the_form_gets_the_key_and_the_first_words_of_the_title():
    issue = {"key": "APP-7", "title": "🍎 Show the login screen again after the session runs out on a tablet", "labels": ["Bug"]}
    assert issues.worktree_name(issue) == "APP-7 Show the login screen again after"
    assert issues.worktree_name({"key": "GH-1", "title": "Diff pane: `d` shows the diff of the folder"}) == "GH-1 Diff pane d shows the diff of the folder"
    assert issues.branch_type(issue, ["feature", "bugfix"]) == "bugfix"
    assert issues.branch_type(issue, ["feat", "fix"]) == "feat"
    assert issues.branch_type({**issue, "labels": []}, ["feature", "bugfix"]) == "feature"


def test_titled_finds_linears_issues_and_the_repos_own_github_ones():
    def source(*keys, title):
        return {"items": [{"key": k, "title": title} for k in keys]}

    cache = {"sources": {"github:/x/app": source("GH-1", title="here"), "github:/x/other": source("GH-1", "GH-2", title="other"),
                         "linear": source("APP-1", "GH-1", title="linear")}}
    assert {k: i["title"] for k, i in issues.titled(cache, "/x/app").items()} == {"APP-1": "linear", "GH-1": "here"}


def test_one_github_issue_is_asked_for_with_the_credential_that_works(monkeypatch, repo):
    git(repo, "remote", "set-url", "origin", "https://github.com/me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["work", "personal"]))

    def answer(url, headers, body=None, pages=1):
        assert url == "https://api.github.com/repos/me/app/issues/2"
        if headers["Authorization"] == "Bearer work":
            raise refused(404)
        return github_issue(2)

    monkeypatch.setattr(issues, "http_json", answer)
    found = issues.github_titled(str(repo), 2)
    assert (found["key"], found["number"], found["title"], found["labels"]) == ("GH-2", 2, "Issue 2", ["bug"])


# Named, as pytest can't name an HTTPError without a body on Python 3.9.
@pytest.mark.parametrize("answer", [
    github_issue(2, pr=True), refused(404), refused(500), urllib.error.URLError("offline"), [], {}
], ids=["pull request", "404", "500", "offline", "list", "empty"])
def test_a_github_issue_that_cannot_be_had_is_none(http, monkeypatch, repo, answer):
    git(repo, "remote", "set-url", "origin", "https://github.com/me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["t"]))
    http[0]["https://api.github.com/repos/me/app/issues/2"] = answer
    assert issues.github_titled(str(repo), 2) is None


def test_no_github_issue_is_asked_for_without_a_github_remote_or_a_credential(http, monkeypatch, repo):
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter([]))
    assert issues.github_titled(str(repo), 2) is None
    git(repo, "remote", "set-url", "origin", "https://github.com/me/app.git")
    assert issues.github_titled(str(repo), 2) is None and not http[1]


def test_a_linear_team_remembers_its_repo(repo):
    assert issues.team_roots([str(repo)]) == {}
    issues.remember_team("APP", str(repo))
    assert issues.team_roots([str(repo)]) == {"APP": str(repo)}


def test_an_issue_has_a_worktree_once_its_folder_exists(repo):
    issue = {"key": "GH-4"}
    assert issues.worktree_of(issue, str(repo)) is None
    (repo / ".worktrees" / "GH-4").mkdir(parents=True)
    assert issues.worktree_of(issue, str(repo)) == str(repo / ".worktrees" / "GH-4")


def test_a_github_issue_prompt_names_its_url_and_number():
    url = "https://github.com/me/app/issues/4"
    assert ticket_prompt(url, None, 4) == f"Read ticket {url} and sum up what it asks for. Don't change any code yet."


def test_linear_says_how_and_when_the_issues_of_the_worktrees_ended(http):
    def ended(key, kind, completed=None, canceled=None):
        return {"identifier": key, "completedAt": completed, "canceledAt": canceled, "state": {"type": kind}}

    when = "2026-12-02T10:00:00Z"
    answers, calls = http
    answers["https://api.linear.app"] = {"data": {"viewer": {"assignedIssues": {"nodes": [linear_node("APP-1")]}}, "issues": {"nodes": [
        ended("APP-1", "started"), ended("APP-2", "completed", completed=when), ended("WEB-3", "canceled", canceled=when),
        ended("WEB-4", "duplicate", canceled=when)]}}}
    found, done = issues.linear_issues("key", ["APP-1", "APP-2", "WEB-3", "WEB-4", "try-parser", "APP-007", "app-2"])
    assert [i["key"] for i in found] == ["APP-1"]
    assert done == {"APP-2": DONE, "WEB-3": {**DONE, "word": "canceled"}, "WEB-4": {**DONE, "word": "canceled"}}
    assert len(calls) == 1
    assert calls.bodies[0]["variables"] == {"any": True, "named": {"or": [
        {"team": {"key": {"eq": "APP"}}, "number": {"in": [1, 2]}}, {"team": {"key": {"eq": "WEB"}}, "number": {"in": [3, 4]}}]}}


def test_linear_isnt_asked_about_worktrees_when_none_is_named_after_an_issue(http):
    answers, calls = http
    answers["https://api.linear.app"] = {"data": {"viewer": {"assignedIssues": {"nodes": []}}}}
    assert issues.linear_issues("key", ["try-parser"]) == ([], {})
    assert calls.bodies[0]["variables"] == {"any": False, "named": None}


def test_github_says_how_and_when_the_issues_of_the_worktrees_ended_without_another_request(http, monkeypatch, repo):
    git(repo, "remote", "set-url", "origin", "git@github.com:me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["t"]))
    when = "2026-12-02T10:00:00Z"
    answers, calls = http
    answers[GRAPHQL] = {**viewer(
        "me", i1={"state": "OPEN", "stateReason": None, "closedAt": None},
        i2={"state": "CLOSED", "stateReason": "COMPLETED", "closedAt": when},
        i3={"state": "CLOSED", "stateReason": "NOT_PLANNED", "closedAt": when},
        i4={"state": "CLOSED", "stateReason": None, "closedAt": when}, i9=None),
        "errors": [{"type": "NOT_FOUND", "path": ["repository", "i9"], "message": "no issue 9"}]}
    answers["https://api.github.com/repos/me/app/issues"] = [github_issue(1)]
    found, done = issues.github_issues(str(repo), ["GH-1", "GH-2", "GH-3", "GH-4", "GH-9", "APP-5", "GH-99999999999"])
    assert [i["key"] for i in found] == ["GH-1"]
    assert done == {"GH-2": DONE, "GH-3": {**DONE, "word": "closed"}, "GH-4": DONE}
    assert [url for url, _, _ in calls] == [GRAPHQL, calls[1][0]]
    assert calls.bodies[0]["variables"] == {"owner": "me", "name": "app"}
    assert [n for n in (1, 2, 3, 4, 5, 9) if f"issue(number: {n})" in calls.bodies[0]["query"]] == [1, 2, 3, 4, 9]
    assert "99999999999" not in calls.bodies[0]["query"]


def test_github_lists_the_issues_of_a_repo_graphql_doesnt_find(http, monkeypatch, repo):
    git(repo, "remote", "set-url", "origin", "git@github.com:me/app.git")
    monkeypatch.setattr(issues, "github_tokens", lambda owner, name: iter(["t"]))
    answers, _ = http
    answers[GRAPHQL] = {"data": {"viewer": {"login": "me"}, "repository": None}, "errors": [{"type": "NOT_FOUND", "message": "x"}]}
    answers["https://api.github.com/repos/me/app/issues"] = [github_issue(1)]
    found, done = issues.github_issues(str(repo), ["GH-2"])
    assert [i["key"] for i in found] == ["GH-1"] and done == {}


def test_refresh_asks_each_repo_for_its_own_worktrees_and_linear_for_all(monkeypatch, tmp_path):
    asked = {}
    for name in ("app/.worktrees/GH-1", "app/.worktrees/APP-2", "web/.worktrees/GH-7", "bare"):
        (tmp_path / name).mkdir(parents=True)
    monkeypatch.setattr(issues, "keychain", lambda service: "key")
    monkeypatch.setattr(issues, "linear_issues", lambda key, names: asked.update(linear=sorted(names)) or ([], {}))
    monkeypatch.setattr(issues, "github_issues", lambda root, names: asked.update({root: sorted(names)}) or ([], {"GH-1": DONE}))
    roots = {name: str(tmp_path / name) for name in ("app", "web", "bare")}
    sources = issues.refresh(list(roots.values()), {"sources": {}})["sources"]
    assert asked == {"linear": ["APP-2", "GH-1", "GH-7"], roots["app"]: ["APP-2", "GH-1"], roots["web"]: ["GH-7"], roots["bare"]: []}
    assert sources[f"github:{roots['app']}"]["done"] == {"GH-1": DONE}


def test_a_worktrees_issue_is_done_by_its_own_repo_or_linear():
    linear, closed = {**DONE, "word": "canceled"}, {**DONE, "word": "closed"}
    cache = {"sources": {"linear": {"items": [], "done": {"APP-1": DONE, "GH-5": linear}},
                         "github:/r/app": {"items": [], "done": {"GH-5": closed}},
                         "github:/r/web": {"items": [], "done": {}},
                         "github:/r/old": {"items": []}}}
    assert issues.done_issue(cache, "GH-5", "/r/app") == closed
    assert issues.done_issue(cache, "GH-5", "/r/web") is None
    assert issues.done_issue(cache, "GH-5", "/r/old") is None
    assert issues.done_issue(cache, "GH-5", "/r/elsewhere") == linear
    assert issues.done_issue(cache, "APP-1", "/r/web") == DONE
    assert issues.done_issue(cache, "try-parser", "/r/app") is None
    assert issues.done_issue({"sources": {}}, "APP-1", None) is None
