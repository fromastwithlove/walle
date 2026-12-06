import json
import subprocess

import pytest

from walle import sessions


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
