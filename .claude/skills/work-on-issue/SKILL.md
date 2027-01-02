---
name: work-on-issue
description: The steps for building a walle issue, from reading it to the merged pull request. Use whenever you start on an issue, a bug fix or a feature in walle, also without an issue.
---

# Working on an issue

In this order. The issue says what to build; these steps say how to get there safely.

1. **Read the issue and its comments.** Build what it says, no more and no less. If something is open, missing or wrong, settle it first with the `write-issue` skill: say so on the issue, and ask before you do it differently. Don't choose quietly.
2. **Research** best practices, unless the issue has them: the docs, changelogs and upstream issues of Claude Code, tmux and git, and mature tools that solve the same problem. Put what it changes into the issue, with the links.
3. **Read** the code it touches, `docs/decisions/`, and the files in `.claude/rules/` whose `paths` match. They load by themselves when you read or change a matching file with Read, Edit or Write, or read one with `cat` or `head`, but not when a shell command such as `sed -i` changes it: so read them yourself.
4. **Plan** the change, its tests, its docs (manual, README, `?` screen) and whether it needs a decision record: the path chosen and the options turned down, with their measurements where `speed.md` asks for them. Search for every caller of what you change, and go through the issue's "Every way there".
5. **Write the tests first** and run them on the unchanged code. Each one for a row of "Done when" that isn't so yet has to fail for the reason the issue gives, and each one for "Stays the same" has to pass; keep that output for the pull request. Then build until they pass, with one `uv run pytest` at the end.
6. **Measure** the change against `main` where `speed.md` asks for it.
7. **Have it reviewed** by the `reviewer` agent, on this session's model and never a smaller one. Give it the issue without its "Plan" (in an older one, also without the cause and the suggested fix), so that it looks for the cause itself, and nothing of your reasoning. Give it everything since the branch left `main`, as plain `git diff` leaves out commits and new files: `git add -N . && git diff --merge-base origin/main`. Check each finding in the code, fix the real ones (with a test where one fits), and say which you dropped and why. After a fix that changes behaviour, have the new diff reviewed once more.
8. **Check it end to end** with `sh scripts/e2e start`, then `wait`, `keys` and `screen`: this clone's walle on a throwaway tmux server, never on the `walle` server in use. `start --seed` fills the list with a made-up session in each state and two worktrees; change a state in the run's `agents.json`.
   - Show the screen before and after the action, and check what it changed besides the screen: files, git, tmux options.
   - Try every way a user can get to the feature (each key, command and tab), or say which you skipped.
9. **Open the pull request** and see it through to the merge (`CLAUDE.md`). It says what each "Done when" row was checked with.
10. **Clean up** with `sh scripts/e2e stop`, and remove anything else the work left: throwaway servers, temporary files. Leave the worktree you're in, as removing it takes away the folder the session runs in. Another one can go once its pull request is merged, with `walle clean NAME --yes` from the main checkout. Look at `git -C .worktrees/NAME status --ignored` first, as `clean` removes ignored files without a word. Never `git worktree remove --force`: `clean` refuses one with uncommitted changes or a session that may run there.

For a bug, also find out **why nothing caught it**, and change one thing so that the next one like it is caught: a test, a check in `tests/test_guidelines.py`, or a line in `.claude/rules/`, in that order of preference. Look for the same mistake elsewhere in walle's code.

**Know where to stop.** Git, tmux and Claude Code always have one more state to guard against. File what loses work or does the wrong thing in ordinary use. What takes an unusual state (a bisect, an odd setting) or two things within the same moment goes into `docs/known-limits.md` as a line, without an issue, and isn't added to the change you're making.
