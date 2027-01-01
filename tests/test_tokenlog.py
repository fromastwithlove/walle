import json
import os
import sqlite3
import stat
import sys

import pytest

from walle import sessions, tokenlog
from walle.common import WalleError

A, B = "11111111-1111-4111-8111-111111111111", "22222222-2222-4222-8222-222222222222"
USAGE = {"input_tokens": 3, "cache_creation_input_tokens": 30, "cache_read_input_tokens": 1000, "output_tokens": 50,
         "cache_creation": {"ephemeral_5m_input_tokens": 10, "ephemeral_1h_input_tokens": 20}}
SPENT = (3, 10, 20, 1000, 50)


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(tokenlog, "CLAUDE", tmp_path / "claude")
    monkeypatch.setattr(tokenlog, "DB", tmp_path / "state" / "walle" / "tokens.db")
    return tmp_path


def reply(mid, usage=USAGE, time="2026-12-15T10:42:07.123Z", model="claude-opus-5-5", **line):
    return {"type": "assistant", "timestamp": time, "cwd": "/src/my-app", "gitBranch": "main",
            "message": {"id": mid, "model": model, "usage": usage}, **line}


def transcript(home, sid, *lines, subagent=None, born=None):
    path = home / "claude" / "projects" / "-src-my-app" / f"{sid}.jsonl"
    if subagent:
        path = path.with_suffix("") / "subagents" / subagent
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((x if isinstance(x, str) else json.dumps(x)) + "\n" for x in lines))
    if born:
        os.utime(path, (born, born))  # an earlier mtime takes the birth time back with it, on macOS too
    return path


def rows(columns="session, input, cache_5m, cache_1h, cache_read, output"):
    db = sqlite3.connect(tokenlog.DB)
    try:
        return sorted(db.execute(f"SELECT {columns} FROM tokens"))
    finally:
        db.close()


def test_a_reply_is_kept_with_its_time_model_place_and_kinds_of_tokens(home):
    transcript(home, A, {"type": "user", "message": {"content": "Fix login crash"}}, reply("msg_1"))
    tokenlog.record()
    assert rows("session, cwd, branch, model, subagent, time, input, cache_5m, cache_1h, cache_read, output") == [
        (A, "/src/my-app", "main", "claude-opus-5-5", 0, 1797331327, *SPENT)]
    assert b"login" not in tokenlog.DB.read_bytes()


def test_repeated_lines_of_a_reply_count_once_with_the_most_tokens(home):
    transcript(home, A, reply("msg_1", {**USAGE, "output_tokens": 1}), reply("msg_1"), reply("msg_1", {**USAGE, "output_tokens": 2}))
    tokenlog.record()
    assert rows() == [(A, *SPENT)]


def test_reading_again_changes_nothing_and_a_grown_transcript_adds_only_what_is_new(home):
    path = transcript(home, A, reply("msg_1"))
    tokenlog.record()
    tokenlog.record([path])
    os.utime(path, (1, 1))
    tokenlog.record()
    assert rows() == [(A, *SPENT)]
    transcript(home, A, reply("msg_1"), reply("msg_2"))
    tokenlog.record()
    assert rows() == [(A, *SPENT)] * 2


def test_a_transcript_that_has_not_changed_is_not_read_again(home, monkeypatch):
    transcript(home, A, reply("msg_1"))
    changed = transcript(home, B, reply("msg_2"))
    tokenlog.record()
    read, spent = [], tokenlog.spent
    monkeypatch.setattr(tokenlog, "spent", lambda path, subagent: read.append(path) or spent(path, subagent))
    transcript(home, B, reply("msg_2"), reply("msg_3"))
    tokenlog.record()
    assert read == [str(changed)]


def test_subagents_count_towards_their_session_marked_as_such(home):
    transcript(home, A, reply("msg_1"), reply("msg_2", isSidechain=True))
    transcript(home, A, reply("msg_3", model="claude-haiku-5-5", sessionId=A), subagent="agent-1.jsonl")
    transcript(home, A, reply("msg_4"), subagent="workflows/wf_1/agent-2.jsonl")
    tokenlog.record()
    assert rows("session, subagent, model") == [
        (A, 0, "claude-opus-5-5"), (A, 1, "claude-haiku-5-5"), (A, 1, "claude-opus-5-5"), (A, 1, "claude-opus-5-5")]


def test_a_subagent_that_repeats_its_session_leaves_the_replies_to_it(home):
    transcript(home, A, reply("msg_1"), born=2000)
    transcript(home, A, reply("msg_1"), reply("msg_2"), subagent="agent-1.jsonl", born=1000)
    tokenlog.record()
    assert rows("subagent, output") == [(0, 50), (1, 50)]


def test_a_fork_adds_only_its_own_replies_even_once_the_original_is_gone(home):
    original = transcript(home, B, reply("msg_1"), reply("msg_2"), born=1000)
    transcript(home, A, reply("msg_1"), reply("msg_2"), born=2000)
    tokenlog.record()
    assert rows("session") == [(B,), (B,)]
    original.unlink()
    transcript(home, A, reply("msg_1"), reply("msg_2"), reply("msg_3"))
    tokenlog.record()
    assert rows("session") == [(A,), (B,), (B,)]


def test_an_advisor_counts_with_its_own_model(home):
    advice = {"type": "advisor_message", "model": "claude-fable-5-2", "input_tokens": 700, "output_tokens": 80}
    transcript(home, A, reply("msg_1", {**USAGE, "iterations": [{"type": "message", **USAGE}, advice]}))
    tokenlog.record()
    assert rows("model, input, output") == [("claude-fable-5-2", 700, 80), ("claude-opus-5-5", 3, 50)]


def test_the_speed_is_kept_where_the_line_has_one(home):
    transcript(home, A, reply("msg_1", {**USAGE, "speed": "fast"}), reply("msg_2", {**USAGE, "speed": None}), reply("msg_3"))
    tokenlog.record()
    assert rows("speed, output") == [("", 50), ("", 50), ("fast", 50)]


def test_a_fuller_line_brings_its_speed_along_and_an_unknown_speed_is_left_out(home):
    transcript(home, A, reply("msg_1", {**USAGE, "output_tokens": 1}), reply("msg_2", {**USAGE, "speed": 2}))
    tokenlog.record()
    transcript(home, A, reply("msg_1", {**USAGE, "speed": "fast"}))
    tokenlog.record()
    assert rows("speed, output") == [("", 50), ("fast", 50)]


def test_cache_writes_without_a_full_split_count_as_five_minute_ones(home):
    transcript(home, A, reply("msg_1", {"cache_creation_input_tokens": 30}),
               reply("msg_2", {"cache_creation_input_tokens": 30, "cache_creation": {"ephemeral_1h_input_tokens": 20}}))
    tokenlog.record()
    assert rows("cache_5m, cache_1h") == [(10, 20), (30, 0)]


@pytest.mark.parametrize("line", [
    '{"usage"', '"usage"', "[]", '{"type": "assistant", "message": "usage", "usage": 1}',
    reply(None), reply("msg_2", None), reply("msg_2", []), reply("msg_2", {}), reply("msg_2", time=None), reply("msg_2", time="today"),
    reply("msg_2", model=None), reply("msg_2", cwd=["/src"]), reply("msg_2", cwd="/src/\ud800"),
    reply("msg_2", {"input_tokens": "3", "output_tokens": -1, "cache_read_input_tokens": 2 ** 80}),
    reply("msg_2", {**USAGE, "iterations": 5}),
    reply("msg_2", {"input_tokens": 0, "output_tokens": 0, "cache_creation": {"ephemeral_1h_input_tokens": 20}}, model="<synthetic>"),
    {**reply("msg_2"), "type": "user"},
])
def test_a_line_without_usage_or_in_another_form_is_skipped(home, line):
    transcript(home, A, line, reply("msg_1"))
    tokenlog.record()
    assert rows() == [(A, *SPENT)]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")
def test_a_transcript_that_cannot_be_read_waits_until_it_can(home):
    path = transcript(home, A, reply("msg_1"))
    transcript(home, B, reply("msg_2"))
    path.chmod(0)
    tokenlog.record()
    assert rows("session") == [(B,)]
    path.chmod(0o600)
    tokenlog.record()
    assert rows("session") == [(A,), (B,)]


def test_the_log_is_readable_only_by_you(home):
    transcript(home, A, reply("msg_1"))
    tokenlog.record()
    assert stat.S_IMODE(os.stat(tokenlog.DB).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(tokenlog.DB.parent).st_mode) == 0o700


def test_a_full_log_drops_its_oldest_replies(home, monkeypatch):
    days = [f"2026-12-{day:02}T10:00:00Z" for day in range(1, 21)]
    transcript(home, A, *(reply(f"msg_{day}", time=day, gitBranch=day) for day in days))
    tokenlog.record()
    assert len(rows()) == 20
    monkeypatch.setattr(tokenlog, "LIMIT", 1)
    transcript(home, B, reply("msg_new", time="2026-12-21T10:00:00Z"))
    tokenlog.record()
    kept = rows("time, session")
    assert len(kept) == 18 and kept[-1][1] == B and kept[0][0] == 1796378400
    db = sqlite3.connect(tokenlog.DB)
    assert db.execute("SELECT count(*) FROM origins").fetchone() == (18,)
    db.close()


@pytest.mark.parametrize("value", ["off", "0"])
def test_the_setting_turns_it_off(home, monkeypatch, value):
    monkeypatch.setenv("WALLE_TOKEN_LOG", value)
    transcript(home, A, reply("msg_1"))
    tokenlog.record()
    assert not tokenlog.DB.parent.exists()


def test_nothing_is_made_without_transcripts_or_without_sqlite(home, monkeypatch):
    tokenlog.record()
    assert not tokenlog.DB.parent.exists()
    transcript(home, A, reply("msg_1"))
    monkeypatch.setitem(sys.modules, "sqlite3", None)
    tokenlog.record()
    assert not tokenlog.DB.parent.exists()


def test_a_broken_log_says_why(home):
    transcript(home, A, reply("msg_1"))
    tokenlog.DB.parent.mkdir(parents=True)
    tokenlog.DB.write_text("not a database, but long enough to be read as one" * 20)
    with pytest.raises(WalleError, match="token log"):
        tokenlog.record()


def ended(path):
    return {"ref": f"claude:{path.stem}", "id": path.stem, "isCurrent": False, "isLive": False, "status": None,
            "paths": [str(path), str(path.with_suffix(""))]}


def test_what_a_session_spent_since_the_last_look_is_kept_when_it_goes_to_the_trash(home, monkeypatch):
    path = transcript(home, A, reply("msg_1"))
    tokenlog.record()
    transcript(home, A, reply("msg_1"), reply("msg_2"))
    transcript(home, A, reply("msg_3"), subagent="agent-1.jsonl")
    running = transcript(home, B, reply("msg_4"))

    def trash(argv, **kw):
        assert len(rows()) == 3
        return sessions.subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(sessions.subprocess, "run", trash)
    assert sessions.move_to_trash([ended(path), {**ended(running), "isLive": True}]) == (1, [])
    assert rows("session, subagent") == [(A, 0), (A, 0), (A, 1)]


def test_a_session_goes_to_the_trash_even_when_the_token_log_fails(home, monkeypatch):
    path = transcript(home, A, reply("msg_1"))
    tokenlog.DB.parent.parent.write_text("")
    monkeypatch.setattr(sessions.subprocess, "run", lambda argv, **kw: sessions.subprocess.CompletedProcess(argv, 0, "", ""))
    done, errors = sessions.move_to_trash([ended(path)])
    assert done == 1 and len(errors) == 1 and "token log" in errors[0]


def test_why_a_session_was_kept_comes_before_a_token_log_that_fails(home, monkeypatch):
    path = transcript(home, A, reply("msg_1"))
    (home / "state").write_text("")
    monkeypatch.setattr(sessions.subprocess, "run", lambda argv, **kw: sessions.subprocess.CompletedProcess(argv, 1, "", "no permission"))
    done, errors = sessions.move_to_trash([ended(path)])
    assert done == 0 and "no permission" in errors[0] and "token log" in errors[1]
