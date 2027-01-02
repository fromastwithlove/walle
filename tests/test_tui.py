import curses
import json
import re
import signal
import subprocess
import threading
import time
import types
from pathlib import Path

import pytest

from conftest import commit, git
from walle import tui, worktrees
from walle.cells import width
from walle.common import WalleError
from walle.tui import (
    HELP, HELP_COLUMN, LABEL, context_role, done_line, ends_role, flow, help_rows, status_look, worktree_badges
)
from walle.worktrees import cleanup_plan, do_cleanup, quiet_git


@pytest.mark.parametrize("status, stage, look", [
    ("Todo", "unstarted", ("○", "muted")), ("Refinement", "unstarted", ("○", "muted")), ("Backlog", "backlog", ("◌", "muted")),
    ("In Progress", "started", ("◐", "cost")), ("In Review", "started", ("◐", "success")),
    ("Ready for QA", "started", ("◐", "sync")), ("Testing", "started", ("◐", "sync")), ("Blocked", "started", ("◐", "error")),
    ("Done", "completed", ("◉", "done")), ("Canceled", "canceled", ("⊘", "muted")), ("open", "unstarted", ("○", "muted")),
])
def test_status_look_colours_a_status_by_the_words_in_its_name_else_its_stage(status, stage, look):
    assert status_look({"status": status, "stage": stage}) == look


@pytest.mark.parametrize("tokens, share, model, role", [
    (400_000, 0.49, "claude-opus-5-5", "muted"), (400_000, 0.5, "claude-opus-5-5", "cost"),
    (10_000, 0.75, "claude-opus-5-5", "costly"), (99_000, None, "claude-opus-5-5", "muted"),
    (100_000, None, "claude-opus-5-5", "cost"), (150_000, None, None, "costly"),
    (400_000, None, "claude-opus-5-5[1m]", "muted"), (500_000, None, "claude-opus-5-5[1m]", "cost"),
])
def test_context_role_colours_the_context_by_its_share_of_the_window_claude_compacts_at(tokens, share, model, role):
    assert context_role(tokens, share, model) == role


def texts(rows):
    return ["".join(text for text, _ in row) for row in rows]


@pytest.mark.parametrize("name, rows", [
    ("feature/APP-123-fix-login", ["⎇ feature/APP-123-fix-login", "↑2  +1"]),
    ("feature/APP-123-fix-the-login", ["⎇ feature/APP-123-fix-the-logi", "n  ↑2  +1"]),
    ("feature/APP-123-fix-the-login-crash-on-the-checkout-screen", ["⎇ feature/APP-123-fix-the-logi", "n-crash-on-the-checkout-screen"]),
])
def test_flow_keeps_a_label_beside_the_part_after_it_and_wraps_that_part_from_there(name, rows):
    parts = [("⎇ ", 1, LABEL), (name, 2, False), ("  ↑2", 3, False), ("  ", 0, True), ("+1", 4, False)]
    assert texts(flow(parts, 30, 2)) == rows


def test_flow_moves_a_part_that_does_not_fit_to_the_next_row_without_a_separator_at_either_end():
    parts = [("~/", 1, False), ("projects/", 1, False), ("  ", 0, True), ("my-app", 2, False)]
    assert texts(flow(parts, 12, 3)) == ["~/projects/", "my-app"]


@pytest.mark.parametrize("left, role", [(-60, "muted"), (3600, "error"), (2 * 86400, "note"), (5 * 86400, "success")])
def test_ends_role_turns_orange_from_3_days_and_red_on_the_last_day(monkeypatch, left, role):
    monkeypatch.setattr("walle.tui.time.time", lambda: 1_000_000)
    assert ends_role((1_000_000 + left) * 1000) == role


CLEAN = {"branch": "GH-5", "detached": False, "gone": False, "conflicts": 0, "staged": 0, "modified": 0, "deleted": 0, "untracked": 0}
DONE = {"word": "done", "at": (1_000_000 - 2 * 86400) * 1000}


@pytest.mark.parametrize("git, done, badges", [
    (None, None, []),
    (None, DONE, ["done"]),
    (CLEAN, DONE, ["done"]),
    ({**CLEAN, "modified": 1, "untracked": 2}, DONE, ["done", "✎3"]),
    ({**CLEAN, "gone": True, "merged": True}, None, ["merged"]),
    ({**CLEAN, "gone": True, "merged": True}, DONE, ["merged"]),
    ({**CLEAN, "gone": True, "merged": False}, DONE, ["done", "gone"]),
    ({**CLEAN, "branch": "feature/GH-5-login"}, DONE, ["done", "feature/GH-5-login"]),
])
def test_worktree_badges_say_done_unless_merged_says_more(git, done, badges):
    assert [text for text, _ in worktree_badges(git, "GH-5", done)] == badges


@pytest.mark.parametrize("done, git, live, line", [
    (DONE, CLEAN, False, "GH-5 done 2d ago  ⌫ removes the worktree"),
    ({**DONE, "word": "canceled"}, CLEAN, False, "GH-5 canceled 2d ago  ⌫ removes the worktree"),
    ({**DONE, "at": None}, CLEAN, False, "GH-5 done  ⌫ removes the worktree"),
    (DONE, {**CLEAN, "untracked": 1}, False, "GH-5 done 2d ago"),
    (DONE, CLEAN, True, "GH-5 done 2d ago"),
    (DONE, None, False, "GH-5 done 2d ago"),
    (DONE, {**CLEAN, "branch": "detached at 1a2b3c4", "detached": True}, False, "GH-5 done 2d ago"),
    (DONE, {**CLEAN, "branch": "detached-fix"}, False, "GH-5 done 2d ago  ⌫ removes the worktree"),
])
def test_done_line_offers_to_remove_the_worktree_only_when_clean_would(monkeypatch, done, git, live, line):
    monkeypatch.setattr("walle.common.time.time", lambda: 1_000_000)
    assert "".join(text for text, _, _ in done_line("GH-5", done, git, live)) == line


def pieces(rows, role):
    """The texts in a role, down the left column, then down the right one."""
    found = [(x >= HELP_COLUMN, y, text) for y, row in enumerate(rows) for x, text, r in row if r == role]
    return [text for _, _, text in sorted(found)]


def test_help_rows_put_the_sections_of_the_tab_you_are_on_first():
    assert pieces(help_rows("sessions", 60), "project") == [
        "Sessions", "Session marks", "Git and context", "Issues", "Issue marks", "tmux"]
    assert pieces(help_rows("issues", 60), "project") == [
        "Issues", "Issue marks", "Sessions", "Session marks", "Git and context", "tmux"]


@pytest.mark.parametrize("width", [30, 60, 2 * HELP_COLUMN - 1, 2 * HELP_COLUMN, 200])
def test_help_rows_show_every_entry_in_order_within_the_width(width):
    rows = help_rows("sessions", width, prefix="^B")
    assert pieces(rows, "key") == [key.replace("^A", "^B")[:9] for _, _, entries in HELP for key, _ in entries]
    assert all(x + len(text) <= width - 1 for row in rows for x, text, _ in row)
    assert rows[0] and rows[-1]


def test_help_rows_go_to_two_shorter_columns_of_whole_sections_when_two_fit():
    one, two = help_rows("issues", 2 * HELP_COLUMN - 1), help_rows("issues", 2 * HELP_COLUMN)
    assert all(x < HELP_COLUMN for row in one for x, _, _ in row)
    assert len(two) < len(one) * 3 / 4
    assert pieces(two, "project") == pieces(one, "project")


class Screen:
    """A terminal that presses keys as soon as the list asks for one, and keeps what was drawn before each, and the first frame."""

    def __init__(self, keys, width=160):
        self.keys, self.shots, self.rows, self.first, self.width = list(keys), [], {}, None, width

    def getmaxyx(self):
        return 40, self.width

    def erase(self):
        self.rows = {}

    def addnstr(self, y, x, text, n, *attr):
        """Like curses: n counts characters, a wide one takes two cells, and what doesn't fit goes on in the next row."""
        for c in text[:n]:
            if x + width(c) > self.width:
                y, x = y + 1, 0
            row = self.rows.setdefault(y, [" "] * self.width)
            if width(c):
                row[x:x + width(c)] = [c] + [""] * (width(c) - 1)
            else:
                row[x - 1] += c
            x += width(c)

    def text(self):
        return "\n".join("".join(row) for _, row in sorted(self.rows.items()))

    def refresh(self):
        self.first = self.first or self.text()

    def get_wch(self):
        self.shots.append(self.text())
        return self.keys.pop(0)

    def __getattr__(self, name):
        return lambda *args: None


@pytest.fixture
def press(monkeypatch, tmp_path):
    """Presses keys in the list outside tmux and returns, per !, the session it named and the row then selected. Issue
    #1 has the sessions Bug one and Bug two in its worktree, #2 has Cat; Ant and Dog have no issue. All need you."""
    def session(title, key=None):
        folder = tmp_path / ".worktrees" / key if key else tmp_path
        folder.mkdir(parents=True, exist_ok=True)
        return {"id": title, "ref": f"claude:{title}", "title": title, "firstPrompt": title, "cwd": str(folder), "branch": None,
                "project": "my-app", "folder": str(tmp_path), "worktree": key, "root": str(tmp_path), "worktreePath": str(folder) if key else None,
                "startedAt": 0, "lastActivity": 0, "sizeBytes": 0, "messageCount": 1, "costUSD": None, "isLive": True,
                "isCurrent": False, "status": "waiting", "waitingFor": "permission prompt", "turn": None, "paths": []}

    sessions = [session("Ant"), session("Bug one", "GH-1"), session("Bug two", "GH-1"), session("Cat", "GH-2"), session("Dog")]
    issues = [{"ref": f"github:me/my-app#{n}", "key": f"GH-{n}", "label": f"#{n}", "number": n, "title": title, "url": "",
               "status": "open", "stage": "unstarted", "labels": [], "group": "g", "heading": "my-app", "note": "GitHub",
               "root": str(tmp_path)} for n, title in ((1, "Fix login crash"), (2, "Dark mode"), (3, "Settings screen"))]
    cache = {"sources": {"github:my-app": {"items": issues, "at": 0, "error": None},
                         f"github:{tmp_path}": {"items": [], "at": 0, "error": None, "done": {"GH-2": DONE}}}}
    for name, value in {"in_tmux": lambda: False, "all_sessions": lambda: [*sessions], "agents_error": lambda: None,
                        "project_roots": lambda s: [str(tmp_path)], "listed_worktrees": lambda r: {},
                        "load_cache": lambda: cache, "refresh_issues": lambda r, c: cache, "known_repos": lambda s: [],
                        "team_roots": lambda r: {}, "git_state": lambda cwd: None, "prune_deleted": lambda root: False, "detect": lambda: "dark"}.items():
        monkeypatch.setattr(tui, name, value)
    monkeypatch.setattr(curses, "curs_set", lambda n: None)
    monkeypatch.setattr(curses, "has_colors", lambda: False)

    def run(keys, without=(), columns=160):
        for s in sessions:
            s["isLive"] = s["title"] not in without
        screen = Screen([*keys, "q"], columns)
        monkeypatch.setattr(curses, "wrapper", lambda f: f(screen))
        tui.tui()
        run.shots, run.first = screen.shots, screen.first
        out = []
        for key, shot in zip(keys, screen.shots[1:]):
            if key == "!":
                named = re.search("“(.*)” needs you", shot)
                row = next(line for line in shot.splitlines() if line.startswith(" ❯"))
                out.append((named and named.group(1), re.search(r"#\d|my-app|[A-Z]\w+( one| two)?", row).group()))
        return out
    run.sessions, run.issues = sessions, issues
    return run


def test_the_list_says_it_is_looking_for_sessions_until_they_are_in(press):
    press("")
    assert "Looking for sessions…" in press.first
    assert "No sessions." not in press.first and "Loading" not in press.first
    assert press.first.splitlines()[0].split() == ["Sessions", "Issues", "3"]
    assert "Looking for" not in press.shots[0] and "Bug one" in press.shots[0]
    assert press.shots[0].splitlines()[0].split() == ["Sessions", "5", "Issues", "3"]


def test_the_list_says_there_are_no_sessions_once_it_knows(press, monkeypatch):
    monkeypatch.setattr(tui, "all_sessions", lambda: [])
    monkeypatch.setattr(tui, "project_roots", lambda s: [])
    press("")
    assert "Looking for sessions…" in press.first and "No sessions." not in press.first
    assert "No sessions." in press.shots[0] and "Looking for" not in press.shots[0]
    assert press.shots[0].splitlines()[0].split() == ["Sessions", "0", "Issues", "3"]


def test_a_reload_keeps_the_sessions_and_their_number(press):
    press("r")
    assert "Bug one" in press.shots[1] and "Looking for" not in press.shots[1]
    assert press.shots[1].splitlines()[0].split() == ["Sessions", "5", "Issues", "3"]


def test_the_list_checks_each_repo_for_deleted_branches_without_waiting_for_it(press, monkeypatch, tmp_path):
    checked, go, done = [], threading.Event(), threading.Event()

    def check(root):
        go.wait(10)
        checked.append(root)
        if len(checked) == 2:
            done.set()
        raise OSError("one repo's trouble isn't the next one's")
    monkeypatch.setattr(tui, "project_roots", lambda s: [str(tmp_path), str(tmp_path / "other")])
    monkeypatch.setattr(tui, "prune_deleted", check)
    press("r")
    assert "Bug one" in press.shots[1] and not checked
    go.set()
    assert done.wait(10) and checked == [str(tmp_path), str(tmp_path / "other")]


def test_a_row_says_merged_as_soon_as_its_branch_was_found_deleted(press, monkeypatch, tmp_path):
    drawn, gone = threading.Event(), threading.Event()

    def check(root):
        drawn.wait(10)
        gone.set()
        return True

    def look(self):
        time.sleep(0.02)
        self.shots.append(self.text())
        if "GH-1  ✎1" in self.shots[-1]:
            drawn.set()
        return "q" if "GH-1  ✎1  merged" in self.shots[-1] or len(self.shots) > 200 else "j"
    monkeypatch.setattr(tui, "git_state", lambda cwd: {**CLEAN, "branch": "GH-1", "modified": 1, "upstream": True, "ahead": 0,
                                                       "behind": 0, "gone": gone.is_set()})
    monkeypatch.setattr(tui, "merged", lambda cwd, branch: True)
    monkeypatch.setattr(tui, "prune_deleted", check)
    monkeypatch.setattr(Screen, "get_wch", look)
    press("")
    assert "GH-1  ✎1  merged" in press.shots[-1]


def test_the_warning_that_claude_agents_failed_shows_after_the_first_load(press, monkeypatch):
    monkeypatch.setattr(tui, "agents_error", lambda: "unknown command 'agents'")
    press("")
    assert "claude agents failed: unknown command 'agents'" in press.shots[0]


def test_bang_on_the_issues_tab_goes_down_the_issues_and_then_to_the_sessions_without_one(press):
    assert press("\t!!!!!!") == [
        ("Bug one", "#1"), ("Bug two", "#1"), ("Cat", "#2"), ("Ant", "#2"), ("Dog", "#2"), ("Bug one", "#1")]


def test_bang_goes_on_from_a_session_without_an_issue_on_the_first_visit_to_the_issues_tab(press):
    assert press("\t!!!", without=("Bug one", "Bug two", "Cat")) == [("Ant", "my-app"), ("Dog", "my-app"), ("Ant", "my-app")]


def test_bang_goes_on_after_a_look_at_the_sessions_tab(press):
    assert press("\tj!!!!\tkk\t!") == [
        ("Cat", "#2"), ("Bug one", "#1"), ("Bug two", "#1"), ("Ant", "#1"), ("Dog", "#1")]


def test_bang_starts_from_the_selected_issue_once_the_selection_moved(press):
    assert press("\t!!!!k!") == [("Bug one", "#1"), ("Bug two", "#1"), ("Cat", "#2"), ("Ant", "#2"), ("Cat", "#2")]


def test_bang_leaves_a_search_on_the_issues_tab_and_opens_a_hidden_issues_session_as_one_without_an_issue(press):
    assert press("\t/login\n!!!!!") == [
        ("Bug one", "#1"), ("Bug two", "#1"), ("Ant", "#1"), ("Dog", "#1"), ("Cat", "#1")]


def test_bang_on_the_sessions_tab_goes_down_the_sessions(press):
    assert press("!!!") == [("Ant", "Ant"), ("Dog", "Dog"), ("Bug one", "Bug one")]


def test_bang_on_the_issues_tab_says_so_only_when_no_session_needs_you(press):
    assert press("\t!", without=("Ant", "Bug one", "Bug two", "Cat", "Dog")) == [(None, "my-app")]


def test_the_worktree_of_a_done_issue_says_so_on_its_row_and_below_the_list_once_selected(press):
    press("jjjjjj", without=("Ant", "Bug one", "Bug two", "Cat", "Dog"))
    rows = [line.split() for line in press.shots[-1].splitlines()]
    assert ["⑂", "GH-1"] in rows and ["❯", "⑂", "GH-2", "done"] in rows
    assert any(row[:2] == ["GH-2", "done"] for row in rows)
    assert not any(row[:2] == ["GH-2", "done"] for row in [line.split() for line in press.shots[0].splitlines()])


def plan(press, *milestones):
    """Puts the fixture's issues in these milestones, None for none."""
    for issue, title in zip(press.issues, milestones):
        if title:
            issue.update(milestone=title, due=None, plan={
                "url": f"https://github.com/me/my-app/milestone/{title}", "about": f"What {title} is for", "open": 2, "closed": 1})


def listed(shot):
    """The rows of the Issues tab on screen: a heading's name or an issue's number, ❯ before the selected one."""
    found = []
    for line in shot.splitlines()[1:]:
        if line.startswith("─"):
            break
        name = re.match(r" [❯ ].{1,9}?(#\d|my-app|[▾▸] (?:No milestone|\S+))", line)
        if name:
            found.append(("❯" if line.startswith(" ❯") else "") + name.group(1))
    return found


UNPLANNED = ("Ant", "Bug one", "Bug two", "Cat", "Dog")  # `without` all of them: no session needs you


def test_a_milestone_heading_shows_its_progress_and_below_the_list_what_it_is_for(press):
    plan(press, "1.2", "Later", None)
    press("\tj", without=UNPLANNED)
    shot = press.shots[-1]
    assert listed(shot) == ["my-app", "❯▾ 1.2", "#1", "▸ Later", "▾ No milestone", "#3"]
    assert "▾ 1.2  1 of 3 done" in shot and "Issues 3" in shot
    assert "What 1.2 is for" in shot and "https://github.com/me/my-app/milestone/1.2" in shot


def test_the_list_says_today_for_a_milestone_on_its_last_day(press):
    plan(press, "1.2", "Later", None)
    press.issues[0]["due"] = time.time() * 1000
    press("\tjj", without=UNPLANNED)
    shot = press.shots[-1]
    assert "▾ 1.2  today  1 of 3 done" in shot and "⚑ 1.2 due today" in shot


def test_a_repo_without_milestones_looks_as_before(press):
    press("\t", without=UNPLANNED)
    assert listed(press.shots[-1]) == ["❯my-app", "#1", "#2", "#3"]


@pytest.mark.parametrize("keys, rows", [
    ("j\n", ["my-app", "❯▸ 1.2", "▸ Later", "▾ No milestone", "#3"]),
    ("jo", ["my-app", "❯▸ 1.2", "▸ Later", "▾ No milestone", "#3"]),
    ("j\n\n", ["my-app", "❯▾ 1.2", "#1", "▸ Later", "▾ No milestone", "#3"]),
    (["j", "j", curses.KEY_LEFT], ["my-app", "❯▾ 1.2", "#1", "▸ Later", "▾ No milestone", "#3"]),
    (["j", "j", curses.KEY_LEFT, curses.KEY_LEFT], ["my-app", "❯▸ 1.2", "▸ Later", "▾ No milestone", "#3"]),
    (["j", *[curses.KEY_LEFT] * 3], ["❯my-app", "▸ 1.2", "▸ Later", "▾ No milestone", "#3"]),
    (["j", "j", "j", curses.KEY_RIGHT, curses.KEY_RIGHT], ["my-app", "▾ 1.2", "#1", "❯▾ Later", "#2", "▾ No milestone", "#3"]),
])
def test_enter_and_the_arrows_fold_a_milestone(press, keys, rows):
    plan(press, "1.2", "Later", None)
    press(["\t", *keys], without=UNPLANNED)
    assert listed(press.shots[-1]) == rows


def test_a_fold_stays_after_a_look_at_the_sessions_and_a_search_shows_every_match(press):
    plan(press, "1.2", "Later", None)
    press("\tj\n\t\t", without=UNPLANNED)
    assert listed(press.shots[-1]) == ["my-app", "❯▸ 1.2", "▸ Later", "▾ No milestone", "#3"]
    press("\t/dark\nj\n", without=UNPLANNED)
    assert listed(press.shots[-1]) == ["my-app", "❯▾ Later", "#2"]
    assert "esc clears it" in press.shots[-1]


def test_bang_unfolds_the_milestone_of_the_issue_it_selects(press):
    plan(press, "1.2", "Later", None)
    assert press("\t!!!!") == [("Bug one", "#1"), ("Bug two", "#1"), ("Cat", "#2"), ("Ant", "#2")]
    assert "▾ Later" in press.shots[-1]


def test_a_folded_milestone_shows_that_a_session_of_its_issues_needs_you(press):
    def later(shot):
        return next(line for line in shot.splitlines() if " Later" in line)

    plan(press, "1.2", "Later", None)
    press("\t")
    assert later(press.shots[-1]).startswith("   ! ▸ Later")
    press("\t", without=("Cat",))
    assert later(press.shots[-1]).startswith("     ▸ Later")
    press(["\t", "j", "j", "j", curses.KEY_RIGHT])
    assert later(press.shots[-1]).startswith(" ❯   ▾ Later")


def test_b_on_a_milestone_opens_it_and_on_another_heading_asks_for_an_issue(press, monkeypatch):
    opened, run = [], tui.subprocess.run
    monkeypatch.setattr(tui.subprocess, "run", lambda argv, **kw: opened.append(argv) if argv[0] == "open" else run(argv, **kw))
    plan(press, "1.2", "Later", None)
    press("\tbjbjjjb", without=UNPLANNED)
    assert opened == [["open", "https://github.com/me/my-app/milestone/1.2"]]
    assert "Pick an issue." in press.shots[-1]


def fetched_before(monkeypatch, key, change):
    """Calls change once, right before the list gets key: a fetch that ends after the list was last drawn."""
    read, left = Screen.get_wch, [change]

    def get_wch(screen):
        got = read(screen)
        if got == key and left:
            left.pop()()
        return got
    monkeypatch.setattr(Screen, "get_wch", get_wch)


def test_bang_selects_an_issue_fetched_since_the_list_was_drawn(press, monkeypatch):
    plan(press, "1.2", "Later", None)
    new = press.issues.pop(0)
    fetched_before(monkeypatch, "!", lambda: press.issues.insert(0, new))
    assert press("\t!!") == [("Bug one", "#1"), ("Bug two", "#1")]


def test_the_milestone_of_the_selected_issue_stays_unfolded_when_another_comes_first(press, monkeypatch):
    plan(press, "1.2", "Later", None)
    sooner = {**press.issues[0], "ref": "github:me/my-app#4", "key": "GH-4", "label": "#4", "milestone": "1.1",
              "plan": {**press.issues[0]["plan"], "url": "https://github.com/me/my-app/milestone/1.1"}}
    fetched_before(monkeypatch, "x", lambda: press.issues.insert(0, sooner))
    press("\tjjx", without=UNPLANNED)
    assert listed(press.shots[-1]) == ["my-app", "▾ 1.1", "#4", "▾ 1.2", "❯#1", "▸ Later", "▾ No milestone", "#3"]


def test_scrolling_up_to_an_issue_shows_its_milestone_and_repo_above_it(press, monkeypatch):
    plan(press, "1.2", "1.2", "1.2")
    press.issues += [{**press.issues[2], "ref": f"github:me/my-app#{n}", "key": f"GH-{n}", "label": f"#{n}"} for n in range(4, 10)]
    monkeypatch.setattr(Screen, "getmaxyx", lambda screen: (14, 160))
    press("\tG!")
    assert "my-app" not in listed(press.shots[-2]) and listed(press.shots[-2])[-1] == "❯#9"
    assert listed(press.shots[-1])[:3] == ["my-app", "▾ 1.2", "❯#1"]


def test_titles_stay_in_their_column_when_a_fold_hides_the_longest_number(press):
    plan(press, "1.2", "Later", None)
    press.issues[0]["label"] = "#100"
    press("\tj\n", without=UNPLANNED)
    before, after = (next(line for line in shot.splitlines() if "Settings screen" in line) for shot in press.shots[-2:])
    assert before.index("Settings") == after.index("Settings")


WIDE = ["ダークモード切り替えを追加する" * 8, "深色模式" * 30, "다크 모드 " * 30, "Fix 🚀 emoji 🎉 " * 15, "が\u3099" * 90, "👍\U0001f3fd❤\ufe0f" * 60]


@pytest.mark.parametrize("columns", [40, 41, 100])
@pytest.mark.parametrize("tab", ["", "\t"])
def test_wide_titles_stay_on_their_row_and_end_in_an_ellipsis(press, columns, tab):
    for session, title in zip(press.sessions, WIDE):
        session["title"] = title
    for issue, title in zip(press.issues, WIDE):
        issue["title"] = title
    press(tab, columns=columns)
    lines = press.shots[-1].splitlines()
    assert {width(line) for line in lines} == {columns}
    rows = [line for line in lines if "…" in line]
    assert len(rows) == (3 if tab else 5)
    assert all(width(line.rstrip()) in (columns - 1, columns - 2) for line in rows)
    assert all(re.match(r" [❯ ] *[!⑂○]", line) for line in rows)


def test_the_label_after_a_wide_title_starts_two_cells_after_it(press):
    for session in press.sessions[:2]:
        session.update(title="ダーク", worktreePath=None, worktree=None)
    press("")
    rows = [line for line in press.shots[-1].splitlines() if "ダーク" in line]
    assert len(rows) == 2 and all(re.search(r"ダーク  #\w{3}", line) for line in rows)


def test_a_wide_branch_name_shows_whole_after_its_worktree(press, monkeypatch):
    def look(self):
        time.sleep(0.02)
        self.shots.append(self.text())
        return "q" if "機能" in self.shots[-1] or len(self.shots) > 200 else "j"

    monkeypatch.setattr(tui, "git_state", lambda cwd: {**CLEAN, "branch": "機能/ログイン-修正", "upstream": True, "ahead": 0, "behind": 0})
    monkeypatch.setattr(Screen, "get_wch", look)
    press("")
    assert re.search(r"⑂ GH-\d  (done  )?機能/ログイン-修正 ", press.shots[-1])


def test_a_long_wide_name_scrolls_to_its_end_and_back(press, monkeypatch):
    now, get_wch = [1000.0], Screen.get_wch

    def later(screen):
        now[0] += 0.5
        return get_wch(screen)

    monkeypatch.setattr("walle.tui.time.time", lambda: now[0])
    monkeypatch.setattr(Screen, "get_wch", later)
    press.sessions[0]["title"] = title = "一二三四五六七八九十百千万億兆京"
    press("jj" + "z" * 30, columns=40)
    rows = [next(line for line in shot.splitlines() if line.startswith(" ❯")) for shot in press.shots[2:]]
    parts = [row[11:].rstrip() for row in rows]
    assert all(width(row) == 40 for row in rows)
    assert parts[0] == parts[-1] == "一二三四五六七八九十百千万…"
    assert "三四五六七八九十百千万億兆京" in parts


def test_the_search_cursor_follows_wide_characters(press, monkeypatch):
    at = []
    monkeypatch.setattr(Screen, "move", lambda self, y, x: at.append((y, x)), raising=False)
    press("/ダークa\n")
    assert at[-4:] == [(0, 5), (0, 7), (0, 9), (0, 10)]


def test_delete_keeps_a_session_that_may_still_run(press, monkeypatch):
    listed, trashed = tui.all_sessions, []
    monkeypatch.setattr(tui, "all_sessions", lambda: [{**s, "isLive": None if s["title"] == "Ant" else s["isLive"]} for s in listed()])
    monkeypatch.setattr(tui, "move_to_trash", lambda todo: (trashed.extend(s["title"] for s in todo) or len(todo), []))
    recorded = []
    monkeypatch.setattr(tui.tokenlog, "record", recorded.append)
    press.sessions[-1]["paths"] = ["/dog.jsonl", "/dog"]
    monkeypatch.setattr("walle.sessions._agents_error", "boom")
    monkeypatch.setattr(curses, "flushinp", lambda: None)
    press("j\x7fx")
    assert "Ant" in next(line for line in press.shots[1].splitlines() if line.startswith(" ❯"))
    assert "Kept: it may still run, as claude agents failed: boom." in press.shots[2]
    assert "Can't close it: it may still run" in press.shots[3]
    press("j  \x7fy", without=("Dog",))
    assert "Move “Dog” to the Trash (1 running or may run, skipped)? y/n" in press.shots[4]
    assert trashed == ["Dog"]
    assert ["/dog.jsonl"] in recorded


def order_of_flush_and_question(monkeypatch):
    """Fills with "flushed" and "shown" as the list drops keys and first shows a question."""
    order = []

    def refresh(self):
        if "y/n" in self.text() and order[-1:] != ["shown"]:
            order.append("shown")
    monkeypatch.setattr(Screen, "refresh", refresh)
    monkeypatch.setattr(curses, "flushinp", lambda: order.append("flushed"))
    return order


def test_a_key_pressed_as_soon_as_a_question_shows_answers_it(press, monkeypatch):
    monkeypatch.setattr(tui, "move_to_trash", lambda todo: (len(todo), []))
    order = order_of_flush_and_question(monkeypatch)
    press("j\x7fy", without=("Ant",))
    assert "Moved 1 session(s)" in press.shots[3]
    assert order == ["flushed", "shown"]


# ---------- two repos with one name ----------

@pytest.fixture
def apis(press, monkeypatch, tmp_path):
    """The list with the repos home/api and work/api, a session in each; returns their folders in that order."""
    roots, (ant, *_) = [str(tmp_path / side / "api") for side in ("home", "work")], tui.all_sessions()
    for root in roots:
        Path(root).mkdir(parents=True)
    found = [{**ant, "id": root, "ref": f"claude:{root}", "title": "Same title", "cwd": root, "folder": root, "root": None,
              "project": "/".join(root.split("/")[-2:])} for root in roots]
    for name, value in {"all_sessions": lambda: found, "project_roots": lambda s: roots, "known_repos": lambda s: roots}.items():
        monkeypatch.setattr(tui, name, value)
    return roots


@pytest.mark.parametrize("down, n", [("", 0), ("jj", 1)])
def test_t_and_n_on_a_heading_work_in_its_repo(apis, press, monkeypatch, down, n):
    forms = []
    monkeypatch.setattr("walle.popup.worktree_form", lambda stdscr, root, name, *a: forms.append((root, name)))
    press(down + "t")
    assert forms == [(apis[n], ("home/api", "work/api")[n])]
    monkeypatch.setattr(curses, "wrapper", lambda f: f(Screen(down + "n")))
    what, row = tui.tui()
    assert (what, row["cwd"]) == ("new", apis[n])


def test_a_search_keeps_the_headings_and_rows_of_two_repos_arent_twins(apis, press):
    press("/work/api\n")
    assert "home/api" in press.shots[0] and "work/api" in press.shots[0]
    assert "#" not in press.shots[0]
    assert " ❯ work/api" in press.shots[-1] and "home/api" not in press.shots[-1]


def test_the_repo_picker_tells_two_repos_with_one_name_apart(apis, press, monkeypatch):
    forms = []
    monkeypatch.setattr("walle.popup.worktree_form", lambda stdscr, root, name, *a: forms.append((root, name)))
    press("\tjpj\n")
    rows = press.shots[3].splitlines()
    at = next(i for i, row in enumerate(rows) if "in which repo?" in row)
    assert [row.strip(" ❯") for row in rows[at + 1:at + 3]] == ["home/api", "work/api"]
    assert forms == [(apis[1], "work/api")]
    assert "⑂ work/api" in press.shots[-1]


# ---------- a reload that fails ----------

@pytest.fixture
def workspace(press, monkeypatch):
    """The list in a made-up workspace, whose worker looks at the panes without a pause. Loads fail while failing is
    set; looks counts the looks, loads the loads, and panes is what a look finds."""
    class Workspace:
        failing, looks, loads, panes, prompts, columns = False, 0, 0, "%1", {}, 160

        def run(self, *steps):
            """Goes through steps, (wait, act): act runs once wait, a text on screen or a number of looks, is there, and
            may return a key to press. Returns the screen at the end."""
            self.steps, self.since = list(steps), self.looks
            with pytest.raises(SystemExit):
                press("", columns=self.columns)
            return self.screen

        def after_a_look(self, key):
            """key, pressed once the worker has handed over a look but the list hasn't drawn since."""
            seen = self.looks
            while self.looks < seen + 2 and time.time() < deadline:
                time.sleep(0.001)
            return key

    w, listed, deadline = Workspace(), tui.all_sessions, time.time() + 20

    def load():
        w.loads += 1
        if w.failing:
            raise PermissionError(13, "Permission denied")
        return listed()

    def look():
        w.looks += 1
        return w.panes, {}, {}, w.prompts, None, ""

    def get_wch(screen):
        if time.time() > deadline:
            pytest.fail(f"no {w.steps[0][0]!r} in time:\n{screen.text()}")  # the list survives an AssertionError
        w.screen = screen.text()
        if not w.steps:
            raise SystemExit
        wait, act = w.steps[0]
        if wait not in w.screen if isinstance(wait, str) else w.looks < w.since + wait:
            time.sleep(0.002)
            raise curses.error
        w.steps, w.since = w.steps[1:], w.looks
        return act() or curses.KEY_RESIZE

    class Eager(threading.Event):
        def wait(self, timeout=None):
            return super().wait(timeout and min(timeout, 0.005))

    threads = []

    def thread(**kw):
        threads.append(threading.Thread(**kw))
        return threads[-1]

    monkeypatch.setattr(tui, "threading", types.SimpleNamespace(Event=Eager, RLock=threading.RLock, Thread=thread))
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    monkeypatch.setattr(Screen, "get_wch", get_wch)
    for name, value in {"in_tmux": lambda: True, "tmux": lambda *a: subprocess.CompletedProcess(a, 0, "dark", ""),
                        "prefix_label": lambda: "^B", "chosen": lambda: "dark", "tmux_panes": lambda: [], "pane_scan": look,
                        "sync_window_names": lambda s: None, "all_sessions": load, "log_error": lambda: "errors.log"}.items():
        monkeypatch.setattr(tui, name, value)
    monkeypatch.setattr(tui.statelog, "write", lambda *a, **kw: None)
    yield w
    # A worker's last look would otherwise find the next test's panes.
    for t in threads:
        t.join(10)


def test_looks_that_find_nothing_new_draw_nothing(workspace, monkeypatch):
    draws = []
    monkeypatch.setattr(Screen, "refresh", lambda self: draws.append(workspace.looks))
    workspace.run(("Bug one", lambda: None), (5, draws.clear), (50, lambda: None))
    assert len(draws) < 10


FAILED = "Something went wrong; details in errors.log"


def test_a_reload_that_fails_waits_as_long_for_the_next_as_one_that_works(workspace):
    def reload():
        workspace.failing = True
        return "r"
    screen = workspace.run((3, reload), (FAILED, lambda: None), (20, lambda: None))
    assert workspace.loads == 2
    assert "Bug one" in screen and "Refreshed." not in screen


def test_a_pane_that_opens_while_reloads_fail_asks_for_one_reload(workspace):
    def open_pane():
        workspace.failing, workspace.panes = True, "%1 %2"
    workspace.run((3, open_pane), (FAILED, lambda: None), (20, lambda: None))
    assert workspace.loads == 2


def test_a_first_load_that_fails_waits_as_long_for_the_next(workspace):
    workspace.failing = True
    workspace.run((FAILED, lambda: None), (20, lambda: None))
    assert workspace.loads == 1


def test_the_list_opens_when_its_first_load_fails_and_fills_once_one_works(workspace, monkeypatch):
    monkeypatch.setattr(tui, "REFRESH", 0)
    workspace.failing = True
    opened = []

    def recover():
        opened.append(workspace.screen)
        workspace.failing = False
    workspace.run((FAILED, recover), ("Bug one", lambda: None))
    assert "Looking for sessions…" in opened[0] and "No sessions." not in opened[0]


def test_the_token_log_is_added_to_after_a_load_but_not_after_each(workspace, monkeypatch):
    recorded = []
    monkeypatch.setattr(tui.tokenlog, "record", lambda transcripts: recorded.append(workspace.loads))
    workspace.run(("Bug one", lambda: "r"), ("Refreshed.", lambda: None), (20, lambda: None))
    assert workspace.loads > 1 and len(recorded) == 1


def test_a_token_log_that_fails_leaves_the_list_alone(workspace, monkeypatch):
    def fail(transcripts):
        raise WalleError("Couldn't write the token log: disk full")
    logged = []
    monkeypatch.setattr(tui.tokenlog, "record", fail)
    monkeypatch.setattr(tui, "log_error", lambda: logged.append(1))
    screen = workspace.run(("Bug one", lambda: None), (20, lambda: None))
    assert logged == [1] and "went wrong" not in screen


# ---------- removing a worktree ----------

@pytest.fixture
def removal(workspace, press, monkeypatch, tmp_path):
    """The list in a made-up workspace with the worktree GH-3, no session in it. Its check ends once go is set, with the
    refusal when there's one, and its removal once gone is; removed and opened have what was."""
    class Removal:
        refusal, fetch, flushed = None, None, 0
        go, gone, removed, opened = threading.Event(), threading.Event(), [], []
        folder = tmp_path / ".worktrees" / "GH-3"

        def run(self, *steps):
            """Presses ⌫ on GH-3, then goes through steps, (text to wait for, a key or what to do)."""
            act = lambda do: do if callable(do) else lambda: do
            return workspace.run(*[(wait, act(do)) for wait, do in (("GH-3", "G"), ("❯   ⑂ GH-3", "\x7f"), *steps)])

        def check(self, folder, sessions, fetch):
            self.fetch = fetch
            assert self.go.wait(10)
            if self.refusal:
                raise WalleError(self.refusal)
            return {"name": "GH-3", "wt": folder, "root": str(tmp_path), "sessions": [], "summary": "Remove GH-3: folder?"}

        def remove(self, plan):
            assert self.gone.wait(10)
            self.removed.append(plan["name"])
            return "Removed GH-3."

        def flush(self):
            self.flushed += 1

    r = Removal()
    r.folder.mkdir(parents=True)
    for name, value in {"listed_worktrees": lambda roots: {str(tmp_path): [("GH-3", str(r.folder))]}, "cleanup_plan": r.check,
                        "do_cleanup": r.remove, "tmux_open": lambda s, **kw: r.opened.append(s["title"])}.items():
        monkeypatch.setattr(tui, name, value)
    monkeypatch.setattr(curses, "flushinp", r.flush)
    yield r
    r.go.set()
    r.gone.set()


def test_the_list_moves_searches_and_opens_sessions_during_a_check_and_a_removal(removal):
    def search_and_open(line):
        return ((line, "/"), (line, "A"), ("/ A", "n"), ("/ An", "\n"), (line, "g"), ("❯ my-app", "j"), ("❯ !", "\n"),
                (line, "/"), ("/ An", "\x15"), ("GH-2", "\n"))

    removal.run(*search_and_open("Checking GH-3…"), ("Checking GH-3…", removal.go.set), ("Remove GH-3: folder? y/n", "y"),
                *search_and_open("Removing GH-3…"), ("Removing GH-3…", removal.gone.set), ("Removed GH-3.", None))
    assert removal.opened == ["Ant", "Ant"]
    assert removal.removed == ["GH-3"]


def test_keys_pressed_before_the_question_do_not_answer_it(removal):
    screen = removal.run(("Checking GH-3…", "y"), ("Checking GH-3…", "\x7f"), ("One worktree at a time.", removal.go.set),
                         ("Remove GH-3: folder? y/n", None))
    assert "Remove GH-3: folder? y/n" in screen
    assert removal.flushed == 1 and removal.removed == []


def test_a_key_pressed_as_soon_as_a_removals_question_shows_answers_it(removal, monkeypatch):
    order = order_of_flush_and_question(monkeypatch)
    removal.go.set()
    removal.run(("Remove GH-3: folder? y/n", None))
    assert order == ["flushed", "shown"]


def test_the_question_waits_while_you_type_a_search_and_drops_the_keys_before_it_again(removal):
    removal.gone.set()
    screen = removal.run(("esc gives up", "/"), ("/ ", removal.go.set), ("/ ", "y"), ("/ y", "\x1b"),
                         ("Remove GH-3: folder? y/n", "/"), ("/ ", "y"), ("/ y", "\x1b"), ("Remove GH-3: folder? y/n", None))
    assert "Remove GH-3" in screen
    assert removal.flushed == 2 and removal.removed == []


def test_a_y_for_another_question_does_not_remove_the_worktree(removal, monkeypatch):
    monkeypatch.setattr(tui, "close_session", lambda s: f"Closed {s['title']}.")
    removal.go.set()
    screen = removal.run(("Remove GH-3: folder? y/n", "g"), ("❯ my-app", "j"), ("❯ !", "x"), ("Close “Ant”?", "y"),
                         ("Closed Ant.", None))
    assert "Remove GH-3: folder? y/n" in screen
    # Closing asks after a flush of its own; the removal's question then drops what was pressed before it came back.
    assert removal.flushed == 3 and removal.removed == []


@pytest.mark.parametrize("key", ["n", "N", "\x1b"])
def test_n_and_esc_keep_the_worktree(removal, workspace, key):
    removal.go.set()
    screen = removal.run(("Remove GH-3: folder? y/n", lambda: workspace.after_a_look(key)), ("Kept it.", None))
    assert "Remove GH-3" not in screen and removal.removed == [] and removal.opened == []


def test_n_opens_a_session_while_another_waits_for_your_ok(removal, workspace):
    workspace.prompts = {"%1": (1, "")}
    workspace.run(("GH-3", lambda: "G"), ("❯   ⑂ GH-3", lambda: workspace.after_a_look("n")), ("Started a new session", lambda: None))
    assert removal.opened == ["GH-3"]


@pytest.mark.parametrize("tmux", [True, False])
def test_esc_gives_up_on_the_check_and_its_answer_is_dropped(removal, workspace, monkeypatch, tmux):
    monkeypatch.setattr(tui, "in_tmux", lambda: tmux)
    screen = removal.run(("esc gives up", "\x1b"), ("Gave up on removing GH-3.", removal.go.set), ("GH-3", "g"),
                         ("❯ my-app", "j"), ("❯ !", None))
    assert "Remove GH-3" not in screen and "Checking" not in screen and removal.removed == []


def test_a_check_that_refuses_says_why(removal):
    removal.refusal = "GH-3 has uncommitted changes (1 modified); commit or stash them first."
    removal.go.set()
    screen = removal.run((removal.refusal, None))
    assert "Checking" not in screen and "y/n" not in screen


def test_opening_the_worktree_gives_up_on_its_check_but_waits_for_its_removal(removal):
    screen = removal.run(("Checking GH-3…", "\n"), ("Started a new session in GH-3", None))
    assert "Checking" not in screen and removal.opened == ["GH-3"]
    removal.go.set()
    removal.run(("Remove GH-3: folder? y/n", "y"), ("Removing GH-3…", "\n"), ("GH-3 is being removed.", None))
    assert removal.opened == ["GH-3"]


def test_an_issue_whose_worktree_is_being_removed_does_not_open_it(removal, monkeypatch):
    monkeypatch.setattr(tui, "worktree_of", lambda i, root: str(removal.folder) if i["key"] == "GH-3" else None)
    removal.go.set()
    removal.run(("Remove GH-3: folder? y/n", "y"), ("Removing GH-3…", "\t"), ("Settings screen", "G"), ("❯", "\n"),
                ("GH-3 is being removed.", None))
    assert removal.opened == []


@pytest.mark.parametrize("tmux", [True, False])
def test_a_session_started_since_the_check_keeps_the_worktree(removal, press, monkeypatch, tmux):
    def start():
        press.sessions.append({**press.sessions[0], "title": "Eel", "ref": "claude:Eel", "id": "Eel", "cwd": str(removal.folder),
                               "worktree": "GH-3", "worktreePath": str(removal.folder)})
    monkeypatch.setattr(tui, "in_tmux", lambda: tmux)
    removal.go.set()
    removal.gone.set()
    removal.run(("Remove GH-3: folder? y/n", start), ("Remove GH-3: folder? y/n", "y"), ("1 session(s) still run in GH-3; close them first (x).", None))
    assert removal.removed == []


def test_the_form_gives_up_on_the_check_of_the_worktree_it_opens_and_waits_for_a_removal(removal, monkeypatch):
    forms = []

    def form(stdscr, root, *args):
        forms.append(root)
        return {"cwd": str(removal.folder), "label": "GH-3", "prompt": None, "notes": []}
    monkeypatch.setattr("walle.popup.worktree_form", form)
    monkeypatch.setattr(tui, "popup_ok", lambda: False)
    monkeypatch.setattr(tui, "tmux_open", lambda s, **kw: None)
    removal.go.set()
    screen = removal.run(("Remove GH-3: folder? y/n", "t"), ("Started “GH-3”.", None))
    assert "Remove GH-3" not in screen and len(forms) == 1
    removal.run(("Remove GH-3: folder? y/n", "y"), ("Removing GH-3…", "t"), ("GH-3 is being removed.", None))
    assert len(forms) == 1


def test_the_popup_gives_up_on_the_check_of_the_worktree_it_opens(removal, monkeypatch):
    def popup(root, name, path, preset):
        Path(path).write_text(json.dumps({"msg": "Reusing .worktrees/GH-3.", "selref": f"worktree:{removal.folder}"}))
        return types.SimpleNamespace(poll=lambda: 0, returncode=0)
    monkeypatch.setattr(tui, "popup_ok", lambda: True)
    monkeypatch.setattr(tui, "open_popup", popup)
    removal.go.set()
    screen = removal.run(("Remove GH-3: folder? y/n", "t"), ("Reusing .worktrees/GH-3.", None))
    assert "Remove GH-3" not in screen


def test_ctrl_c_is_ignored_during_a_removal_and_works_again_after(removal, monkeypatch):
    now = [signal.default_int_handler]

    def handle(number, handler):
        old, now[0] = now[0], handler
        return old
    monkeypatch.setattr(tui, "in_tmux", lambda: False)
    monkeypatch.setattr(signal, "signal", handle)
    removal.go.set()
    during = []
    removal.run(("Remove GH-3: folder? y/n", "y"), ("Removing GH-3…", lambda: during.append(now[0]) or removal.gone.set()), ("Removed GH-3.", None))
    assert during == [signal.SIG_IGN] and now == [signal.default_int_handler]


def test_walle_waits_for_a_removal_before_it_ends(removal, workspace, press, monkeypatch, capsys):
    monkeypatch.setattr(tui, "in_tmux", lambda: False)
    removal.go.set()

    def leave():
        threading.Timer(0.2, removal.gone.set).start()
        return "q"
    workspace.steps = [(wait, lambda key=key: key) for wait, key in (("GH-3", "G"), ("❯   ⑂ GH-3", "\x7f"), ("y/n", "y"))]
    workspace.steps.append(("Removing GH-3…", leave))
    workspace.since = 0
    press("")
    assert removal.removed == ["GH-3"]
    assert capsys.readouterr().out.splitlines() == ["Removing GH-3…", "Removed GH-3."]


def test_a_slow_fetch_does_not_hold_up_the_list_and_cannot_ask_for_a_password(removal, repo, tmp_path, monkeypatch):
    wt, go = repo / ".worktrees" / "APP-1", tmp_path / "go"
    git(repo, "worktree", "add", "-q", "-b", "feature/APP-1", str(wt))
    git(wt, "push", "-q", "-u", "origin", "feature/APP-1")
    ssh = tmp_path / "ssh"
    ssh.write_text(f"#!/bin/sh\nuntil [ -e '{go}' ]; do sleep 0.05; done\nexit 255\n")
    ssh.chmod(0o755)
    git(repo, "config", "core.sshCommand", str(ssh))
    git(repo, "remote", "set-url", "origin", "ssh://host.invalid/app.git")
    fetched = []
    monkeypatch.setattr(tui, "cleanup_plan", lambda folder, sessions, fetch: fetched.append(fetch) or cleanup_plan(str(wt), [], fetch))
    try:
        removal.run(("Checking GH-3…", "g"), ("❯ my-app", "G"), ("❯   ⑂ GH-3", go.touch),
                    ("Remove APP-1: folder, branch deleted (merged into origin/main as of the last fetch; couldn't fetch origin)? y/n", None))
    finally:
        go.touch()
    assert fetched == [quiet_git]


@pytest.fixture
def real_removal(removal, repo, monkeypatch, tmp_path):
    """removal with the real check and removal, of repo's worktree GH-3, once add made it."""
    removal.folder = repo / ".worktrees" / "GH-3"
    removal.add = lambda *args: git(repo, "worktree", "add", "-q", *args[:-1], str(removal.folder), args[-1])
    for name, value in {"listed_worktrees": lambda roots: {str(tmp_path): [("GH-3", str(removal.folder))]},
                        "cleanup_plan": cleanup_plan, "do_cleanup": do_cleanup}.items():
        monkeypatch.setattr(tui, name, value)
    return removal


def test_the_list_keeps_an_unmerged_branch_a_tag_shares_its_name_with(real_removal, repo):
    real_removal.add("-b", "v1", "main")
    commit(real_removal.folder, "work.txt")
    git(repo, "tag", "v1", "main")
    real_removal.run(("Remove GH-3: folder, branch kept (not merged)? y/n", "y"), ("Removed GH-3, branch v1 kept.", None))
    assert git(repo, "for-each-ref", "refs/heads/v1") and not real_removal.folder.exists()


def test_the_list_says_in_full_on_a_narrow_screen_that_a_detached_worktrees_commit_is_nowhere_else(real_removal, workspace, repo):
    real_removal.add("--detach", "main")
    workspace.columns = 36
    refusal = "GH-3 has a commit that no branch has; make one there first: git branch NAME"
    said = lambda screen: refusal in " ".join(screen.split())
    # It's there in time: the message goes with the next key.
    real_removal.run(("Remove GH-3: folder? y/n", lambda: commit(real_removal.folder, "work.txt")), ("Remove GH-3: folder? y/n", "y"),
                     ("NAME", None))
    assert said(workspace.screen)
    real_removal.run(("NAME", None))
    assert said(workspace.screen)
    assert (real_removal.folder / "work.txt").exists()


def test_the_list_keeps_a_worktree_in_the_middle_of_a_rebase(real_removal, workspace, monkeypatch):
    real_removal.add("--detach", "main")
    workspace.columns = 36
    monkeypatch.setenv("GIT_SEQUENCE_EDITOR", "echo break >")

    def rebase():
        commit(real_removal.folder, "work.txt")
        git(real_removal.folder, "rebase", "-q", "-i", "HEAD~")
    for steps in ([("Remove GH-3: folder? y/n", rebase), ("Remove GH-3: folder? y/n", "y")], []):
        real_removal.run(*steps, ("abort it first.", None))
        assert "GH-3 is in the middle of a rebase; finish or abort it first." in " ".join(workspace.screen.split())
    assert real_removal.folder.exists()


@pytest.mark.parametrize("add, says", [(("-b", "detached-fix", "main"), True), (("--detach", "main"), False)])
def test_only_a_branch_shows_as_not_pushed_yet_also_one_called_detached_fix(real_removal, monkeypatch, add, says):
    real_removal.add(*add)
    monkeypatch.setattr(tui, "git_state", worktrees.git_state)
    screen = real_removal.run(("Remove GH-3", "n"), ("⎇ detached", None))
    assert ("not pushed yet" in screen) == says


@pytest.fixture
def errors(monkeypatch, tmp_path):
    monkeypatch.setattr(tui, "HOME", tmp_path)

    def log(text):
        try:
            raise ValueError(text)
        except ValueError:
            return tui.log_error()
    return log


def test_a_full_error_log_moves_aside_replacing_the_older_one(errors, monkeypatch):
    monkeypatch.setattr(tui, "ERRORS_LIMIT", 100)
    path = [errors(f"error {n}") for n in range(3)][-1]
    assert "ValueError: error 2" in path.read_text() and "error 1" not in path.read_text()
    old = path.with_name("errors.1.log").read_text()
    assert "ValueError: error 1" in old and "error 0" not in old
    assert len(list(path.parent.iterdir())) == 2


def test_an_error_that_cannot_be_logged_does_not_raise(errors, tmp_path):
    (tmp_path / ".cache").write_text("a file where the folder should be")
    errors("boom")
