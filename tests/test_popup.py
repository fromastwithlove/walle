import curses
import threading
import time
from collections import defaultdict
from pathlib import Path

import pytest

from conftest import commit, git
from walle import issues, popup, worktrees
from walle.cells import width
from walle.popup import Form

ENTER, ESC, TAB, BACK_TAB, BACKSPACE = "\n", "\x1b", "\t", curses.KEY_BTAB, "\x7f"


class Screen:
    """What the form draws, as lines of text."""

    def __init__(self, height=16, width=74):
        self.size, self.cursor = (height, width), None
        self.erase()

    def getmaxyx(self):
        return self.size

    def erase(self):
        self.cells = [[" "] * self.size[1] for _ in range(self.size[0])]

    def addnstr(self, y, x, text, n, attr=0):
        for c in text[:n]:
            self.cells[y][x:x + width(c)] = [c] + [""] * (width(c) - 1)
            x += width(c)

    def move(self, y, x):
        if not (0 <= y < self.size[0] and 0 <= x < self.size[1]):
            raise curses.error("move")
        self.cursor = (y, x)

    def refresh(self):
        pass


@pytest.fixture(autouse=True)
def alone(monkeypatch):
    """No real cursor, issues cache or GitHub."""
    monkeypatch.setattr(curses, "curs_set", lambda n: None)
    monkeypatch.setattr(popup, "load_cache", lambda: {"sources": {}})
    monkeypatch.setattr(popup, "github_titled", lambda root, number: None)


def settle(form, until=lambda f: f.refs and f.fetch != "running" and not f.busy):
    end = time.time() + 10
    form.tick()
    while not until(form):
        assert time.time() < end, "the form is still waiting"
        time.sleep(0.005)
        form.tick()
    return form


def opened(repo, preset=None, **size):
    return settle(Form(Screen(**size), str(repo), defaultdict(int), framed=False, preset=preset))


def press(form, *keys):
    for key in keys:
        for ch in [key] if isinstance(key, int) else key:
            form.key(ch)
    return form


def lines(form):
    form.draw()
    return ["".join(row).rstrip() for row in form.scr.scr.cells]


def line(form, label):
    return next(x for x in lines(form) if x.lstrip("❯ ").startswith(label))


def made(form):
    """The result once the worktree is there."""
    settle(form)
    assert form.result, form.error or lines(form)
    return form.result


def branch(folder):
    return git(folder, "branch", "--show-current")


def cached(monkeypatch, repo, *found):
    sources = {f"github:{repo}": {"items": [
        {"key": f"GH-{n}", "number": n, "title": title, "url": f"https://github.com/me/app/issues/{n}", "labels": labels}
        for n, title, labels in found]}}
    monkeypatch.setattr(popup, "load_cache", lambda: {"sources": sources})


# ---------- fields ----------

def test_a_ticket_and_enter_use_the_defaults(repo):
    done = made(press(opened(repo), "abc-123", ENTER))
    assert done["cwd"] == str(repo / ".worktrees" / "ABC-123") and done["label"] == "ABC-123"
    assert branch(done["cwd"]) == "feature/ABC-123" and "ticket ABC-123" in done["prompt"]
    assert "New branch feature/ABC-123 from origin/main." in done["notes"]


def test_every_field_is_on_the_screen_from_the_start(repo):
    form = press(opened(repo), "ABC-1 login page")
    assert line(form, "Ticket or name").endswith("ABC-1-login-page")
    assert line(form, "Branch").endswith("feature/ABC-1-login-page")
    assert line(form, "Base").endswith("origin/main")
    assert line(form, "Folder").endswith(".worktrees/ABC-1")


def test_tab_goes_through_the_fields_and_back(repo):
    form = press(opened(repo), "ABC-1")
    seen = [form.at]
    for _ in range(4):
        seen.append(press(form, TAB).at)
    assert seen == ["name", "type", "branch", "base", "name"]
    assert press(form, BACK_TAB).at == "base"


def test_a_single_type_is_no_stop_of_its_own(repo):
    git(repo, "config", "walle.branchTypes", "feat")
    assert press(opened(repo), "ABC-1", TAB).at == "branch"


@pytest.mark.parametrize("tabs", range(4))
def test_enter_creates_from_every_field(repo, tabs):
    assert branch(made(press(opened(repo), "ABC-1", TAB * tabs, ENTER))["cwd"]) == "feature/ABC-1"


@pytest.mark.parametrize("tabs", range(4))
def test_esc_closes_from_every_field(repo, tabs):
    assert press(opened(repo), "ABC-1", TAB * tabs).key(ESC) == "quit"


def test_enter_without_a_name_says_what_to_type(repo):
    form = press(opened(repo), ENTER)
    assert "Type a ticket" in form.error and not form.busy


@pytest.mark.parametrize("height", [3, 4, 5, 8])
def test_a_small_window_still_draws(repo, height):
    form = press(opened(repo, height=height, width=20), "ABC-1 a long name for a small window")
    for _ in range(4):
        lines(press(form, TAB))


def test_a_short_window_shows_the_lists(repo):
    for name in ("feature/ABC-1-one", "feature/ABC-1-two"):
        git(repo, "branch", name)
    form = press(opened(repo, height=10), "ABC-1", ENTER)
    assert any("❯ feature/ABC-1-one" in x for x in lines(form))
    press(form, ESC, TAB, "b", TAB, TAB)
    assert form.at == "base" and any("❯ origin/main" in x for x in lines(form))


# ---------- type ----------

def test_the_types_show_on_the_prefix_and_the_arrows_change_it(repo):
    form = press(opened(repo), "ABC-1")
    assert not any("hotfix" in x for x in lines(form))
    press(form, TAB)
    assert any("❯ feature" in x and "hotfix" in x for x in lines(form))
    press(form, curses.KEY_RIGHT)
    assert line(form, "Branch").endswith("bugfix/ABC-1") and any("❯ bugfix" in x for x in lines(form))
    press(form, curses.KEY_LEFT, curses.KEY_LEFT)
    assert branch(made(press(form, ENTER))["cwd"]) == "release/ABC-1"


def test_a_letter_picks_its_type_and_again_the_next_one_with_it(repo):
    git(repo, "config", "walle.branchTypes", "feat fix chore")
    form = press(opened(repo), "ABC-1", TAB)
    assert [press(form, k).branch_name() for k in "cfff"] == ["chore/ABC-1", "feat/ABC-1", "fix/ABC-1", "feat/ABC-1"]
    assert form.at == "type"


def test_arrows_in_the_branch_move_the_cursor_not_the_type(repo):
    form = press(opened(repo), "ABC-1", TAB, TAB, "-ac", curses.KEY_LEFT, "b")
    assert form.branch_name() == "feature/ABC-1-abc"


def test_a_slash_in_the_branch_replaces_the_type_until_one_is_picked(repo):
    form = press(opened(repo), "ABC-1", TAB, TAB, curses.KEY_HOME, "spike/")
    assert form.branch_name() == "spike/ABC-1" and "feature" not in line(form, "Branch")
    assert press(form, BACK_TAB, "h").branch_name() == "hotfix/ABC-1"


def test_backspace_at_the_start_of_the_branch_removes_the_type(repo):
    form = press(opened(repo), "ABC-1", TAB, TAB, curses.KEY_HOME, BACKSPACE)
    assert branch(made(press(form, ENTER))["cwd"]) == "ABC-1"


# ---------- branch ----------

def test_the_branch_follows_the_name_until_it_is_edited(repo):
    form = press(opened(repo), "ABC-1", TAB, TAB, "-mine", BACK_TAB, BACK_TAB, " login")
    assert form.branch_name() == "feature/ABC-1-mine"
    press(form, TAB, TAB, "\x05", BACKSPACE * 20, TAB)
    assert form.branch_name() == "feature/ABC-1-login"


def test_an_emptied_branch_is_not_created(repo):
    form = settle(press(opened(repo), "ABC-1", TAB, TAB, BACKSPACE * 5, ENTER))
    assert "branch name" in form.error and not form.result


def test_a_branch_git_refuses_says_so(repo):
    git(repo, "config", "walle.branchTypes", "a..b")
    form = settle(press(opened(repo), "ABC-1", ENTER))
    assert "isn't a valid branch name" in form.error and not (repo / ".worktrees" / "ABC-1").exists()


def test_a_branch_that_exists_is_used_as_it_is_written(repo):
    git(repo, "branch", "Someone/ABC-1.Old")
    form = press(opened(repo), "ABC-1")
    assert line(form, "Branch").endswith("Someone/ABC-1.Old") and any("exists" in x for x in lines(form))
    assert branch(made(press(form, ENTER))["cwd"]) == "Someone/ABC-1.Old"


def test_a_branch_only_origin_has_is_tracked(repo):
    git(repo, "push", "-q", "origin", "main:feature/ABC-1-theirs")
    folder = made(press(opened(repo), "ABC-1", ENTER))["cwd"]
    assert git(folder, "rev-parse", "--abbrev-ref", "@{upstream}") == "origin/feature/ABC-1-theirs"


@pytest.mark.parametrize("key", [curses.KEY_DC, "!"])
def test_a_key_that_changes_nothing_leaves_a_branch_that_exists(repo, key):
    git(repo, "branch", "Someone/ABC-1.Old")
    form = press(opened(repo), "ABC-1", TAB, TAB, key)
    assert form.branch_name() == "Someone/ABC-1.Old" and form.entry()


@pytest.mark.parametrize("keys, name", [
    ([TAB, "b", BACK_TAB], "bugfix/ABC-2"),
    ([TAB, TAB, curses.KEY_HOME, BACKSPACE, BACK_TAB, BACK_TAB], "ABC-2"),
    ([ENTER, curses.KEY_DOWN, curses.KEY_DOWN, ENTER, BACK_TAB, BACK_TAB], "feature/ABC-2"),
])
def test_a_branch_not_typed_follows_a_changed_name(repo, keys, name):
    if ENTER in keys:
        git(repo, "branch", "feature/ABC-1-one")
        git(repo, "branch", "feature/ABC-1-two")
    form = press(opened(repo), "ABC-1", *keys)
    assert form.at == "name" and press(form, BACKSPACE, "2").branch_name() == name


def test_a_changed_name_uses_its_own_branch_again(repo):
    git(repo, "branch", "feature/ABC-1-old")
    git(repo, "branch", "feature/ABC-2-old")
    form = press(opened(repo), "ABC-1", TAB, "b", BACK_TAB, BACKSPACE, "2")
    assert form.branch_name() == "feature/ABC-2-old"


def test_a_type_picked_over_a_branch_that_exists_makes_a_new_one(repo):
    git(repo, "branch", "feature/ABC-1-old")
    assert press(opened(repo), "ABC-1", TAB, "b").branch_name() == "bugfix/ABC-1"


def test_a_typed_branch_checked_out_elsewhere_opens_there(repo):
    git(repo, "worktree", "add", "-q", "-b", "feature/other", str(repo.parent / "elsewhere"))
    done = made(press(opened(repo), "ABC-1", TAB, TAB, BACKSPACE * 5, "other", ENTER))
    assert done["cwd"] == str(repo.parent / "elsewhere") and done["prompt"] is None


def test_several_branches_are_picked_from_or_left_for_a_new_one(repo):
    git(repo, "branch", "feature/ABC-1-one")
    git(repo, "branch", "feature/ABC-1-two")
    form = press(opened(repo), "ABC-1", ENTER)
    assert form.picking and any("❯ feature/ABC-1-one" in x for x in lines(form))
    press(form, ESC)
    assert not form.picking and not form.result
    press(form, ENTER, curses.KEY_DOWN, curses.KEY_DOWN, ENTER)
    assert not form.picking and form.at == "branch" and form.branch_name() == "feature/ABC-1"
    assert branch(made(press(form, "-three", ENTER))["cwd"]) == "feature/ABC-1-three"


def test_a_picked_branch_is_checked_out(repo):
    git(repo, "branch", "feature/ABC-1-one")
    git(repo, "branch", "feature/ABC-1-two")
    done = made(press(opened(repo), "ABC-1", ENTER, curses.KEY_DOWN, ENTER))
    assert branch(done["cwd"]) == "feature/ABC-1-two"


def test_a_branch_checked_out_elsewhere_is_offered_beside_a_new_one(repo):
    git(repo, "worktree", "add", "-q", "-b", "feature/ABC-1-old", str(repo.parent / "elsewhere"))
    form = press(opened(repo), "ABC-1", ENTER)
    assert form.picking
    assert made(press(form, ENTER))["cwd"] == str(repo.parent / "elsewhere")


def test_a_folder_that_exists_opens_a_claude_there(repo):
    git(repo, "worktree", "add", "-q", "-b", "feature/ABC-1-fix-login", str(repo / ".worktrees" / "ABC-1"))
    form = press(opened(repo), "ABC-1")
    assert any("already exists" in x for x in lines(form)) and press(form, TAB).at == "name"
    done = made(press(form, ENTER))
    assert (done["cwd"], done["label"], done["prompt"]) == (str(repo / ".worktrees" / "ABC-1"), "ABC-1: Fix Login", None)


def test_a_folder_that_appears_while_the_form_is_open_does_not_break_tab(repo):
    form = press(opened(repo), "ABC-1", TAB, TAB)
    (repo / ".worktrees" / "ABC-1").mkdir(parents=True)
    assert press(form, TAB, TAB).at == "name"


# ---------- base ----------

def test_a_new_branch_starts_from_the_base_typed_without_tracking_it(repo):
    git(repo, "checkout", "-qb", "develop")
    commit(repo, "develop.txt")
    git(repo, "push", "-q", "origin", "develop")
    git(repo, "checkout", "-q", "main")
    form = press(opened(repo), "ABC-1", TAB * 3, "\x05", BACKSPACE * 20, "origin/develop", ENTER)
    folder = made(form)["cwd"]
    assert (Path(folder) / "develop.txt").exists()
    assert git(folder, "for-each-ref", "--format=%(upstream)", "refs/heads/feature/ABC-1") == ""


def test_an_unknown_base_says_so_and_creates_nothing(repo):
    form = settle(press(opened(repo), "ABC-1", TAB * 3, "x", ENTER))
    assert "origin/mainx" in form.error and not form.result
    assert git(repo, "branch", "--list", "feature/*") == "" and not (repo / ".worktrees" / "ABC-1").exists()


def test_up_and_down_go_through_the_branches_that_match_the_base(repo):
    for name in ("release/1", "release/2", "other"):
        git(repo, "branch", name)
    form = press(opened(repo), "ABC-1", TAB * 3, BACKSPACE * 20, "release")
    assert any("release/1" in x for x in lines(form)) and not any("other" in x for x in lines(form))
    assert [press(form, curses.KEY_DOWN).base.text for _ in range(3)] == ["release/1", "release/2", "release/2"]
    assert press(form, curses.KEY_UP).base.text == "release/1"


def test_news_keeps_the_branches_up_and_down_go_through(repo):
    for name in ("a", "b"):
        git(repo, "branch", name)
    form = press(opened(repo), "ABC-1", TAB * 3, curses.KEY_DOWN)
    form.learn(fetch=True)
    assert form.base.text == "a" and press(form, curses.KEY_DOWN).base.text == "b"


def test_the_cursor_follows_wide_characters_and_stays_in_a_full_field(repo):
    form = press(opened(repo), "ABC-1", TAB * 3, BACKSPACE * 20)
    lines(form)
    start = form.scr.scr.cursor[1]
    assert line(press(form, "機能/a"), "Base").endswith("機能/a")
    assert form.scr.scr.cursor[1] == start + 6
    press(form, curses.KEY_LEFT, curses.KEY_LEFT, curses.KEY_LEFT)
    lines(form)
    assert form.scr.scr.cursor[1] == start + 2
    assert line(press(form, curses.KEY_END, "能" * 40), "Base").endswith("能" * 20)
    press(form, *[curses.KEY_LEFT] * 5)
    lines(form)
    y, x = form.scr.scr.cursor
    assert form.scr.scr.cells[y][x] == "能"
    assert all(width("".join(row)) == form.scr.scr.size[1] for row in form.scr.scr.cells)
    assert form.scr.scr.cursor[1] < form.scr.scr.size[1]


def test_an_emptied_base_goes_back_to_the_default(repo):
    form = press(opened(repo), "ABC-1", TAB * 3, BACKSPACE * 20)
    assert press(form, TAB).base.text == "origin/main"


def test_the_base_is_no_stop_when_the_branch_exists(repo):
    git(repo, "branch", "feature/ABC-1-old")
    form = press(opened(repo), "ABC-1", TAB, TAB)
    assert form.at == "branch" and press(form, TAB).at == "name"


def test_without_origin_a_branch_starts_from_head(repo):
    git(repo, "remote", "remove", "origin")
    form = press(opened(repo), "ABC-1")
    assert line(form, "Base").endswith("HEAD")
    assert branch(made(press(form, ENTER))["cwd"]) == "feature/ABC-1"


# ---------- titles ----------

def test_a_cached_issue_names_the_branch_and_its_type_and_is_read_by_its_url(monkeypatch, repo):
    cached(monkeypatch, repo, (12, "Login crashes on the first try", ["bug"]))
    form = press(opened(repo), "gh-12")
    assert form.branch_name() == "bugfix/GH-12-login-crashes-on-the-first-try"
    done = made(press(form, ENTER))
    assert done["label"] == "GH-12: Login Crashes on the First Try"
    assert "https://github.com/me/app/issues/12" in done["prompt"]


def test_a_title_you_type_wins_over_the_issues(monkeypatch, repo):
    cached(monkeypatch, repo, (12, "Login crashes", []))
    assert press(opened(repo), "GH-12 mine").branch_name() == "feature/GH-12-mine"


def test_github_is_asked_once_for_an_issue_after_a_pause(monkeypatch, repo):
    asked = []
    issue = {"key": "GH-12", "number": 12, "title": "Login crashes", "url": "u", "labels": []}
    monkeypatch.setattr(popup, "github_titled", lambda root, number: asked.append(number) or issue)
    monkeypatch.setattr(popup, "PAUSE", 60)
    form = press(opened(repo), "GH-12")
    form.tick()
    assert asked == [] and form.branch_name() == "feature/GH-12"
    form.ask_at = 0
    settle(form, lambda f: f.branch_name() == "feature/GH-12-login-crashes")
    press(form, BACKSPACE, "2")
    assert form.ask_at is None and form.branch_name() == "feature/GH-12-login-crashes" and asked == [12]


def test_a_title_that_comes_late_leaves_an_edited_branch(monkeypatch, repo):
    go = threading.Event()
    issue = {"key": "GH-12", "number": 12, "title": "Login crashes", "url": "u", "labels": []}
    monkeypatch.setattr(popup, "github_titled", lambda root, number: go.wait(10) and issue)
    monkeypatch.setattr(popup, "PAUSE", 0)
    form = press(opened(repo), "GH-12")
    form.tick()
    press(form, TAB, TAB, "-mine")
    go.set()
    settle(form, lambda f: "GH-12" in f.issues)
    assert form.branch_name() == "feature/GH-12-mine"


def test_enter_does_not_wait_for_a_title(monkeypatch, repo):
    go = threading.Event()
    monkeypatch.setattr(popup, "github_titled", lambda root, number: go.wait(10) and None)
    monkeypatch.setattr(popup, "PAUSE", 0)
    form = press(opened(repo), "GH-12")
    form.tick()
    assert branch(made(press(form, ENTER))["cwd"]) == "feature/GH-12"
    go.set()


@pytest.mark.parametrize("name", ["APP-12", "GH-0", "try-parser", "GH-12 mine"])
def test_github_is_not_asked_about_other_names(monkeypatch, repo, name):
    monkeypatch.setattr(popup, "github_titled", lambda root, number: pytest.fail("asked"))
    monkeypatch.setattr(popup, "PAUSE", 0)
    form = press(opened(repo), name)
    form.tick()
    assert not form.asked


# ---------- from an issue ----------

PRESET = {"name": "APP-7 Fix login crash", "type": "bugfix", "prompt": "Read APP-7."}


def test_an_issue_takes_one_enter(repo):
    done = made(press(opened(repo, PRESET), ENTER))
    assert branch(done["cwd"]) == "bugfix/APP-7-fix-login-crash" and done["prompt"] == "Read APP-7."


def test_an_issues_prompt_is_not_used_for_another_ticket(repo):
    done = made(press(opened(repo, PRESET), "\x15", "APP-8", ENTER))
    assert "APP-8" in done["prompt"]


# ---------- waiting ----------

def held(monkeypatch, repo):
    """A form whose fetch waits for the event."""
    go, fetch = threading.Event(), worktrees.fetch_origin
    monkeypatch.setattr(popup, "fetch_origin", lambda root: go.wait(10) and fetch(root))
    return settle(Form(Screen(), str(repo), defaultdict(int), framed=False), lambda f: f.refs), go


def test_enter_waits_for_origin_and_uses_what_it_finds(monkeypatch, repo):
    form, go = held(monkeypatch, repo)
    git(repo, "push", "-q", "origin", "main:feature/ABC-1-theirs")
    git(repo, "update-ref", "-d", "refs/remotes/origin/feature/ABC-1-theirs")
    press(form, "ABC-1", ENTER)
    assert form.busy and any("Looking on origin" in x for x in lines(form))
    press(form, ESC)
    assert not form.busy
    press(form, ENTER)
    go.set()
    assert branch(made(form)["cwd"]) == "feature/ABC-1-theirs"


def test_a_type_picked_before_the_fetch_ends_still_makes_a_new_branch(monkeypatch, repo):
    form, go = held(monkeypatch, repo)
    git(repo, "push", "-q", "origin", "main:feature/ABC-1-theirs")
    git(repo, "update-ref", "-d", "refs/remotes/origin/feature/ABC-1-theirs")
    press(form, "ABC-1", TAB, "h", ENTER)
    go.set()
    assert branch(made(form)["cwd"]) == "hotfix/ABC-1"


def test_the_cursor_stays_when_the_fetch_ends(monkeypatch, repo):
    form, go = held(monkeypatch, repo)
    press(form, "ABC-1", TAB, TAB, curses.KEY_LEFT, curses.KEY_LEFT)
    go.set()
    assert settle(form).branch.pos == 3


def test_the_forms_fetch_keeps_your_own_branches_and_tags(repo):
    git(repo, "config", "--add", "remote.origin.fetch", "+refs/heads/*:refs/heads/mirror/*")
    git(repo, "config", "fetch.pruneTags", "true")
    git(repo, "branch", "mirror/mine")
    git(repo, "tag", "mine")
    before = git(repo, "for-each-ref")
    assert opened(repo).fetch is True and git(repo, "for-each-ref") == before


def test_the_form_says_nothing_when_no_setting_writes_origins_refs(repo):
    git(repo, "config", "remote.origin.fetch", "+refs/heads/*:refs/heads/mirror/*")
    git(repo, "branch", "mirror/mine")
    git(repo, "remote", "set-url", "origin", str(repo.parent / "unreachable.git"))
    before = git(repo, "for-each-ref")
    form = opened(repo)
    assert form.fetch is None and not any("fetch" in x for x in lines(form))
    assert git(repo, "for-each-ref") == before


def test_branches_that_cannot_be_read_are_said_and_do_not_hang_the_form(monkeypatch, repo):
    def broken(root):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(popup, "read_refs", broken)
    form = press(Form(Screen(), str(repo), defaultdict(int), framed=False), "ABC-1", ENTER)
    settle(form, lambda f: not f.busy)
    assert "Couldn't read the branches" in form.error and not form.result
    press(form, ENTER)
    settle(form, lambda f: not f.busy)
    assert branch(form.result["cwd"]) == "feature/ABC-1"


def test_no_key_waits_for_git(monkeypatch, repo):
    form = opened(repo)
    monkeypatch.setattr(worktrees.subprocess, "run", lambda *a, **k: pytest.fail(f"a key ran {a}"))
    press(form, "ABC-1 login", TAB, curses.KEY_RIGHT, "b", TAB, "-x", TAB, "y", curses.KEY_DOWN, BACK_TAB)
    lines(form)
