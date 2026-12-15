import json
import subprocess

import pytest

from walle import sessions
from walle.sessions import mark_of, next_needing, note_marks, shown_since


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
