# walle

A tmux workspace for Claude Code, in plain Python (3.9+, no packages) with curses and its own tmux server (`tmux -L walle`).

- `src/walle/`: `cli.py` (commands), `tui.py` (the sessions list), `popup.py` (the new-worktree form), `worktrees.py`, `workspace.py` (tmux), `sessions.py`, `theme.py`, `cells.py` (how wide text is: use its `width` and `cut` for what's drawn, not `len` and slices)
- `src/walle/data/`: `tmux.conf`, the colour themes `dark.conf` / `light.conf` with `styles.conf`, `load.sh`, the manual `walle.1`
- `./walle` runs this clone; `uv run pytest` runs the tests (they use a temporary HOME)

## Where the rules are

This file holds what's always true. The rest is loaded where it's needed:

- **Before you start on an issue, a bug fix or a feature, use the `work-on-issue` skill.** Before you create or edit an issue, use `write-issue`. Their steps aren't optional, however small the change.
- `.claude/rules/` has the rules for parts of the code: `deleting.md`, `speed.md`, `screen.md`, `tests.md`. They load when you read or change a matching file with Read, Edit or Write, or read one with `cat` or `head`, but not when a shell command such as `sed -i` changes it: read them yourself before you start.
- `.claude/agents/reviewer.md` is the sceptical reviewer, `docs/decisions/` has what was decided and why, and `docs/known-limits.md` the rare cases that stay as they are: don't file or fix those.

## Always, ask first, never

- **Always**: look again right before you delete, close or overwrite something, and keep what you aren't sure about. Change every way there: each key, command, tab and popup that does the same. See a test for changed behaviour fail before you make it pass. Report the numbers, before and after, when speed is the point.
- **Ask first**: anything the issue leaves open or that differs from it, a hot path that gets slower, a new setting, and a change in what walle deletes or how it asks.
- **Never**: private data in anything that leaves this machine, `--force` on a worktree, a test or check weakened to get a change through, a package, the `walle` tmux server in use for a check.

## Private data: never in this repo

walle is public. NEVER put anything from private sources (Linear, Jira, Slack, private or work GitHub/GitLab repos, real `walle issues` or `walle list` output) into anything that leaves this machine: code, comments, tests and fixtures, docs and screenshots, commit messages, GitHub issues, PRs and comments.

- That includes ticket keys and titles, descriptions, labels, team, project and cycle names, people, and work repo names.
- Use made-up examples instead (`APP-123`, `Fix login crash`, `my-app`), never one adapted from a real ticket.
- Real data seen while testing stays in the terminal. Before a commit or a GitHub write, check that the text has none of it.

## For everyone, not one setup

walle is for anyone who runs Claude Code, so a feature must work on setups unlike ours. Check this when planning a feature, before writing its issue, and say in the issue how it works for someone else.

- Read what the tools already provide (Claude Code's data, git, tmux, Linear's or GitHub's own fields), never a convention only some repos follow: label names, branch or ticket formats, folder layouts. A priority from Linear's field, yes; one from `priority: high` labels, no.
- Optional parts stay optional: no Linear key, no GitHub credential, no Xcode, any repo and branch naming. Without one, its feature stays out of sight, and nothing breaks or nags.
- Defaults suit most people. Anything team- or taste-specific gets a setting (`WALLE_*`, or `git config` per repo) documented in the manual.
- If it only fits our own workflow, it doesn't go in walle: it belongs in personal config such as `~/.config/walle/tmux.conf`, or a script.

## Conventions

- Comments only where the code can't say it (a why, a constraint, an ordering), one or two lines, as sparse as the file.
- Docs change with the code, each at its own depth:
  - `data/walle.1` (mdoc, shown by `walle help`) is the full reference: every command, key, setting and behaviour. `mandoc -T lint` checks it; `tests/test_manual.py` fails when a `WALLE_*` variable is missing.
  - `README.md` stays short: what walle is, install, the main commands and keys, then a pointer to `walle help`. Details belong in the manual, not here.
  - A new key also goes into `HELP` in `tui.py` (the `?` screen), a new command into `cli.py`'s docstring.
- A choice that shapes walle gets a short record in `docs/decisions/` (format in its README), added with the change.
- Plans are GitHub issues, with no roadmap file (`enhancement`, `bug`, and `upstream` for Claude Code problems walle works around); a worktree for issue 12 is `GH-12`, and its last commit closes it (`Closes #12`).
  - What to pick up next is the milestone: the next release's, named after its version (`0.2`), first, in the order its description gives, then `Later`. A new issue goes into one of them; `upstream` issues stay without.
  - An issue picked up from `Later` moves to the next release's milestone first, and one closed as not planned leaves its milestone.
- Issues, comments and pull requests on walle's GitHub need no OK from the user; the check for private data comes first, every time.
- `main` only takes pull requests. Open one once the work is checked, and see it through to the merge:
  - Set it to auto-merge by rebase, so its commits land as they are; if its checks have already passed, merge it that way.
  - Watch its checks in the background until it's merged. When one fails, read its log, fix the cause on the same branch and push. Never skip or weaken a test or a check to get it through.
- The tmux features walle uses need tmux 3.3; check `tmux -V` before using anything newer.
