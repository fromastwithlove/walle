import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from walle import sessions
from walle.common import short_names
from walle.sessions import mark_of, next_needing, next_on_issues, note_marks, session_to_open, shown_since


@pytest.fixture(autouse=True)
def nothing_remembered(monkeypatch):
    monkeypatch.setattr(sessions, "_agents_error", None)
    monkeypatch.setattr(sessions, "_last_live", {})


def agents(monkeypatch, code, out="", err=""):
    monkeypatch.setattr(sessions.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, err))
    return sessions.claude_live()


def test_claude_live_remembers_why_claude_agents_failed(monkeypatch):
    assert agents(monkeypatch, 1, err="error: unknown command 'agents'\nmore\n") is None
    assert sessions.agents_error() == "error: unknown command 'agents'"
    assert agents(monkeypatch, 1) is None
    assert sessions.agents_error() == "exit 1"


def test_claude_live_forgets_the_error_once_claude_agents_works(monkeypatch):
    agents(monkeypatch, 1, err="boom")
    live = agents(monkeypatch, 0, out='[{"sessionId": "a", "status": "busy", "pid": 7}]')
    assert live == {"a": ("busy", 7, None, None)}
    assert sessions.agents_error() is None


# ---------- claude agents fails ----------

A, B = "aaaaaaaa-1111-4111-8111-111111111111", "bbbbbbbb-2222-4222-8222-222222222222"
STARTED = 1796577449  # when the running Claude started, in epoch seconds


def timeout(argv, **kw):
    raise subprocess.TimeoutExpired(argv, kw["timeout"])


def missing(argv, **kw):
    raise FileNotFoundError(2, "No such file or directory")


def says(out, code=0, err=""):
    return lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, err)


FAILURES = {"error": says("", 1, "boom"), "timeout": timeout, "missing": missing, "text": says("5 active agents"),
            "nothing": says(""), "object": says('{"error": "x"}'), "strings": says('["x"]')}


class Home:
    """A made-up ~/.claude with a stand-in claude, which fails until told otherwise."""

    def __init__(self, folder, monkeypatch):
        self.claude, self.monkeypatch, self.trashed = folder / ".claude", monkeypatch, []
        self.records = self.claude / "sessions"
        self.records.mkdir(parents=True)
        for name, value in {"CLAUDE": self.claude, "CACHE": folder / "index.json", "CONTEXT": folder / "context.json"}.items():
            monkeypatch.setattr(sessions, name, value)
        self.agents(says("", 1, "boom"))

    def agents(self, answer):
        def run(argv, **kw):
            if argv[0] == "/usr/bin/trash":
                self.trashed += argv[1:]
                return subprocess.CompletedProcess(argv, 0, "", "")
            return answer(argv, **kw)
        self.monkeypatch.setattr(sessions.subprocess, "run", run)

    def transcript(self, sid, cwd="/work/my-app", written=STARTED + 60):
        path = self.claude / "projects" / cwd.replace("/", "-").replace(".", "-") / f"{sid}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"type": "user", "cwd": cwd, "message": {"content": "Fix login crash"}}))
        os.utime(path, (written, written))
        return path

    def record(self, sid, pid=None, cwd="/work/my-app", **fields):
        pid = pid or os.getpid()
        (self.records / f"{pid}.json").write_text(json.dumps(
            {"pid": pid, "sessionId": sid, "cwd": cwd, "startedAt": STARTED * 1000, "kind": "interactive", "status": "busy", **fields}))

    def runs(self):
        return {s["id"]: s["isLive"] for s in sessions.all_sessions()}

    def trash(self):
        sessions.trash(sessions.all_sessions(), yes=True)
        return {Path(p).stem for p in self.trashed}


@pytest.fixture
def home(tmp_path, monkeypatch):
    return Home(tmp_path, monkeypatch)


@pytest.fixture
def gone():
    """The id of a process that has ended."""
    p = subprocess.Popen(["true"])
    p.wait()
    return p.pid


# ---------- projects with the same folder name ----------

@pytest.mark.parametrize("folders, expected", [
    (["/work/api", "/work/web"], ["api", "web"]),
    (["/work/api", "/home/api", "/home/web"], ["work/api", "home/api", "web"]),
    (["/a/x/api", "/b/x/api", "/c/y/api"], ["a/x/api", "b/x/api", "y/api"]),
    (["/api", "/work/api"], ["/api", "work/api"]),
    (["/", "api", "/work/api"], ["/", "api", "work/api"]),
])
def test_a_project_has_as_many_parent_folders_in_its_name_as_it_needs(folders, expected):
    assert short_names(folders) == dict(zip(folders, expected))


@pytest.fixture
def apis(home, tmp_path):
    """Two repos called api with a session in each: the folders of work/api and home/api."""
    roots = [tmp_path / side / "api" for side in ("work", "home")]
    for sid, root in zip((A, B), roots):
        (root / ".git").mkdir(parents=True)
        home.transcript(sid, str(root))
    return [str(root) for root in roots]


def listed(project=None):
    """The list's rows, as (row, title, its project's folder)."""
    found = sessions.all_sessions(project)
    roots = sessions.project_roots(found)
    return [(r["row"], r["title"], r["folder"]) for r in sessions.tree(found, roots, sessions.listed_worktrees(roots))]


def test_two_repos_with_one_name_have_a_heading_each(apis):
    work, other = apis
    assert listed() == [("project", "home/api", other), ("session", "Fix login crash", other),
                        ("project", "work/api", work), ("session", "Fix login crash", work)]


def test_two_repos_with_one_name_keep_their_own_worktrees(home, apis):
    for root, name in zip(apis, ("APP-1", "APP-2")):
        Path(root, ".worktrees", name).mkdir(parents=True)
    home.transcript(A[:-1] + "2", f"{apis[0]}/.worktrees/APP-1")
    rows = [(row, title) for row, title, _ in listed()]
    assert rows == [("project", "home/api"), ("session", "Fix login crash"), ("worktree", "APP-2"),
                    ("project", "work/api"), ("session", "Fix login crash"), ("worktree", "APP-1"), ("session", "Fix login crash")]
    found = sessions.all_sessions()
    roots = sessions.project_roots(found)
    assert {(r["title"], r["root"]) for r in sessions.tree(found, roots, sessions.listed_worktrees(roots)) if r["row"] != "session"} == {
        ("home/api", apis[1]), ("APP-2", apis[1]), ("work/api", apis[0]), ("APP-1", apis[0])}


def test_project_finds_both_repos_by_name_and_one_by_its_longer_name(apis):
    assert [title for row, title, _ in listed("api") if row == "project"] == ["home/api", "work/api"]
    assert [title for row, title, _ in listed("work/api") if row == "project"] == ["work/api"]


def test_a_repo_whose_name_is_its_own_shows_only_that(home, apis):
    home.transcript(A[:-1] + "2", "/work/web")
    assert ("project", "web", "/work/web") in listed()


def linked(main, folder, gitdir=None):
    """A linked worktree of the repo main, as git leaves it."""
    folder.mkdir(parents=True)
    (folder / ".git").write_text(f"gitdir: {gitdir or main}/.git/worktrees/{folder.name}\n")
    return folder


def test_a_folder_inside_a_repo_of_its_name_stays_in_that_project(home, tmp_path):
    repo = tmp_path / "my-app"
    (repo / ".git").mkdir(parents=True)
    (repo / "src" / "my-app" / "my-app").mkdir(parents=True)
    for n, folder in enumerate((repo, repo / "src" / "my-app", repo / "src" / "my-app" / "my-app", repo / "src")):
        home.transcript(f"{A[:-1]}{n}", str(folder))
    assert [(title, folder) for row, title, folder in listed() if row == "project"] == [("my-app", str(repo)), ("src", str(repo / "src"))]


def test_a_repo_inside_another_of_its_name_is_a_project_of_its_own(home, tmp_path):
    for n, folder in enumerate((tmp_path / "my-app", tmp_path / "my-app" / "my-app")):
        (folder / ".git").mkdir(parents=True)
        home.transcript(f"{A[:-1]}{n}", str(folder))
    assert {folder for row, _, folder in listed() if row == "project"} == {str(tmp_path / "my-app"), str(tmp_path / "my-app" / "my-app")}


@pytest.mark.parametrize("gitdir", [None, "../../../work/api"])
def test_linked_worktrees_elsewhere_with_their_repos_name_are_in_its_project(home, apis, tmp_path, gitdir):
    for n, branch in enumerate(("one", "two")):
        home.transcript(f"{A[:-1]}{n + 2}", str(linked(apis[0], tmp_path / "trees" / branch / "api", gitdir)))
    projects = [(title, folder) for row, title, folder in listed() if row == "project"]
    assert projects == [("home/api", apis[1]), ("work/api", apis[0])]
    assert len([1 for row, _, folder in listed() if row == "session" and folder == apis[0]]) == 3


@pytest.mark.parametrize("inside", ["", "/.worktrees/APP-1", "/.claude/worktrees/try"])
def test_a_session_without_a_folder_yet_is_in_the_repo_claude_keeps_it_under(home, apis, inside):
    path = home.claude / "projects" / sessions.folder_name(apis[0] + inside) / f"{A[:-1]}2.jsonl"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({"type": "user", "message": {"content": "No folder yet"}}))
    assert ("session", "No folder yet", apis[0]) in listed()
    assert [title for row, title, _ in listed() if row == "project"] == ["home/api", "work/api"]


def test_a_session_without_a_folder_in_an_unknown_repo_has_the_end_of_claudes_name_for_it(home):
    path = home.transcript(A, "/work/other")
    path.write_text(json.dumps({"type": "user", "message": {"content": "No folder yet"}}))
    assert listed() == [("project", "other", "other"), ("session", "No folder yet", "other")]


# ---------- transcripts and folders that can't be read ----------

def unreadable(path):
    path.chmod(0)


def dangling(path):
    path.unlink()
    path.symlink_to(path.with_name("gone"))


def a_folder(path):
    path.unlink()
    path.mkdir()


as_root = pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")


@pytest.mark.parametrize("spoil", [pytest.param(unreadable, marks=as_root), dangling, a_folder])
def test_a_transcript_that_cannot_be_read_leaves_the_others_listed(home, spoil):
    home.transcript(A)
    spoil(home.transcript(B, "/work/other"))
    assert set(home.runs()) == {A}


@pytest.mark.parametrize("gone", ["the transcript being read", "the other one's folder"])
def test_a_transcript_deleted_while_walle_reads_leaves_the_other_listed(home, monkeypatch, gone):
    paths = {home.transcript(A), home.transcript(B, "/work/other")}
    parse, left = sessions.parse_claude, []

    def parse_after_a_deletion(path):
        if not left:
            other, = paths - {path}
            if gone == "the transcript being read":
                path.unlink()
                left.append(other.stem)
            else:
                shutil.rmtree(other.parent)
                left.append(path.stem)
        return parse(path)
    monkeypatch.setattr(sessions, "parse_claude", parse_after_a_deletion)
    assert list(home.runs()) == left


@as_root
def test_an_unreadable_file_history_hides_no_session(home):
    home.transcript(A)
    history = home.claude / "file-history"
    history.mkdir()
    history.chmod(0)
    try:
        assert set(home.runs()) == {A}
    finally:
        history.chmod(0o700)


def test_a_side_folder_deleted_while_walle_reads_hides_no_session(home, monkeypatch):
    home.transcript(A)
    side = home.claude / "session-env" / A
    side.mkdir(parents=True)
    where_of = sessions.where_of

    def where(cwd):
        side.rmdir()
        return where_of(cwd)
    monkeypatch.setattr(sessions, "where_of", where)
    assert set(home.runs()) == {A}


# ---------- claude agents fails, with sessions running ----------

@pytest.mark.parametrize("failure", FAILURES)
def test_a_running_session_stays_out_of_the_trash_when_claude_agents_fails(home, failure, capsys):
    home.agents(FAILURES[failure])
    home.transcript(A)
    home.transcript(B, "/work/other")
    home.record(A)
    assert home.trash() == {B}
    assert sessions.agents_error()
    assert f"skip  claude:{A}  (still running)" in capsys.readouterr().out


def test_the_records_give_a_running_sessions_status_and_process(home):
    home.transcript(A)
    home.record(A, status="waiting", waitingFor="permission prompt")
    s, = sessions.all_sessions()
    assert (s["status"], s["pid"], s["kind"], s["waitingFor"]) == ("waiting", os.getpid(), "interactive", "permission prompt")


def test_a_crashed_claudes_leftover_record_does_not_keep_its_session(home, gone):
    home.transcript(A)
    home.record(A, pid=gone)
    assert home.runs() == {A: False}


def test_a_process_walle_may_not_signal_still_runs(home, monkeypatch):
    def kill(pid, sig):
        raise PermissionError
    home.transcript(A)
    home.record(A)
    monkeypatch.setattr(sessions.os, "kill", kill)
    assert home.runs() == {A: True}


def test_without_claudes_records_walle_keeps_a_session_and_says_why(home, capsys):
    home.records.rmdir()
    home.transcript(A)
    assert home.runs() == {A: None}
    assert home.trash() == set()
    assert f"skip  claude:{A}  (may still run, as claude agents failed: boom)" in capsys.readouterr().out
    assert sessions.move_to_trash(sessions.all_sessions()) == (0, [])


@pytest.mark.parametrize("text", ["{half", "[]", "{}", '{"sessionId": ["x"], "cwd": "/"}',
                                  '{"sessionId": "x", "cwd": "/", "startedAt": "noon"}'])
def test_a_running_claudes_unreadable_record_could_be_any_sessions(home, gone, text):
    home.transcript(A)
    (home.records / f"{gone}.json").write_text(text)
    (home.records / "notes.txt").write_text(text)
    assert home.runs() == {A: False}
    (home.records / f"{os.getpid()}.json").write_text(text)
    assert home.runs() == {A: None}


@pytest.mark.parametrize("cwd, written, runs", [
    ("/work/my-app", STARTED + 60, None),  # an older Claude Code's record keeps the id from before /clear
    ("/work/my-app", STARTED - 60, False),
    ("/work/my-app/.worktrees/APP-123", STARTED + 60, False),
])
def test_a_session_written_in_a_running_claudes_folder_may_be_the_one_after_clear(home, cwd, written, runs):
    home.transcript(A)
    home.transcript(B, cwd, written)
    home.record(A)
    assert home.runs() == {A: True, B: runs}


def test_a_long_folder_name_is_cut_by_claude(home):
    cwd = "/work/" + "a" * 220
    home.transcript(A)
    path = next(home.claude.glob("projects/*/*.jsonl"))
    path.parent.rename(path.parent.with_name(cwd.replace("/", "-")[:200] + "-1x2y3z"))
    home.record(B, cwd=cwd)
    assert home.runs() == {A: None}


def test_a_finished_background_session_may_have_been_woken_since_the_last_answer(home):
    home.agents(says(json.dumps([{"sessionId": A, "status": "completed", "kind": "background"}])))
    home.transcript(A)
    (home.claude / "jobs" / A[:8]).mkdir(parents=True)
    assert home.runs() == {A: False}
    home.agents(timeout)
    assert home.runs() == {A: None}


def test_a_background_session_may_run_without_a_process(home):
    home.transcript(A)
    home.transcript(B)
    (home.claude / "jobs" / B[:8]).mkdir(parents=True)
    assert home.runs() == {A: False, B: None}


def test_a_failed_reload_goes_on_from_the_last_answer(home, gone):
    rows = [{"sessionId": A, "status": "waiting", "pid": os.getpid(), "kind": "interactive", "waitingFor": "input needed"},
            {"sessionId": B, "status": "busy", "pid": gone, "kind": "background"}]
    home.agents(says(json.dumps(rows)))
    home.transcript(A)
    home.transcript(B, "/work/other")
    before = sessions.all_sessions()
    assert home.runs() == {A: True, B: True}
    home.agents(timeout)
    a = next(s for s in sessions.all_sessions() if s["id"] == A)
    assert a == next(s for s in before if s["id"] == A)
    assert home.runs() == {A: True, B: False}
    home.record(A, status="waiting")
    assert next(s for s in sessions.all_sessions() if s["id"] == A)["waitingFor"] == "input needed"
    home.agents(says("[]"))
    assert home.runs() == {A: False, B: False}


# ---------- background sessions ----------

IDLE = {"pid": 7, "status": "idle"}
REFUSAL = f"kept aaaaaaaa: its worktree is still at {'/long' * 40}\nIt has unpushed commits."


def in_background(state, **fields):
    return {"sessionId": A, "id": A[:8], "kind": "background", "state": state, **fields}


@pytest.mark.parametrize("state, process, runs", [
    ("done", {}, False), ("failed", {}, False), ("stopped", {}, False), ("working", {}, True), ("blocked", {}, True),
    ("done", IDLE, True), ("failed", IDLE, True), ("stopped", IDLE, True), ("working", IDLE, True), ("blocked", IDLE, True),
    ("done", {"pid": 7}, True), ("paused", {}, True), (None, {}, True),
])
def test_a_background_session_without_a_process_runs_until_its_state_says_it_ended(home, state, process, runs):
    home.agents(says(json.dumps([in_background(state, **process)])))
    home.transcript(A)
    assert home.runs() == {A: runs}


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("other", [{"sessionId": A, "kind": "interactive", **IDLE}, in_background("working")])
def test_a_finished_background_session_that_was_reopened_runs(home, other, order):
    home.agents(says(json.dumps([in_background("done"), other][::order])))
    home.transcript(A)
    s, = sessions.all_sessions()
    assert (s["isLive"], s["kind"], s["pid"]) == (True, other["kind"], other.get("pid"))
    assert home.trash() == set()


@pytest.mark.parametrize("row, how", [(in_background("done"), "attach"), (in_background("working", **IDLE), "attach"),
                                      ({"sessionId": A, "kind": "interactive", **IDLE}, "--resume"), ({}, "--resume")])
def test_a_background_session_opens_in_claudes_background_service_finished_or_not(home, row, how):
    home.agents(says(json.dumps([row])))
    home.transcript(A)
    s, = sessions.all_sessions()
    assert sessions.open_argv(s) == ["claude", how, A]


@pytest.mark.parametrize("refused", [0, 1])
def test_a_finished_background_session_goes_to_the_trash_once_claude_rm_agrees(home, refused, capsys):
    asked = []

    def claude(argv, **kw):
        if argv[1] == "rm":
            asked.append(argv[2])
            return subprocess.CompletedProcess(argv, refused, "", REFUSAL)
        return subprocess.CompletedProcess(argv, 0, json.dumps([in_background("failed")]), "")
    home.agents(claude)
    home.transcript(A)
    assert home.trash() == (set() if refused else {A})
    assert asked == [A]
    assert (f"claude rm refused: {REFUSAL}" in capsys.readouterr().out) == bool(refused)


ASKED = 1796577449  # when the permission hook ran, in whole seconds as it writes them


def record(pid=42, **fields):
    folder = sessions.CLAUDE / "sessions"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{pid}.json").write_text(json.dumps({"pid": pid, "sessionId": "a", **fields}))
    return {"id": "a", "pid": pid}


@pytest.mark.parametrize("status, at, result", [
    ("busy", ASKED * 1000 + 1127, "busy"),
    ("idle", ASKED * 1000 + 2018, "idle"),
    ("waiting", ASKED * 1000 + 55, None),
    ("exited", ASKED * 1000 + 3000, None),
    ("busy", (ASKED - 1) * 1000 + 946, None),
])
def test_answered_tells_claudes_status_once_it_changed_after_the_prompt(status, at, result):
    assert sessions.answered(record(status=status, statusUpdatedAt=at), ASKED) == result


def test_answered_tells_nothing_without_a_record_of_this_session():
    assert sessions.answered({"id": "a", "pid": None}, ASKED) is None
    assert sessions.answered({"id": "a", "pid": 404}, ASKED) is None
    s = record(status="busy", statusUpdatedAt=ASKED * 1000 + 500)
    assert sessions.answered({**s, "id": "b"}, ASKED) is None
    assert sessions.answered(record(status="busy"), ASKED) is None
    (sessions.CLAUDE / "sessions" / "42.json").write_text("{not json")
    assert sessions.answered(s, ASKED) is None


@pytest.mark.parametrize("state, live, mark", [
    ("working", True, "✻"), ("permission", True, "!"), ("asking", True, "!"), ("idle", True, "●"), (None, True, "●"),
    (None, False, " "),
])
def test_mark_of_gives_the_rows_mark_for_a_sessions_state(state, live, mark):
    assert mark_of(state, live) == mark


def test_note_marks_does_not_know_since_when_a_mark_already_showed_at_first_sight():
    assert note_marks({}, {"claude:a": "●", "claude:b": "✻"}, 100) == {"claude:a": ("●", None), "claude:b": ("✻", None)}


def test_note_marks_takes_a_permission_prompts_own_time_at_first_sight():
    assert note_marks({}, {"claude:a": "!", "claude:b": "●"}, 100, {"claude:a": 40, "claude:b": 50}) == \
        {"claude:a": ("!", 40), "claude:b": ("●", None)}


def test_note_marks_keeps_the_time_while_the_mark_stays_and_starts_it_again_when_the_mark_changes():
    entered = {"claude:a": ("●", 10), "claude:b": ("✻", None), "claude:c": ("!", 30)}
    marks = {"claude:a": "●", "claude:b": "!", "claude:c": "●"}
    assert note_marks(entered, marks, 100, {"claude:b": 90}) == \
        {"claude:a": ("●", 10), "claude:b": ("!", 100), "claude:c": ("●", 100)}


def test_note_marks_forgets_a_session_that_stopped_running():
    assert note_marks({"claude:a": ("●", 10)}, {}, 100) == {}


ROWS = [{"row": "project", "ref": "project:my-app"}, {"row": "session", "ref": "claude:a"},
        {"row": "worktree", "ref": "worktree:/w/APP-123"}, {"row": "session", "ref": "claude:b"},
        {"row": "session", "ref": "claude:c"}, {"row": "project", "ref": "project:other"}, {"row": "session", "ref": "claude:d"}]


@pytest.mark.parametrize("after, found", [
    (None, "claude:a"), ("project:my-app", "claude:a"), ("claude:a", "claude:c"), ("worktree:/w/APP-123", "claude:c"),
    ("claude:c", "claude:d"), ("claude:d", "claude:a"), ("claude:gone", "claude:a"),
])
def test_next_needing_finds_the_next_session_with_a_bang_below_the_row_and_goes_round_to_the_top(after, found):
    marks = {"claude:a": "!", "claude:b": "●", "claude:c": "!", "claude:d": "!"}
    assert next_needing(ROWS, marks, after)["ref"] == found


def test_next_needing_finds_a_lone_bang_again_from_its_own_row():
    assert next_needing(ROWS, {"claude:b": "!"}, "claude:b")["ref"] == "claude:b"


def test_next_needing_finds_nothing_when_no_session_needs_you():
    assert next_needing(ROWS, {"claude:a": "✻", "claude:b": "●"}, "claude:a") is None


# The Issues tab above ROWS: #1 has the sessions b and c in its worktree, #2 has d; a is in no issue's worktree.
SCREEN = [("group:my-app", []), ("issue:1", ["claude:b", "claude:c"]), ("issue:3", []), ("issue:2", ["claude:d"])]


def presses(count, screen, needing, selected, last=None):
    """What pressing ! count times opens: (session, issue it selects), as the list does it."""
    marks, opened = {f"claude:{x}": "!" for x in needing}, []
    for _ in range(count):
        found, issue, last = next_on_issues(screen, ROWS, marks, selected, last)
        selected = issue or selected
        opened.append((found["ref"][-1], issue and issue[-1]))
    return opened


@pytest.mark.parametrize("selected, order", [
    (None, "bcda"), ("group:my-app", "bcda"), ("issue:1", "dbca"), ("issue:3", "dbca"), ("issue:2", "bcda"),
    ("issue:gone", "bcda"),
])
def test_next_on_issues_goes_down_the_issues_from_the_row_then_to_sessions_without_one_then_starts_over(selected, order):
    assert "".join(ref for ref, _ in presses(8, SCREEN, "abcd", selected)) == order * 2


def test_next_on_issues_selects_the_issue_of_the_session_and_none_for_a_session_without_one():
    assert presses(4, SCREEN, "abcd", None) == [("b", "1"), ("c", "1"), ("d", "2"), ("a", None)]


def test_next_on_issues_reaches_every_session_without_an_issue_in_the_order_of_the_sessions_tab():
    assert presses(5, [("issue:2", ["claude:d"])], "abcd", "issue:2") == [
        ("d", "2"), ("a", None), ("b", None), ("c", None), ("d", "2")]
    assert presses(5, [], "abcd", None) == [(x, None) for x in "abcda"]


def test_next_on_issues_goes_on_from_the_last_session_opened_once_that_one_is_answered():
    _, _, last = next_on_issues(SCREEN, ROWS, {"claude:b": "!", "claude:c": "!"}, None)
    assert presses(2, SCREEN, "ac", "issue:1", last) == [("c", "1"), ("a", None)]


def test_next_on_issues_starts_from_the_selected_row_when_the_last_session_opened_is_gone():
    assert presses(1, SCREEN, "abd", "issue:1", ("issue:2", "claude:gone")) == [("d", "2")]


def test_next_on_issues_opens_a_session_once_when_two_rows_have_it():
    screen = [("issue:1", ["claude:b"]), ("issue:2", ["claude:b"])]
    assert presses(3, screen, "ab", None) == [("b", "1"), ("a", None), ("b", "1")]


def test_next_on_issues_finds_nothing_only_when_no_session_needs_you():
    assert next_on_issues(SCREEN, ROWS, {"claude:a": "●"}, "issue:1") == (None, None, None)
    assert presses(1, SCREEN, "a", "issue:1") == [("a", None)]


@pytest.mark.parametrize("marks, ref", [
    ({"claude:b": "●", "claude:c": "!"}, "claude:c"), ({"claude:b": "✻", "claude:c": "●"}, "claude:b"),
    ({"claude:c": "✻"}, "claude:c"), ({}, "claude:a"),
])
def test_session_to_open_prefers_one_that_needs_you_then_a_running_one_then_the_latest(marks, ref):
    assert session_to_open([{"ref": f"claude:{x}"} for x in "abc"], marks)["ref"] == ref


def test_session_to_open_finds_none_without_sessions():
    assert session_to_open([], {}) is None


@pytest.mark.parametrize("mark, entered, ms", [
    ("●", {"claude:a": ("●", 10)}, 10_000),
    ("!", {"claude:a": ("!", 10)}, 10_000),
    ("●", {"claude:a": ("●", None)}, 50_000),
    ("✻", {"claude:a": ("✻", 10)}, 50_000),
    ("●", {"claude:a": ("!", 10)}, 50_000),
    (" ", {}, 50_000),
])
def test_shown_since_counts_a_waiting_row_from_its_mark_else_from_the_transcript(mark, entered, ms):
    assert shown_since({"ref": "claude:a", "lastActivity": 50_000}, mark, entered) == ms


# ---------- the command that moves files to the Trash ----------

@pytest.fixture
def files(tmp_path):
    made = [tmp_path / "a session.jsonl", tmp_path / "a session"]
    made[0].write_text("x")
    made[1].mkdir()
    return made


def test_to_trash_runs_the_macos_trash_by_default(monkeypatch, files):
    ran = []
    monkeypatch.setattr(sessions.subprocess, "run", lambda argv, **kw: ran.append(argv) or subprocess.CompletedProcess(argv, 0, "", ""))
    for setting in (None, "", "  "):
        if setting is not None:
            monkeypatch.setenv("WALLE_TRASH", setting)
        sessions.to_trash(*files)
    assert ran == [["/usr/bin/trash", *map(str, files)]] * 3


def test_to_trash_runs_the_command_you_set_with_its_arguments(monkeypatch, files, tmp_path):
    (tmp_path / "my bin").mkdir()
    (tmp_path / "bin").mkdir()
    command = tmp_path / "my bin" / "put"
    command.write_text('#!/bin/sh\nto=$1; shift; mv -- "$@" "$to"\n')
    command.chmod(0o755)
    monkeypatch.setenv("WALLE_TRASH", f"'{command}' {tmp_path / 'bin'}")
    sessions.to_trash(*files)
    assert sorted(p.name for p in (tmp_path / "bin").iterdir()) == ["a session", "a session.jsonl"]


@pytest.mark.parametrize("setting, why", [
    ("/nowhere/trash", "/nowhere/trash"), ("sh -c 'echo no room >&2; exit 1'", "no room"), ("false", "trash failed"), ("'open", "WALLE_TRASH")])
def test_a_failed_move_keeps_the_session_and_says_why(monkeypatch, files, setting, why):
    monkeypatch.setenv("WALLE_TRASH", setting)
    session = {"ref": "claude:1", "id": A, "isCurrent": False, "isLive": False, "status": None, "paths": [str(p) for p in files]}
    done, errors = sessions.move_to_trash([session])
    assert done == 0 and len(errors) == 1 and errors[0].startswith("error claude:1: ") and why in errors[0]
    assert all(p.exists() for p in files)
