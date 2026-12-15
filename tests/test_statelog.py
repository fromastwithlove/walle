import json
import os
import stat
from pathlib import Path

import pytest

from walle import statelog
from walle.common import HOME

A, B = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"


def lines(path):
    return [json.loads(line) for line in path.read_text().splitlines()]


@pytest.mark.parametrize("xdg, home", [
    (None, HOME / ".local" / "state"), ("", HOME / ".local" / "state"), ("/tmp/xdg-state", Path("/tmp/xdg-state")),
    ("relative/state", HOME / ".local" / "state"),
])
def test_state_home_takes_an_absolute_xdg_state_home_else_the_one_in_home(monkeypatch, xdg, home):
    if xdg is None:
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_STATE_HOME", xdg)
    assert statelog.state_home() == home


def test_changes_gives_a_session_first_seen_no_from_state():
    rows, now = statelog.changes({}, {A: "working"})
    assert rows == [(A, None, "working")] and now == {A: "working"}


def test_changes_gives_one_row_per_change_and_none_while_the_state_stays():
    rows, now = statelog.changes({A: "working", B: "idle"}, {A: "permission", B: "idle"})
    assert rows == [(A, "working", "permission")] and now == {A: "permission", B: "idle"}


def test_changes_gives_a_session_that_stopped_running_no_to_state():
    rows, now = statelog.changes({A: "idle", B: "working"}, {B: "working"})
    assert rows == [(A, "idle", None)] and now == {B: "working"}


def test_changes_keeps_the_last_state_while_nothing_tells_and_waits_for_a_state_at_first_sight():
    rows, now = statelog.changes({A: "working"}, {A: None, B: None})
    assert rows == [] and now == {A: "working"}
    rows, now = statelog.changes(now, {A: "working", B: "idle"})
    assert rows == [(B, None, "idle")]


def test_write_appends_one_json_line_per_change_readable_only_by_you(tmp_path):
    path = tmp_path / "state" / "walle" / "states.jsonl"
    statelog.write([(A, None, "working")], {A: "/src/my-app"}, now=0, path=path)
    statelog.write([(A, "working", "idle"), (B, "asking", None)], {A: "/src/my-app"}, now=61, path=path)
    assert lines(path) == [
        {"time": "1970-01-01T00:00:00Z", "session": A, "cwd": "/src/my-app", "from": None, "to": "working"},
        {"time": "1970-01-01T00:01:01Z", "session": A, "cwd": "/src/my-app", "from": "working", "to": "idle"},
        {"time": "1970-01-01T00:01:01Z", "session": B, "cwd": None, "from": "asking", "to": None},
    ]
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(path.parent).st_mode) == 0o700


def test_write_moves_a_full_log_aside_replacing_the_older_one(monkeypatch, tmp_path):
    monkeypatch.setattr(statelog, "LIMIT", 200)
    path, old = tmp_path / "states.jsonl", tmp_path / "states.1.jsonl"
    old.write_text("oldest\n")
    for n in range(3):
        statelog.write([(A, None, "working")], {A: f"/src/app-{n}"}, now=0, path=path)
    assert [x["cwd"] for x in lines(old)] == ["/src/app-0", "/src/app-1"]
    assert [x["cwd"] for x in lines(path)] == ["/src/app-2"]


@pytest.mark.parametrize("value", ["off", "OFF", "0", "no", "false"])
def test_write_writes_nothing_when_the_setting_turns_the_log_off(monkeypatch, tmp_path, value):
    monkeypatch.setenv("WALLE_STATE_LOG", value)
    statelog.write([(A, None, "working")], {}, path=tmp_path / "states.jsonl")
    assert not (tmp_path / "states.jsonl").exists()


def test_write_never_raises_when_the_folder_cannot_be_made(tmp_path):
    (tmp_path / "file").write_text("")
    statelog.write([(A, None, "working")], {}, path=tmp_path / "file" / "states.jsonl")
