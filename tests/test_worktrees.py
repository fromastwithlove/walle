import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler
from socketserver import TCPServer

import pytest

from conftest import commit, git
from walle import sessions, worktrees
from walle.common import WalleError, size
from walle.worktrees import (
    add_worktree, branch_types, clean_branch, clean_name, cleanup_plan, create_worktree, do_cleanup, lookup, parse_spec,
    prune_deleted, read_refs, session_label, ticket_prompt, title_case
)


def branch_of(wt):
    return git(wt, "branch", "--show-current")


def session(cwd, live=False):
    return {"cwd": str(cwd), "isLive": live, "isCurrent": False, "ref": "claude:1", "title": "t", "paths": []}


# ---------- create ----------

def test_new_ticket_gets_a_feature_branch_from_origin_head(repo):
    wt, label, notes = create_worktree(str(repo), "abc-123 Login page")
    assert wt == str(repo / ".worktrees" / "ABC-123")
    assert label == "ABC-123: Login Page"
    assert branch_of(wt) == "feature/ABC-123-login-page"
    assert notes == ["New branch feature/ABC-123-login-page from origin/main."]
    assert "/.worktrees/" in (repo / ".git" / "info" / "exclude").read_text().splitlines()
    assert git(repo, "status", "--porcelain") == ""


def test_first_branch_type_from_the_environment_is_the_default(repo, monkeypatch):
    monkeypatch.setenv("WALLE_BRANCH_TYPES", "me/ feature")
    wt, label, _ = create_worktree(str(repo), "try new parser")
    assert wt.endswith("/.worktrees/try-new-parser")
    assert branch_of(wt) == "me/try-new-parser"
    assert label == "Try New Parser"


def test_branch_types_from_git_config_win_over_the_environment(repo, monkeypatch):
    assert branch_types(str(repo)) == ["feature", "bugfix", "hotfix", "chore", "release"]
    monkeypatch.setenv("WALLE_BRANCH_TYPES", "feat,fix")
    assert branch_types(str(repo)) == ["feat", "fix"]
    git(repo, "config", "walle.branchTypes", "chore feature")
    assert branch_types(str(repo)) == ["chore", "feature"]


def test_type_and_branch_can_be_given(repo):
    wt, label, notes = create_worktree(str(repo), "ABC-11 crash", kind="bugfix")
    assert branch_of(wt) == "bugfix/ABC-11-crash"
    assert label == "ABC-11: Crash"
    wt, label, _ = create_worktree(str(repo), "ABC-12", branch="hotfix/ABC-12-fix-the-login-on-ios")
    assert branch_of(wt) == "hotfix/ABC-12-fix-the-login-on-ios"
    assert label == "ABC-12: Fix the Login on Ios"
    with pytest.raises(WalleError, match="valid branch"):
        create_worktree(str(repo), "ABC-13", branch="bad..name")


def test_ticket_reuses_a_local_branch_with_it_in_the_name(repo):
    git(repo, "branch", "bugfix/ABC-123-crash")
    git(repo, "branch", "feature/ABC-1234-other")
    wt, _, notes = create_worktree(str(repo), "ABC-123")
    assert branch_of(wt) == "bugfix/ABC-123-crash"
    assert notes == ["Branch bugfix/ABC-123-crash (it already existed)."]


def test_ticket_tracks_a_branch_only_origin_has(repo):
    git(repo, "checkout", "-qb", "someone/ABC-7-thing")
    commit(repo, "thing.txt")
    git(repo, "push", "-q", "origin", "someone/ABC-7-thing")
    git(repo, "checkout", "-q", "main")
    git(repo, "branch", "-qD", "someone/ABC-7-thing")
    wt, _, notes = create_worktree(str(repo), "ABC-7")
    assert branch_of(wt) == "someone/ABC-7-thing"
    assert git(wt, "rev-parse", "--abbrev-ref", "@{upstream}") == "origin/someone/ABC-7-thing"
    assert notes == ["Branch someone/ABC-7-thing, tracking origin/someone/ABC-7-thing."]


def test_running_it_again_reuses_the_worktree(repo):
    first, _, _ = create_worktree(str(repo), "ABC-1 one")
    again, label, notes = create_worktree(str(repo), "ABC-1 one")
    assert again == first
    assert label == "ABC-1: One"
    assert notes == ["Reusing .worktrees/ABC-1."]


def test_a_branch_checked_out_elsewhere_opens_that_folder(repo):
    elsewhere = repo.parent / "elsewhere"
    git(repo, "worktree", "add", "-q", "-b", "bugfix/ABC-9-crash", str(elsewhere))
    wt, label, notes = create_worktree(str(repo), "ABC-9")
    assert wt == str(elsewhere)
    assert label == "ABC-9: Crash"
    assert notes == ["It already had bugfix/ABC-9-crash checked out."]
    assert not (repo / ".worktrees" / "ABC-9").exists()
    wt, _, notes = create_worktree(str(repo), "ABC-10", branch="main")
    assert wt == str(repo)
    assert notes == ["It already had main checked out."]


def test_copies_local_settings_and_worktreeinclude_files(repo):
    commit(repo, ".gitignore", ".env\n.claude/settings.local.json\n")
    commit(repo, ".worktreeinclude", ".env\n")
    (repo / ".env").write_text("SECRET=1")
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.local.json").write_text("{}")
    wt, _, notes = create_worktree(str(repo), "ABC-2")
    assert (repo / ".worktrees" / "ABC-2" / ".env").read_text() == "SECRET=1"
    assert (repo / ".worktrees" / "ABC-2" / ".claude" / "settings.local.json").read_text() == "{}"
    assert "Copied the local settings." in notes


def test_xcode_folder_is_named_like_xcode_names_it():
    # Checked against the folders Xcode 27 made for a workspace and for a package.
    folder = worktrees.xcode_folder("/Users/me/Projects/app/App.xcworkspace")
    assert folder == worktrees.derived_data_root() / "App-hbtoulklunukdoabpfeenpswzjcu"


def test_xcode_worktree_gets_no_derived_data_settings(repo):
    commit(repo, "App.xcworkspace/contents.xcworkspacedata")
    git(repo, "push", "-q")
    wt, _, _ = create_worktree(str(repo), "ABC-3")
    assert not (repo / ".worktrees" / "ABC-3" / ".claude" / "settings.local.json").exists()
    assert git(wt, "status", "--porcelain") == ""


def test_links_ignored_gems_and_clean_leaves_them(repo):
    commit(repo, ".gitignore", "vendor/bundle/\n")
    git(repo, "push", "-q")
    gems = repo / "vendor" / "bundle"
    gems.mkdir(parents=True)
    (gems / "gem.rb").write_text("gem")
    wt, _, notes = create_worktree(str(repo), "ABC-4")
    link = repo / ".worktrees" / "ABC-4" / "vendor" / "bundle"
    assert link.is_symlink() and (link / "gem.rb").read_text() == "gem"
    assert "Linked the gems in vendor/bundle." in notes
    assert git(wt, "status", "--porcelain") == ""
    do_cleanup(cleanup_plan(wt, []))
    assert (gems / "gem.rb").read_text() == "gem"


def test_needs_a_ticket_or_name(repo):
    with pytest.raises(WalleError):
        create_worktree(str(repo), "  ")


# ---------- names ----------

def test_clean_name_keeps_letters_digits_dashes_and_underscores():
    assert clean_name("ABC-123 login  page") == "ABC-123-login-page"
    assert clean_name(" -fix/the: crash!-- now_ok") == "fixthe-crash-now_ok"


def test_clean_branch_allows_one_slash_between_parts_and_keeps_the_ticket_upper_case():
    assert clean_branch("Spike/abc-123 Try It", "ABC-123") == "spike/ABC-123-try-it"
    assert clean_branch("me//fix--it:now", None) == "me/fix-itnow"
    assert clean_branch("/ABC-9-x", "ABC-9") == "/ABC-9-x"
    assert clean_branch("feature/abc-1234-x", "ABC-123") == "feature/abc-1234-x"


def test_parse_spec_splits_the_ticket_from_its_title():
    assert parse_spec("abc-123 Login Page") == {"name": "ABC-123", "ticket": "ABC-123", "branch": "ABC-123-login-page"}
    assert parse_spec("ABC-123") == {"name": "ABC-123", "ticket": "ABC-123", "branch": "ABC-123"}
    assert parse_spec("Try new_parser") == {"name": "try-new_parser", "ticket": None, "branch": "try-new_parser"}
    assert parse_spec(" - ") is None


def test_title_case_follows_apple_title_style():
    assert title_case("fix crash on login".split()) == ["Fix", "Crash", "on", "Login"]
    assert title_case("on the way to".split()) == ["On", "the", "Way", "To"]
    assert title_case("update API for iOS 2024".split()) == ["Update", "API", "for", "iOS", "2024"]


def test_session_label_comes_from_the_branch():
    assert session_label("bugfix/ABC-123-fix-crash-on-login", "ABC-123") == "ABC-123: Fix Crash on Login"
    assert session_label("someone/abc-7-thing", "ABC-7") == "ABC-7: Thing"
    assert session_label("feature/ABC-8", "ABC-8") == "ABC-8"
    assert session_label("chore/try-new_parser") == "Try New Parser"


def test_ticket_prompt_can_be_changed_or_turned_off(monkeypatch):
    assert "ABC-1" in ticket_prompt("ABC-1")
    assert ticket_prompt(None) is None
    monkeypatch.setenv("WALLE_TICKET_PROMPT", "Look up {ticket} in Jira.")
    assert ticket_prompt("ABC-1") == "Look up ABC-1 in Jira."
    monkeypatch.setenv("WALLE_TICKET_PROMPT", "")
    assert ticket_prompt("ABC-1") is None


def test_ticket_prompt_from_git_config_wins_and_knows_the_number(repo, monkeypatch):
    monkeypatch.setenv("WALLE_TICKET_PROMPT", "Look up {ticket} in Jira.")
    git(repo, "config", "walle.ticketPrompt", "Read GitHub issue #{number} with gh issue view {number}.")
    assert ticket_prompt("GH-12", str(repo)) == "Read GitHub issue #12 with gh issue view 12."
    assert ticket_prompt("GH-12") == "Look up GH-12 in Jira."


# ---------- lookup ----------

def test_lookup_lists_local_branches_first_then_origin_and_where_they_are(repo):
    git(repo, "branch", "bugfix/ABC-5-one")
    git(repo, "branch", "feature/ABC-5-two")
    git(repo, "branch", "feature/ABC-55-other")
    git(repo, "push", "-q", "origin", "main:someone/ABC-5-three", "main:feature/ABC-5-two")
    git(repo, "fetch", "-q", "origin")
    git(repo, "worktree", "add", "-q", str(repo.parent / "elsewhere"), "feature/ABC-5-two")
    found = lookup(str(repo), parse_spec("ABC-5"))
    assert found == [
        {"name": "bugfix/ABC-5-one", "remote": None, "worktree": None},
        {"name": "feature/ABC-5-two", "remote": None, "worktree": str(repo.parent / "elsewhere")},
        {"name": "someone/ABC-5-three", "remote": "origin/someone/ABC-5-three", "worktree": None},
    ]


def test_lookup_finds_a_name_under_any_type(repo):
    git(repo, "branch", "chore/try-parser")
    git(repo, "branch", "try-parser-two")
    assert [b["name"] for b in lookup(str(repo), parse_spec("try parser"))] == ["chore/try-parser"]
    assert lookup(str(repo), parse_spec("nothing")) == []


def test_refs_are_read_with_the_base_and_where_they_are_in_two_processes(repo, monkeypatch):
    git(repo, "worktree", "add", "-q", "-b", "chore/x", str(repo.parent / "elsewhere"))
    ran, run = [], worktrees.subprocess.run
    monkeypatch.setattr(worktrees.subprocess, "run", lambda argv, **kw: ran.append(argv) or run(argv, **kw))
    refs = read_refs(str(repo))
    assert len(ran) == 2
    assert refs == {"local": ["chore/x", "main"], "remote": ["main"], "base": "origin/main",
                    "where": {"main": str(repo), "chore/x": str(repo.parent / "elsewhere")}}


def test_a_base_that_is_no_commit_is_refused_before_anything_is_made(repo):
    with pytest.raises(WalleError, match="nowhere"):
        add_worktree(str(repo), parse_spec("ABC-1"), "feature/ABC-1", [], "nowhere")
    assert git(repo, "branch", "--list", "feature/*") == ""


# ---------- clean ----------

def test_clean_refuses_the_main_checkout(repo):
    with pytest.raises(WalleError, match="main checkout"):
        cleanup_plan(str(repo), [])


def test_clean_refuses_uncommitted_changes(repo):
    wt, _, _ = create_worktree(str(repo), "ABC-4")
    (repo / ".worktrees" / "ABC-4" / "new.txt").write_text("x")
    with pytest.raises(WalleError, match="1 untracked"):
        cleanup_plan(wt, [])


def test_clean_refuses_while_a_session_runs_there(repo):
    wt, _, _ = create_worktree(str(repo), "ABC-5")
    with pytest.raises(WalleError, match="still run"):
        cleanup_plan(wt, [session(wt, live=True)])


def test_clean_refuses_while_a_session_may_run_there(repo, monkeypatch):
    monkeypatch.setattr("walle.sessions._agents_error", "no answer in 20 s")
    wt, _, _ = create_worktree(str(repo), "ABC-5")
    with pytest.raises(WalleError, match=r"1 session\(s\) in ABC-5 may still run, as claude agents failed: no answer in 20 s"):
        cleanup_plan(wt, [session(wt, live=None), session(repo)])


@pytest.fixture
def transcript(tmp_path, monkeypatch):
    """Makes the transcript of a session Claude started in a folder; mode is the file's."""
    monkeypatch.setattr(sessions, "CLAUDE", tmp_path / ".claude")

    def make(cwd, mode=0):
        path = tmp_path / ".claude" / "projects" / re.sub("[^A-Za-z0-9]", "-", os.path.realpath(cwd)) / "a.jsonl"
        path.parent.mkdir(parents=True)
        path.write_text("{}")
        path.chmod(mode)
        return path
    return make


as_root = pytest.mark.skipif(os.geteuid() == 0, reason="root reads everything")


@as_root
@pytest.mark.parametrize("folder", ["", "/ios"])
def test_clean_keeps_a_worktree_with_a_transcript_walle_cannot_read(repo, transcript, folder):
    wt, _, _ = create_worktree(str(repo), "ABC-7")
    transcript(wt + folder)
    with pytest.raises(WalleError, match="may still run in ABC-7.*a.jsonl"):
        cleanup_plan(wt, [])


@as_root
def test_clean_keeps_a_worktree_whose_transcripts_folder_walle_cannot_read(repo, transcript):
    wt, _, _ = create_worktree(str(repo), "ABC-7")
    folder = transcript(wt).parent
    folder.chmod(0)
    try:
        with pytest.raises(WalleError, match="may still run in ABC-7"):
            cleanup_plan(wt, [])
    finally:
        folder.chmod(0o700)


def test_clean_goes_by_the_session_of_a_transcript_walle_read_before_and_ignores_other_folders(repo, transcript):
    wt, _, _ = create_worktree(str(repo), "ABC-7")
    read_before = transcript(wt)
    transcript(wt + "1")
    transcript(wt + "/ios").unlink()
    (read_before.parent / "b.jsonl").symlink_to("gone")
    assert cleanup_plan(wt, [{**session(wt), "paths": [str(read_before)]}])["name"] == "ABC-7"


def test_clean_deletes_a_merged_branch_with_caches_and_sessions(repo, monkeypatch):
    commit(repo, "App.xcodeproj/project.pbxproj")
    git(repo, "push", "-q")
    wt, _, _ = create_worktree(str(repo), "ABC-6")
    cache = worktrees.xcode_folder(repo / ".worktrees" / "ABC-6" / "App.xcodeproj")
    cache.mkdir(parents=True)
    old = worktrees.walle_derived_data(str(repo), "ABC-6")
    old.mkdir(parents=True)
    trashed = []
    monkeypatch.setattr(worktrees, "move_to_trash", lambda todo: (trashed.extend(todo) or len(todo), []))
    other = session(repo)
    plan = cleanup_plan(wt, [session(wt), other])
    # du counts an empty folder as 0 on APFS but a block on Linux.
    caches = size(worktrees.du([cache, old]))
    assert plan["summary"] == f"Remove ABC-6: folder, DerivedData {caches} (2), 1 session(s) to the Trash, branch deleted (merged into origin/main)?"
    assert do_cleanup(plan) == "Removed ABC-6, its DerivedData, 1 session(s) to the Trash, branch feature/ABC-6 deleted."
    assert not os.path.exists(wt) and not cache.exists() and not old.exists()
    assert [s["cwd"] for s in trashed] == [wt]
    assert git(repo, "branch", "--list", "feature/ABC-6") == ""


def test_clean_keeps_an_unmerged_branch(repo):
    wt, _, _ = create_worktree(str(repo), "ABC-8")
    commit(repo / ".worktrees" / "ABC-8", "work.txt")
    plan = cleanup_plan(wt, [])
    assert plan["summary"].endswith("branch kept (not merged)?")
    assert do_cleanup(plan) == "Removed ABC-8, branch feature/ABC-8 kept."
    assert not os.path.exists(wt)
    assert git(repo, "branch", "--list", "feature/ABC-8") != ""


def pushed_worktree(repo, name):
    """A worktree with one commit, pushed to its own branch on origin."""
    wt, _, _ = create_worktree(str(repo), name)
    commit(repo / ".worktrees" / name, "work.txt")
    git(wt, "push", "-q", "-u", "origin", f"feature/{name}")
    return wt


def test_clean_keeps_a_branch_gone_upstream_without_its_commits_on_a_remote(repo):
    wt = pushed_worktree(repo, "ABC-9")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-9")
    plan = cleanup_plan(wt, [])
    assert not plan["delete_branch"]
    assert plan["summary"].endswith("branch kept (gone upstream, 1 commit(s) on no remote)?")
    assert do_cleanup(plan) == "Removed ABC-9, branch feature/ABC-9 kept."
    assert git(repo, "branch", "--list", "feature/ABC-9") != ""


def test_clean_keeps_a_branch_with_a_commit_made_since_the_question(repo):
    wt, _, _ = create_worktree(str(repo), "ABC-8")
    plan = cleanup_plan(wt, [])
    assert plan["delete_branch"]
    commit(repo / ".worktrees" / "ABC-8", "work.txt")
    assert do_cleanup(plan) == "Removed ABC-8, branch feature/ABC-8 kept (it changed since the check)."
    assert git(repo, "branch", "--list", "feature/ABC-8") != ""


@pytest.mark.parametrize("fetch", [worktrees.git, worktrees.quiet_git])
def test_clean_says_when_origin_could_not_be_fetched(repo, tmp_path, fetch):
    wt = pushed_worktree(repo, "ABC-9")
    git(repo, "config", "core.sshCommand", script(tmp_path / "ssh", "raise SystemExit(255)"))
    git(repo, "remote", "set-url", "origin", "ssh://host.invalid/app.git")
    assert cleanup_plan(wt, [], fetch)["summary"].endswith("branch kept (not merged as of the last fetch; couldn't fetch origin)?")


def test_clean_does_not_miss_an_origin_a_repo_does_not_have(repo):
    wt = pushed_worktree(repo, "ABC-9")
    git(repo, "remote", "rename", "origin", "github")
    assert cleanup_plan(wt, [])["summary"].endswith("branch kept (not merged)?")


def test_clean_deletes_a_branch_gone_upstream_with_its_commits_on_another_remote_branch(repo):
    wt = pushed_worktree(repo, "ABC-10")
    git(repo, "push", "-q", "origin", "feature/ABC-10:feature/stack")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-10")
    plan = cleanup_plan(wt, [])
    assert plan["delete_branch"]
    assert plan["summary"].endswith("branch deleted (gone upstream, its commits are on a remote branch)?")


def test_clean_deletes_a_branch_squashed_into_the_default_branch(repo):
    wt = pushed_worktree(repo, "ABC-11")
    commit(repo, "other.txt")
    git(repo, "merge", "-q", "--squash", "feature/ABC-11")
    git(repo, "commit", "-qm", "squash")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-11")
    plan = cleanup_plan(wt, [])
    assert plan["delete_branch"] and plan["summary"].endswith("branch deleted (squashed or rebased into origin/main)?")
    do_cleanup(plan)
    assert git(repo, "branch", "--list", "feature/ABC-11") == ""


def test_clean_keeps_a_squashed_branch_with_a_commit_made_after(repo):
    wt = pushed_worktree(repo, "ABC-12")
    git(repo, "merge", "-q", "--squash", "feature/ABC-12")
    git(repo, "commit", "-qm", "squash")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-12")
    commit(repo / ".worktrees" / "ABC-12", "more.txt")
    plan = cleanup_plan(wt, [])
    assert not plan["delete_branch"]
    assert plan["summary"].endswith("branch kept (gone upstream, 2 commit(s) on no remote)?")


def own_work(repo, name):
    """A worktree with a branch whose one commit is nowhere else."""
    wt, _, _ = create_worktree(str(repo), name)
    commit(repo / ".worktrees" / name, f"{name}.txt")
    return wt


def exists(repo, ref):
    return git(repo, "for-each-ref", ref) != ""


def squashed_worktree(repo, name):
    """A worktree whose branch was squashed into origin's main and then deleted there."""
    wt = pushed_worktree(repo, name)
    commit(repo, "other.txt")
    git(repo, "merge", "-q", "--squash", f"refs/heads/feature/{name}")
    git(repo, "commit", "-qm", "squash")
    git(repo, "push", "-q", "origin", "refs/heads/main:refs/heads/main")
    git(repo, "push", "-q", "origin", "--delete", f"refs/heads/feature/{name}")
    return wt


def test_clean_keeps_an_unmerged_branch_whose_name_a_merged_tag_has(repo):
    wt = own_work(repo, "ABC-20")
    git(repo, "tag", "feature/ABC-20", "main")
    plan = cleanup_plan(wt, [])
    assert plan["summary"].endswith("branch kept (not merged)?")
    assert do_cleanup(plan) == "Removed ABC-20, branch feature/ABC-20 kept."
    assert exists(repo, "refs/heads/feature/ABC-20")


def test_clean_deletes_a_merged_branch_whose_name_an_unmerged_tag_has(repo):
    wt, _, _ = create_worktree(str(repo), "ABC-21")
    other = own_work(repo, "ABC-22")
    git(other, "tag", "feature/ABC-21")
    plan = cleanup_plan(wt, [])
    assert plan["summary"].endswith("branch deleted (merged into origin/main)?")
    assert do_cleanup(plan) == "Removed ABC-21, branch feature/ABC-21 deleted."
    assert not exists(repo, "refs/heads/feature/ABC-21") and exists(repo, "refs/tags/feature/ABC-21")


@pytest.mark.parametrize("kind", ["tag", "branch"])
def test_clean_goes_by_the_remotes_main_when_a_tag_or_branch_is_called_origin_main(repo, kind):
    mine, done = own_work(repo, "ABC-23"), pushed_worktree(repo, "ABC-24")
    git(repo, "merge", "-q", "feature/ABC-24")
    git(repo, "push", "-q", "origin", "main")
    git(mine, kind, "origin/main")
    assert cleanup_plan(mine, [])["summary"].endswith("branch kept (not merged)?")
    plan = cleanup_plan(done, [])
    assert plan["summary"].endswith("branch deleted (merged into origin/main)?")
    do_cleanup(plan)
    assert not exists(repo, "refs/heads/feature/ABC-24")


def test_cleaning_names_every_ref_in_full_as_a_short_name_can_be_a_tags(repo, monkeypatch):
    wt, real, asked = squashed_worktree(repo, "ABC-35"), worktrees.git, []
    monkeypatch.setattr(worktrees, "git", lambda cwd, *args, **kw: asked.extend(args) or real(cwd, *args, **kw))
    assert worktrees.merged(wt, "feature/ABC-35")
    assert do_cleanup(cleanup_plan(wt, [])).endswith("branch feature/ABC-35 deleted.")
    assert "refs/heads/feature/ABC-35" in asked
    assert not {"feature/ABC-35", "origin/main", "origin/main^{tree}"} & set(asked)


@pytest.mark.parametrize("moment", ["once the folder is gone", "right before the delete"])
def test_clean_keeps_a_branch_that_gets_a_commit_while_it_removes(repo, monkeypatch, moment):
    wt, _, _ = create_worktree(str(repo), "ABC-25")
    other = own_work(repo, "ABC-26")
    plan, real = cleanup_plan(wt, []), worktrees.git

    def moving(cwd, *args, **kw):
        removing, deleting = args[:2] == ("worktree", "remove"), "-D" in args or "-d" in args
        r = real(cwd, *args, **kw) if removing else None
        if removing if moment == "once the folder is gone" else deleting:
            git(repo, "update-ref", "refs/heads/feature/ABC-25", git(other, "rev-parse", "HEAD"))
        return r or real(cwd, *args, **kw)
    monkeypatch.setattr(worktrees, "git", moving)
    assert plan["delete_branch"]
    assert do_cleanup(plan) == "Removed ABC-25, branch feature/ABC-25 kept (it changed since the check)."
    assert git(repo, "rev-parse", "refs/heads/feature/ABC-25") == git(other, "rev-parse", "HEAD")


@pytest.mark.parametrize("status", [128, 124])
@pytest.mark.parametrize("command", ["symbolic-ref", "merge-base", "for-each-ref", "rev-list", "merge-tree", "rev-parse"])
def test_clean_keeps_a_branch_and_the_row_says_gone_when_git_cannot_tell(repo, monkeypatch, command, status):
    wt = squashed_worktree(repo, "ABC-27")
    git(repo, "fetch", "-q", "--prune", "origin")
    real = worktrees.git

    def failing(cwd, *args, **kw):
        # cleanup_plan asks rev-parse for the folders first.
        if args[0] == command and "--git-dir" not in args:
            return worktrees.subprocess.CompletedProcess(args, status, "", "fatal: made up")
        return real(cwd, *args, **kw)
    assert worktrees.merged(wt, "feature/ABC-27") and cleanup_plan(wt, [])["delete_branch"]
    monkeypatch.setattr(worktrees, "git", failing)
    plan = cleanup_plan(wt, [])
    assert plan["summary"].endswith("branch kept (couldn't tell whether it's merged)?")
    assert not plan["delete_branch"]
    if command not in ("for-each-ref", "rev-list"):  # the row doesn't ask these
        assert not worktrees.merged(wt, "feature/ABC-27")


def test_clean_keeps_a_branch_gone_upstream_when_origin_head_leads_nowhere(repo):
    wt = pushed_worktree(repo, "ABC-28")
    git(repo, "push", "-q", "origin", "feature/ABC-28:feature/stack")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-28")
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/nowhere")
    assert cleanup_plan(wt, [])["summary"].endswith("branch kept (couldn't tell whether it's merged)?")


@pytest.mark.parametrize("merged", [True, False])
def test_cleaning_deletes_the_branch_of_a_row_that_shows_merged(repo, merged):
    wt = (squashed_worktree if merged else pushed_worktree)(repo, "ABC-29")
    other = own_work(repo, "ABC-30")
    git(repo, "tag", "feature/ABC-29", git(other, "rev-parse", "HEAD") if merged else "main")
    if not merged:
        git(repo, "push", "-q", "origin", "--delete", "refs/heads/feature/ABC-29")
    git(repo, "fetch", "-q", "--prune", "origin")
    assert worktrees.git_state(wt)["gone"]
    assert worktrees.merged(wt, "feature/ABC-29") == merged
    plan = cleanup_plan(wt, [])
    do_cleanup(plan)
    assert plan["delete_branch"] == merged == (not exists(repo, "refs/heads/feature/ABC-29"))


def test_clean_deletes_a_branch_whose_commits_cancel_each_other_out(repo):
    wt = pushed_worktree(repo, "ABC-31")
    git(wt, "revert", "--no-edit", "HEAD")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-31")
    assert cleanup_plan(wt, [])["summary"].endswith("branch deleted (squashed or rebased into origin/main)?")


@pytest.mark.parametrize("elsewhere, fate", [(True, "deleted (gone upstream, its commits are on a remote branch)"),
                                             (False, "kept (gone upstream, 1 commit(s) on no remote)")])
def test_clean_decides_without_origin_head_by_the_remote_branches(repo, elsewhere, fate):
    wt = pushed_worktree(repo, "ABC-32")
    if elsewhere:
        git(repo, "push", "-q", "origin", "feature/ABC-32:feature/stack")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-32")
    git(repo, "fetch", "-q", "--prune", "origin")
    git(repo, "remote", "set-head", "origin", "--delete")
    # A fetch sets origin/HEAD again.
    git(repo, "config", "remote.origin.followRemoteHEAD", "never")
    assert cleanup_plan(wt, [])["summary"].endswith(f"branch {fate}?")


def test_clean_deletes_a_branchs_settings_with_it_and_no_others(repo):
    wt = pushed_worktree(repo, "ABC-33")
    git(repo, "merge", "-q", "feature/ABC-33")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "config", "branch.feature/ABC-33.description", "Fix login crash")
    git(repo, "config", "branch.feature/ABC-3.description", "Dark mode")
    do_cleanup(cleanup_plan(wt, []))
    assert git(repo, "config", "--get-regexp", "^branch.feature") == "branch.feature/ABC-3.description Dark mode"


@pytest.mark.parametrize("setting", ["protocol.file.allow never", "protocol.allow never", "fetch.writeCommitGraph true", "fetch.pruneTags true"])
def test_clean_deletes_only_the_merged_branch_whatever_the_settings(repo, setting):
    wt, _, _ = create_worktree(str(repo), "ABC-36")
    git(repo, "tag", "mine")
    git(repo, "branch", "other")
    git(repo, "config", *setting.split())
    refs = git(repo, "for-each-ref").splitlines()
    assert do_cleanup(cleanup_plan(wt, [])) == "Removed ABC-36, branch feature/ABC-36 deleted."
    assert git(repo, "for-each-ref").splitlines() == [r for r in refs if "feature/ABC-36" not in r]
    assert not (repo / ".git" / "objects" / "info" / "commit-graphs").exists()


@pytest.mark.parametrize("use", ["checkout", "rebase", "bisect"])
def test_clean_keeps_a_merged_branch_that_another_worktree_uses_too(repo, tmp_path, monkeypatch, use):
    commit(repo, "other.txt")
    git(repo, "push", "-q", "origin", "main")
    wt, twin = create_worktree(str(repo), "ABC-34")[0], tmp_path / "twin"
    git(repo, "worktree", "add", "-q", "--force", str(twin), "feature/ABC-34")
    if use == "rebase":
        monkeypatch.setenv("GIT_SEQUENCE_EDITOR", "echo break >")
        git(twin, "rebase", "-q", "-i", "HEAD~")
    elif use == "bisect":
        git(twin, "bisect", "start", "HEAD", "HEAD~")
        git(twin, "checkout", "-q", "--detach")
    assert do_cleanup(cleanup_plan(wt, [])).startswith("Removed ABC-34, branch feature/ABC-34 kept (")
    assert exists(repo, "refs/heads/feature/ABC-34")
    if use == "rebase":
        git(twin, "rebase", "--continue")
    assert branch_of(twin) == ("" if use == "bisect" else "feature/ABC-34")


def test_a_branch_merged_into_the_default_branch_counts_as_merged_once_gone(repo):
    wt = pushed_worktree(repo, "ABC-13")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "feature/ABC-13")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-13")
    git(repo, "fetch", "-q", "--prune", "origin")
    assert worktrees.git_state(wt)["gone"]
    assert worktrees.merged(wt, "feature/ABC-13")


def test_a_squashed_branch_counts_as_merged(repo):
    wt = pushed_worktree(repo, "ABC-14")
    commit(repo, "other.txt")
    git(repo, "merge", "-q", "--squash", "feature/ABC-14")
    git(repo, "commit", "-qm", "squash")
    git(repo, "push", "-q", "origin", "main")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-14")
    assert worktrees.merged(wt, "feature/ABC-14")


def test_a_branch_deleted_upstream_without_a_merge_is_not_merged(repo):
    wt = pushed_worktree(repo, "ABC-15")
    git(repo, "push", "-q", "origin", "--delete", "feature/ABC-15")
    git(repo, "fetch", "-q", "--prune", "origin")
    assert worktrees.git_state(wt)["gone"]
    assert not worktrees.merged(wt, "feature/ABC-15")


def test_nothing_counts_as_merged_without_origin_head(repo):
    wt = pushed_worktree(repo, "ABC-16")
    git(repo, "remote", "set-head", "origin", "--delete")
    assert not worktrees.merged(wt, "feature/ABC-16")


def test_the_checks_of_a_row_never_lock_the_index(repo):
    wt = pushed_worktree(repo, "ABC-17")
    git_dir = git(wt, "rev-parse", "--absolute-git-dir")
    # A new time on the same content is what git status saves in the index; a lock file there would change the folder's time.
    os.utime(os.path.join(wt, "work.txt"), (1, 1))
    os.utime(git_dir, (1, 1))
    assert worktrees.git_state(wt)["modified"] == 0
    worktrees.merged(wt, "feature/ABC-17")
    assert os.stat(git_dir).st_mtime == 1


# ---------- cleaning a worktree without a branch ----------

UNKEPT = "try has a commit that no branch has; make one there first: git branch NAME"


@pytest.fixture
def detached(repo):
    """The worktree try, detached at main's commit."""
    wt = repo / ".worktrees" / "try"
    git(repo, "worktree", "add", "-q", "--detach", str(wt), "main")
    return wt


def refused(ask, *args):
    with pytest.raises(WalleError) as e:
        ask(*args)
    return str(e.value)


def test_clean_keeps_a_detached_worktree_whose_last_commit_is_nowhere_else(detached):
    commit(detached, "work.txt")
    assert refused(cleanup_plan, str(detached), []) == UNKEPT
    assert (detached / "work.txt").exists()


def test_the_command_a_refusal_names_keeps_the_commit_also_where_git_lets_nobody_switch(repo, detached):
    commit(detached, "work.txt")
    commit(repo, "other.txt")
    git(detached, "cherry-pick", "main")
    with pytest.raises(subprocess.CalledProcessError):  # it has that already, so git stops to ask
        git(detached, "cherry-pick", "main")
    lone = git(detached, "rev-parse", "HEAD")
    command = refused(cleanup_plan, str(detached), []).rpartition("first: git ")[2]
    git(detached, *command.replace("NAME", "kept").split())
    assert do_cleanup(cleanup_plan(str(detached), [])) == "Removed try."
    assert git(repo, "rev-parse", "refs/heads/kept") == lone


REBASING = "try is in the middle of a rebase; finish or abort it first."


def stop_a_rebase(repo, wt, monkeypatch, how):
    """Two commits in wt, and a rebase of them onto a newer main that has stopped, with nothing uncommitted."""
    commit(wt, "one.txt")
    commit(wt, "two.txt")
    commit(repo, "one.txt" if how == "--apply" else "other.txt", "another one")
    if how == "--apply":
        with pytest.raises(subprocess.CalledProcessError):
            git(wt, "rebase", "--apply", "main")
        git(wt, "reset", "-q", "--hard")
    else:
        line = 1 if how == "before the first commit" else 2
        monkeypatch.setenv("GIT_SEQUENCE_EDITOR", f"{sys.executable} -c 'import sys; p = sys.argv[1]; "
                           f"t = open(p).readlines(); t.insert({line - 1}, \"break\\n\"); open(p, \"w\").writelines(t)'")
        git(wt, "rebase", "-q", "-i", "main")


@pytest.mark.parametrize("how", ["before the first commit", "after the first commit", "--apply"])
@pytest.mark.parametrize("when", ["before walle asks", "while it asks"])
def test_clean_keeps_a_detached_worktree_in_the_middle_of_a_rebase(repo, detached, monkeypatch, how, when):
    plan = when == "while it asks" and cleanup_plan(str(detached), [])
    stop_a_rebase(repo, detached, monkeypatch, how)
    assert refused(*((do_cleanup, plan) if plan else (cleanup_plan, str(detached), []))) == REBASING
    git(detached, "branch", "kept")
    assert refused(cleanup_plan, str(detached), []) == REBASING
    git(detached, "rebase", "--abort")
    assert (detached / "two.txt").exists()
    assert refused(cleanup_plan, str(detached), []) == UNKEPT
    git(detached, "branch", "whole")
    assert do_cleanup(cleanup_plan(str(detached), [])) == "Removed try."


@pytest.mark.parametrize("when", ["before walle asks", "while it asks"])
def test_clean_keeps_a_worktree_in_the_middle_of_a_rebase_on_a_branch_made_there(repo, detached, monkeypatch, when):
    stop_a_rebase(repo, detached, monkeypatch, "after the first commit")
    git(detached, "checkout", "-q", "-b", "kept")
    if when == "while it asks":
        todo = git(detached, "rev-parse", "--path-format=absolute", "--git-path", "rebase-merge")
        os.rename(todo, todo + ".away")
        plan = cleanup_plan(str(detached), [])
        os.rename(todo + ".away", todo)
        assert refused(do_cleanup, plan) == REBASING
    assert refused(cleanup_plan, str(detached), []) == REBASING
    assert detached.exists()


def test_clean_keeps_a_worktree_whose_branch_is_in_the_middle_of_a_rebase(repo, detached, monkeypatch):
    git(detached, "switch", "-q", "-c", "topic")
    plan = cleanup_plan(str(detached), [])
    stop_a_rebase(repo, detached, monkeypatch, "before the first commit")
    assert refused(cleanup_plan, str(detached), []) == REBASING
    assert refused(do_cleanup, plan) == "try changed since the check."


def test_a_reflog_a_stash_and_another_detached_worktree_do_not_keep_a_commit(repo, detached, tmp_path):
    commit(detached, "work.txt")
    work = git(detached, "rev-parse", "HEAD")
    git(repo, "worktree", "add", "-q", "--detach", str(tmp_path / "twin"), work)
    git(repo, "checkout", "-q", "--detach", work)
    (repo / "README.md").write_text("later")
    git(repo, "stash")
    git(repo, "checkout", "-q", "main")
    assert refused(cleanup_plan, str(detached), []) == UNKEPT


@pytest.mark.parametrize("keep", [("branch", "kept"), ("tag", "v1"), ("tag", "-a", "-m", "v1", "v1"),
                                  ("update-ref", "refs/remotes/github/kept", "HEAD"), ("branch", "kept", "HEAD~")])
def test_clean_removes_a_detached_worktree_whose_last_commit_a_branch_or_tag_has(detached, keep):
    commit(detached, "work.txt")
    git(detached, *keep)
    if "HEAD~" in keep:
        git(detached, "checkout", "-q", "HEAD~")
    plan = cleanup_plan(str(detached), [])
    assert plan["summary"] == "Remove try: folder?"
    assert do_cleanup(plan) == "Removed try."
    assert not detached.exists()


def test_nothing_is_fetched_for_a_detached_worktree(detached):
    assert cleanup_plan(str(detached), [], lambda *args, **kw: pytest.fail("it fetched"))["branch"] is None


def test_clean_looks_at_a_detached_worktrees_commit_again_before_it_goes(detached):
    plan = cleanup_plan(str(detached), [])
    commit(detached, "work.txt")
    assert refused(do_cleanup, plan) == UNKEPT
    assert (detached / "work.txt").exists()
    git(detached, "branch", "kept")
    assert do_cleanup(plan) == "Removed try."


@pytest.mark.parametrize("before, after", [
    (["--detach"], ["-c", "new"]), (["-c", "old"], ["--detach"]), (["-c", "old"], ["-c", "new"]),
])
@pytest.mark.parametrize("work", [True, False])
def test_clean_keeps_a_worktree_that_is_on_another_branch_than_when_it_asked(repo, detached, before, after, work):
    git(detached, "switch", "-q", *before)
    plan = cleanup_plan(str(detached), [])
    git(detached, "switch", "-q", *after)
    if work:
        commit(detached, "work.txt")
    assert refused(do_cleanup, plan) == "try changed since the check."
    assert detached.exists() and exists(repo, "refs/heads/old") == ("old" in before)


@pytest.mark.parametrize("when", ["before walle asks", "while it asks"])
def test_uncommitted_changes_are_refused_before_a_commit_no_branch_has(detached, when):
    plan = when == "while it asks" and cleanup_plan(str(detached), [])
    commit(detached, "work.txt")
    (detached / "more.txt").write_text("x")
    assert "has uncommitted changes (1 untracked)" in refused(*((do_cleanup, plan) if plan else (cleanup_plan, str(detached), [])))
    assert (detached / "more.txt").exists()


@pytest.mark.parametrize("when", ["before walle asks", "while it asks"])
def test_clean_keeps_a_detached_worktree_when_git_cannot_tell(detached, monkeypatch, when):
    plan, real = when == "while it asks" and cleanup_plan(str(detached), []), worktrees.git
    monkeypatch.setattr(worktrees, "git", lambda cwd, *args, **kw: worktrees.subprocess.CompletedProcess(args, 128, "", "fatal: made up")
                        if args[0] == "rev-list" else real(cwd, *args, **kw))
    assert "ouldn't tell whether a branch has the last commit of try" in refused(*((do_cleanup, plan) if plan else (cleanup_plan, str(detached), [])))
    assert detached.exists()


def test_clean_keeps_a_worktree_it_cannot_read_again(detached, monkeypatch):
    plan = cleanup_plan(str(detached), [])
    monkeypatch.setattr(worktrees, "git_state", lambda cwd, timeout=5: None)
    assert refused(do_cleanup, plan) == "Couldn't read git status in try."
    assert detached.exists()


def test_a_branch_whose_name_begins_with_detached_is_a_branch(repo):
    wt = repo / ".worktrees" / "try"
    git(repo, "worktree", "add", "-q", "-b", "detached-fix", str(wt))
    commit(wt, "work.txt")
    plan = cleanup_plan(str(wt), [])
    assert plan["summary"] == "Remove try: folder, branch kept (not merged)?"
    assert do_cleanup(plan) == "Removed try, branch detached-fix kept."


# ---------- branches deleted on origin ----------

def merge_on_the_host(repo, name, how):
    """Land feature/<name> on origin's main from another clone and delete it there, so this one hasn't heard of it."""
    host = repo.parent / "host"
    git(repo.parent, "clone", "-q", str(repo.parent / "origin.git"), str(host))
    commit(host, "other.txt")
    if how == "squash":
        git(host, "merge", "-q", "--squash", f"origin/feature/{name}")
        git(host, "commit", "-qm", "squash")
    elif how == "rebase":
        git(host, "cherry-pick", f"origin/feature/{name}")
    git(host, "push", "-q", "origin", "main")
    git(host, "push", "-q", "origin", "--delete", f"feature/{name}")


@pytest.fixture
def background(monkeypatch):
    """The git commands run through quiet_git, in order."""
    ran, run = [], worktrees.quiet_git

    def record(root, *args, **options):
        ran.append("ask" if "--dry-run" in args else args[0])
        return run(root, *args, **options)
    monkeypatch.setattr(worktrees, "quiet_git", record)
    return ran


@pytest.mark.parametrize("how, merged", [("squash", True), ("rebase", True), ("closed", False)])
def test_a_branch_deleted_on_the_host_is_noticed_without_a_fetch_of_your_own(repo, how, merged):
    wt = pushed_worktree(repo, "ABC-17")
    merge_on_the_host(repo, "ABC-17", how)
    assert not worktrees.git_state(wt)["gone"]
    assert prune_deleted(str(repo))
    assert worktrees.git_state(wt)["gone"]
    assert worktrees.merged(wt, "feature/ABC-17") == merged


def test_a_branch_already_known_to_be_gone_is_not_asked_about_again(repo, background):
    pushed_worktree(repo, "ABC-18")
    merge_on_the_host(repo, "ABC-18", "squash")
    assert prune_deleted(str(repo)) and not prune_deleted(str(repo))
    assert background == ["for-each-ref", "ask", "fetch", "for-each-ref"]


def test_origin_is_not_fetched_while_the_branches_are_still_there(repo, background):
    pushed_worktree(repo, "ABC-19")
    host = repo.parent / "host"
    git(repo.parent, "clone", "-q", "-b", "feature/ABC-19", str(repo.parent / "origin.git"), str(host))
    commit(host, "theirs.txt")
    git(host, "push", "-q")
    before = git(repo, "for-each-ref")
    assert not prune_deleted(str(repo))
    assert background == ["for-each-ref", "ask"]
    assert git(repo, "for-each-ref") == before


def test_only_the_deleted_branches_and_the_default_one_change_here(repo, background):
    for name in ("ABC-24", "ABC-25", "ABC-26"):
        pushed_worktree(repo, name)
    merge_on_the_host(repo, "ABC-24", "squash")
    host = repo.parent / "host"
    git(host, "push", "-q", "origin", "--delete", "feature/ABC-25")
    git(host, "checkout", "-q", "feature/ABC-26")
    commit(host, "theirs.txt")
    git(host, "push", "-q")
    theirs = git(repo, "rev-parse", "origin/feature/ABC-26")
    assert prune_deleted(str(repo))
    assert background == ["for-each-ref", "ask", "fetch", "ask", "ask"]
    assert git(repo, "for-each-ref", "--format=%(refname:lstrip=3)", "refs/remotes/origin").split() == ["HEAD", "feature/ABC-26", "main"]
    assert git(repo, "rev-parse", "origin/main") == git(host, "rev-parse", "main")
    assert git(repo, "rev-parse", "origin/feature/ABC-26") == theirs != git(host, "rev-parse", "HEAD")


def test_without_origin_head_nothing_can_show_as_merged_so_origin_is_not_asked(repo, background):
    pushed_worktree(repo, "ABC-27")
    git(repo, "remote", "set-head", "origin", "--delete")
    assert not prune_deleted(str(repo))
    assert background == ["for-each-ref"]


def test_a_deleted_branch_that_is_not_checked_out_does_not_cause_a_fetch(repo, background):
    pushed_worktree(repo, "ABC-20")
    git(repo, "push", "-q", "origin", "main:other")
    git(repo, "branch", "-q", "other", "origin/other")
    git(repo.parent / "origin.git", "branch", "-D", "other")
    assert not prune_deleted(str(repo))
    assert background == ["for-each-ref", "ask"]


def test_the_default_branch_and_branches_never_pushed_need_no_network(repo, background):
    create_worktree(str(repo), "ABC-21")
    assert not prune_deleted(str(repo))
    assert background == ["for-each-ref"]


def test_checking_origin_can_be_turned_off(repo, background):
    pushed_worktree(repo, "ABC-22")
    merge_on_the_host(repo, "ABC-22", "squash")
    git(repo, "config", "walle.checkOrigin", "false")
    assert not prune_deleted(str(repo))
    assert background == ["for-each-ref"]


def test_checking_origin_is_quiet_offline_without_origin_and_outside_git(repo, tmp_path, capfd):
    pushed_worktree(repo, "ABC-23")
    git(repo, "remote", "set-url", "origin", str(tmp_path / "unreachable.git"))
    assert not prune_deleted(str(repo))
    git(repo, "remote", "remove", "origin")
    assert not prune_deleted(str(repo))
    assert not prune_deleted(str(tmp_path)) and not prune_deleted(str(tmp_path / "missing"))
    assert capfd.readouterr() == ("", "")


# ---------- your own branches and tags ----------

CLEAN = {"walle clean": worktrees.git, "the list's backspace": worktrees.quiet_git}
FETCHES = {"walle new": lambda repo, wt: create_worktree(str(repo), "ABC-99")[2],
           **{way: lambda repo, wt, run=run: [cleanup_plan(wt, [], run)["summary"]] for way, run in CLEAN.items()}}
every_fetch = pytest.mark.parametrize("fetch", FETCHES.values(), ids=FETCHES)


def refs(repo, *where):
    """ref -> commit, without the branch that `walle new` makes."""
    rows = git(repo, "for-each-ref", "--format=%(refname) %(objectname)", *where).splitlines()
    return {ref: oid for ref, oid in map(str.split, rows) if not ref.endswith("/ABC-99")}


def own_commit(repo, text):
    """A commit that no branch, tag or remote has yet."""
    return git(repo, "commit-tree", "-p", "HEAD", "-m", text, "HEAD^{tree}")


def set_fetch(repo, *settings):
    git(repo, "config", "--unset-all", "remote.origin.fetch")
    for setting in settings:
        git(repo, "config", "--add", "remote.origin.fetch", setting)


ALL = "+refs/heads/*:refs/remotes/origin/*"


def test_the_check_keeps_a_local_branch_that_a_fetch_setting_writes_to(repo):
    pushed_worktree(repo, "ABC-30")
    merge_on_the_host(repo, "ABC-30", "squash")
    set_fetch(repo, "+refs/heads/feature/ABC-30:refs/heads/mirror/review", "+refs/heads/main:refs/heads/mirror/main")
    for name in ("review", "main"):
        git(repo, "branch", f"mirror/{name}", own_commit(repo, name))
    git(repo, "worktree", "add", "-q", str(repo / ".worktrees" / "review"), "mirror/review")
    before = refs(repo)
    prune_deleted(str(repo))
    assert refs(repo) == before


def test_the_check_fetches_the_default_branch_into_origins_own_ref_only(repo):
    wt = pushed_worktree(repo, "ABC-31")
    merge_on_the_host(repo, "ABC-31", "squash")
    set_fetch(repo, ALL, "+refs/heads/main:refs/heads/mirror/main")
    git(repo, "branch", "mirror/main", own_commit(repo, "mine"))
    before = refs(repo, "refs/heads")
    assert prune_deleted(str(repo))
    assert refs(repo, "refs/heads") == before
    assert worktrees.git_state(wt)["gone"] and worktrees.merged(wt, "feature/ABC-31")


def test_the_check_keeps_the_branch_an_origin_ref_points_to(repo):
    pushed_worktree(repo, "ABC-32")
    merge_on_the_host(repo, "ABC-32", "squash")
    git(repo, "branch", "mine", own_commit(repo, "mine"))
    git(repo, "symbolic-ref", "refs/remotes/origin/feature/ABC-32", "refs/heads/mine")
    before = refs(repo, "refs/heads")
    prune_deleted(str(repo))
    assert refs(repo, "refs/heads") == before


def test_the_check_keeps_an_origin_ref_that_moved_meanwhile(repo, monkeypatch):
    wt = pushed_worktree(repo, "ABC-33")
    merge_on_the_host(repo, "ABC-33", "squash")
    run, theirs = worktrees.quiet_git, own_commit(repo, "theirs")

    def fetched_meanwhile(root, *args, **options):
        r = run(root, *args, **options)
        if "--dry-run" in args:
            git(repo, "update-ref", "refs/remotes/origin/feature/ABC-33", theirs)
        return r
    monkeypatch.setattr(worktrees, "quiet_git", fetched_meanwhile)
    assert not prune_deleted(str(repo))
    assert git(repo, "rev-parse", "origin/feature/ABC-33") == theirs and not worktrees.git_state(wt)["gone"]


def test_the_check_leaves_a_default_branch_alone_that_the_setting_leaves_out(repo):
    wt = pushed_worktree(repo, "ABC-34")
    merge_on_the_host(repo, "ABC-34", "squash")
    set_fetch(repo, "+refs/heads/feature/*:refs/remotes/origin/feature/*")
    before = git(repo, "rev-parse", "origin/main")
    assert prune_deleted(str(repo))
    assert worktrees.git_state(wt)["gone"] and git(repo, "rev-parse", "origin/main") == before


@pytest.mark.parametrize("name, value", [
    ("remote.origin.fetch", "+refs/heads/*:refs/heads/mirror/*"), ("remote.origin.fetch", "+refs/tags/*:refs/tags/*"),
    ("fetch.pruneTags", "true"), ("remote.origin.pruneTags", "true"),
])
@every_fetch
def test_a_fetch_keeps_your_own_branches_and_tags(repo, fetch, name, value):
    wt = pushed_worktree(repo, "ABC-35")
    merge_on_the_host(repo, "ABC-35", "squash")
    git(repo, "push", "-q", "origin", "main:refs/tags/v1")
    for ref in ("heads/mirror/mine", "heads/mirror/main", "tags/mine", "tags/v1"):
        git(repo, "update-ref", f"refs/{ref}", own_commit(repo, ref))
    git(repo, "config", "--add", name, value)
    before = refs(repo, "refs/heads", "refs/tags")
    fetch(repo, wt)
    assert refs(repo, "refs/heads", "refs/tags") == before
    assert set(refs(repo, "refs/remotes/origin")) == {"refs/remotes/origin/HEAD", "refs/remotes/origin/main"}
    assert git(repo, "rev-parse", "origin/main") == git(repo.parent / "host", "rev-parse", "main")


@every_fetch
def test_without_a_setting_for_origins_refs_nothing_is_fetched_or_said(repo, tmp_path, fetch):
    wt = pushed_worktree(repo, "ABC-36")
    set_fetch(repo, "+refs/heads/*:refs/heads/mirror/*", "^refs/heads/tmp/*")
    git(repo, "branch", "mirror/mine", own_commit(repo, "mine"))
    git(repo, "remote", "set-url", "origin", str(tmp_path / "unreachable.git"))
    before = refs(repo)
    assert "fetch" not in " ".join(fetch(repo, wt))
    assert refs(repo) == before


@every_fetch
def test_a_fetch_brings_only_the_branches_the_setting_names_and_their_new_tags(repo, fetch):
    wt = pushed_worktree(repo, "ABC-37")
    merge_on_the_host(repo, "ABC-37", "squash")
    host = repo.parent / "host"
    git(host, "tag", "v2")
    git(host, "push", "-q", "origin", "main:tmp/a", "main:other", "v2")
    set_fetch(repo, ALL, "^refs/heads/tmp/*")
    fetch(repo, wt)
    assert set(refs(repo, "refs/remotes/origin", "refs/tags")) == {
        "refs/remotes/origin/HEAD", "refs/remotes/origin/main", "refs/remotes/origin/other", "refs/tags/v2"}


@every_fetch
def test_a_fetch_leaves_out_what_a_narrow_setting_does_not_name(repo, fetch):
    wt = pushed_worktree(repo, "ABC-38")
    merge_on_the_host(repo, "ABC-38", "squash")
    set_fetch(repo, "+refs/heads/feature/*:refs/remotes/origin/feature/*")
    before = git(repo, "rev-parse", "origin/main")
    fetch(repo, wt)
    assert set(refs(repo, "refs/remotes/origin")) == {"refs/remotes/origin/HEAD", "refs/remotes/origin/main"}
    assert git(repo, "rev-parse", "origin/main") == before


@every_fetch
def test_a_fetch_sets_a_missing_origin_head(repo, fetch):
    wt = pushed_worktree(repo, "ABC-39")
    git(repo, "remote", "set-head", "origin", "--delete")
    git(repo, "commit", "-q", "--allow-empty", "-m", "not pushed")
    said = " ".join(fetch(repo, wt))
    assert git(repo, "symbolic-ref", "refs/remotes/origin/HEAD") == "refs/remotes/origin/main"
    assert "from HEAD" not in said


@every_fetch
def test_a_fetch_leaves_origin_head_out_when_git_is_told_to(repo, fetch):
    wt = pushed_worktree(repo, "ABC-40")
    git(repo, "remote", "set-head", "origin", "--delete")
    git(repo, "config", "remote.origin.followRemoteHEAD", "never")
    fetch(repo, wt)
    assert worktrees.default_branch(repo) == ""


@every_fetch
def test_a_fetch_keeps_your_own_tags_and_branches_in_a_submodule(repo, tmp_path, monkeypatch, fetch):
    (tmp_path / "gitconfig").write_text("[protocol \"file\"]\nallow = always\n[fetch]\npruneTags = true\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "gitconfig"))
    lib = tmp_path / "lib"
    git(tmp_path, "init", "-q", "-b", "main", str(lib))
    commit(lib, "a.txt")
    git(repo, "submodule", "--quiet", "add", str(lib), "lib")
    git(repo, "commit", "-qm", "lib")
    git(repo, "push", "-q", "origin", "main")
    wt = pushed_worktree(repo, "ABC-41")
    git(tmp_path, "clone", "-q", "--recurse-submodules", str(tmp_path / "origin.git"), "host")
    commit(lib, "b.txt")
    git(tmp_path / "host" / "lib", "pull", "-q", "origin", "main")
    git(tmp_path / "host", "commit", "-qam", "newer lib")
    git(tmp_path / "host", "push", "-q")
    git(repo / "lib", "config", "--add", "remote.origin.fetch", "+refs/heads/*:refs/heads/mirror/*")
    for ref in ("heads/mirror/mine", "tags/mine"):
        git(repo / "lib", "update-ref", f"refs/{ref}", own_commit(repo / "lib", ref))
    before = refs(repo / "lib")
    fetch(repo, wt)
    assert refs(repo / "lib") == before and git(repo, "rev-parse", "origin/main") == git(tmp_path / "host", "rev-parse", "main")


def script(path, text):
    path.write_text(f"#!{sys.executable}\n{text}")
    path.chmod(0o755)
    return str(path)


def test_ssh_gets_no_terminal_and_no_askpass_to_ask_with(repo, tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    monkeypatch.setenv("GIT_SSH", script(tmp_path / "ssh", f"""import os
open({str(seen)!r}, "w").write(f"{{os.getsid(0)}} {{os.environ['SSH_ASKPASS_REQUIRE']}}")
raise SystemExit(255)"""))
    assert worktrees.quiet_git(str(repo), "ls-remote", "ssh://host.invalid/app.git").returncode
    session_id, askpass = seen.read_text().split()
    assert int(session_id) != os.getsid(0) and askpass == "never"


def test_git_does_not_ask_for_a_password(repo, tmp_path, monkeypatch):
    class Locked(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="app"')
            self.end_headers()

        def log_message(self, *args):
            pass

    asked = tmp_path / "asked"
    monkeypatch.setenv("GIT_ASKPASS", script(tmp_path / "askpass", f"open({str(asked)!r}, 'w')"))
    server = TCPServer(("127.0.0.1", 0), Locked)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert worktrees.quiet_git(str(repo), "ls-remote", f"http://127.0.0.1:{server.server_address[1]}/app.git").returncode
    finally:
        server.shutdown()
        server.server_close()
    assert not asked.exists()


def test_something_git_left_behind_that_holds_its_output_is_no_error(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_SSH", script(tmp_path / "ssh", """import subprocess
subprocess.Popen(["sleep", "4"], start_new_session=True)
raise SystemExit(255)"""))
    assert worktrees.quiet_git(str(repo), "ls-remote", "ssh://host.invalid/app.git", timeout=2).returncode == 124


def test_a_git_that_hangs_is_stopped_with_its_ssh(repo, tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    monkeypatch.setenv("GIT_SSH", script(tmp_path / "ssh", f"""import os, time
open({str(seen)!r}, "w").write(str(os.getpid()))
time.sleep(60)"""))
    assert worktrees.quiet_git(str(repo), "ls-remote", "ssh://host.invalid/app.git", timeout=2).returncode == 124
    pid, end = int(seen.read_text()), time.time() + 5
    while time.time() < end:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    raise AssertionError("ssh still runs")
