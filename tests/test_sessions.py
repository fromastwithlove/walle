import json
import subprocess

import pytest

from walle import sessions
from walle.sessions import mark_of, next_needing, next_on_issues, note_marks, session_to_open, shown_since


def agents(monkeypatch, code, out="", err=""):
    monkeypatch.setattr(sessions.subprocess, "run", lambda argv, **kw: subprocess.CompletedProcess(argv, code, out, err))
    return sessions.claude_live()


def test_claude_live_remembers_why_claude_agents_failed(monkeypatch):
    assert agents(monkeypatch, 1, err="error: unknown command 'agents'\nmore\n") == {}
    assert sessions.agents_error() == "error: unknown command 'agents'"
    assert agents(monkeypatch, 1) == {}
    assert sessions.agents_error() == "exit 1"


def test_claude_live_forgets_the_error_once_claude_agents_works(monkeypatch):
    agents(monkeypatch, 1, err="boom")
    live = agents(monkeypatch, 0, out='[{"sessionId": "a", "status": "busy", "pid": 7}]')
    assert live == {"a": ("busy", 7, None, None)}
    assert sessions.agents_error() is None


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
