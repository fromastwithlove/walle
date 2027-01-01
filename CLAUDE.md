# walle

A tmux workspace for Claude Code, in plain Python (3.9+, no packages) with curses and its own tmux server (`tmux -L walle`).

- `src/walle/`: `cli.py` (commands), `tui.py` (the sessions list), `popup.py` (the new-worktree form), `worktrees.py`, `workspace.py` (tmux), `sessions.py`, `theme.py`, `cells.py` (how wide text is: use its `width` and `cut` for what's drawn, not `len` and slices)
- `src/walle/data/`: `tmux.conf`, the colour themes `dark.conf` / `light.conf` with `styles.conf`, `load.sh`, the manual `walle.1`
- `./walle` runs this clone; `uv run pytest` runs the tests (they use a temporary HOME)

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

## Quality and performance

walle runs all day beside Claude and heavy builds, so it has to be fast, light and simple. This holds for every change, a small fix too, with or without an issue.

- Fix the cause, not the symptom, with the simplest code that fully solves it. Reuse what's there, and leave no dead code, duplicates or "for now" workarounds.
- Cost is time per run × how often it runs. The hot paths, where every millisecond counts:
  - the list's key loop and `draw` (each key), and its worker's `pane_scan` (up to 4 times a second)
  - `load.sh` and the status bar's formats (every second), `walle _statusline` and the hooks in `WALLE_HOOKS` (each Claude update or tool call, in every session)
  - `all_sessions` (every 10 s), `git_state` (every 5 s), and the start of any `walle` command, imports included
- The key loop never waits for a process, the network or a big file: that goes to a background thread, and the list shows what it has meanwhile.
- Do less before doing it faster: no new process where a tmux format, a file or one combined call will do, no polling where a hook or event exists, no reading again what hasn't changed, no import on a hot path that only another command needs.
- Measure, don't guess. When a change touches a hot path or something you wait for, time the realistic options before choosing one, then the finished change against `main`:
  - the median of 20 runs or more on the same machine, with CPU time and the number of processes started where they matter
  - with made-up data at a heavy user's size (hundreds of sessions, dozens of panes, a big repo) under a temporary HOME
- Turn down the slower option unless it's clearly simpler and the difference can't be noticed at that frequency. A hot path that gets slower needs a reason, and the user's OK.
- Report the numbers, before and after, with how they were measured. If nothing needed measuring, say why in a line; never call something faster without numbers.
- `python3 scripts/bench` times this clone against `main` for opening walle, a key, `walle list`, the status line, and CPU and memory while idle (3 minutes; `--runs 10` for a quick look at the times); a release runs it for its notes. Don't build or test meanwhile. What it doesn't time needs a script of its own, which stays out of the repo, unless everyone would notice it in a release: then add it there.
- No timing limits in tests, as they fail on a busy machine: test the cause instead, such as how many processes a scan starts or that the cache is used.

## Colours

- Every colour comes from one palette, by role: `make_palette()` in `tui.py` for curses, the `@c_*` options in `data/dark.conf` and `data/light.conf` for tmux. Drawing code and tmux formats use the roles (`C["accent"]`, `#{@c_text}`), never a colour number or `curses.COLOR_*`.
- Each role has a value for dark and for light backgrounds; a new role needs both, and the 8-colour fallback.
- Reuse a role before adding one. The look: an orange accent (`accent`, `brand`), lavender for what's selected (`selection`, `selected`, `❯` before it), green `success`, red `error`, grey `muted` text, no background bands.
- Style options in tmux take no formats: set them in `styles.conf` with `set -gF`.
- Separate parts with spaces in logical groups, as the key hints do: one space inside a group, two between groups (`opus 5.5 high  96k ctx ↻1`). No ` · ` dots or other drawn separators between items; words can join parts too (`New worktree in walle`). The `│` bars in the tmux status bar stay.
- In the tmux status bar, `label value` items stay one space apart (`cpu 12% mem 3.4G`, `5h 42% 7d 18%`); the wider gap is only between window names.

## Conventions

- Comments only where the code can't say it (a why, a constraint, an ordering), one or two lines, as sparse as the file.
- Docs change with the code, each at its own depth:
  - `data/walle.1` (mdoc, shown by `walle help`) is the full reference: every command, key, setting and behaviour. `mandoc -T lint` checks it; `tests/test_manual.py` fails when a `WALLE_*` variable is missing.
  - `README.md` stays short: what walle is, install, the main commands and keys, then a pointer to `walle help`. Details belong in the manual, not here.
  - A new key also goes into `HELP` in `tui.py` (the `?` screen), a new command into `cli.py`'s docstring.
- A choice that shapes walle gets a short record in `docs/decisions/` (format in its README), added with the change.
- Plans are GitHub issues, with no roadmap file (`enhancement`, `bug`, and `upstream` for Claude Code problems walle works around); a worktree for issue 12 is `GH-12`, and its last commit closes it (`Closes #12`).
  - The title is a plain sentence about the outcome, with no prefix: walle builds the worktree name from it.
  - What to pick up next is the milestone: the next release's, named after its version (`0.2`), first, then `Later`. A new issue goes into one of them; `upstream` issues stay without.
  - An issue picked up from `Later` moves to the next release's milestone first, and one closed as not planned leaves its milestone.
- Issues, comments and pull requests on walle's GitHub need no OK from the user; the check for private data comes first, every time.
- `main` only takes pull requests. Open one once the work is checked, and see it through to the merge:
  - Set it to auto-merge by rebase, so its commits land as they are; if its checks have already passed, merge it that way.
  - Watch its checks in the background until it's merged. When one fails, read its log, fix the cause on the same branch and push. Never skip or weaken a test or a check to get it through.
- The tmux features walle uses need tmux 3.3; check `tmux -V` before using anything newer.

## Working on an issue

In this order:

1. Research best practices from well-established sources: the docs, changelogs and upstream issues of Claude Code, tmux and git, and mature tools that solve the same problem. Post it on the issue as a comment with the links.
2. Read the code it touches and `docs/decisions/`.
3. Plan the change, its tests, its docs (manual, README, `?` screen) and whether it needs a decision record: the path chosen and the options turned down, with their measurements where "Quality and performance" asks for them. Build what the issue says, no more and no less; when the code shows that it's wrong or leaves something open, say so on the issue and ask before you do it differently.
4. Write the tests first, then build until they pass, with one `uv run pytest` at the end. Then measure the change against `main`.
5. Have a sceptical reviewer read the change: a new agent on this session's model (no `model` override, never a smaller one), given only the issue and `git diff`, not your plan or reasoning. It looks for bugs, broken rules from this file, wasted work on hot paths, missing tests or docs, what breaks on someone else's setup, what the issue asks for and isn't there, and what's there though it doesn't ask for it, each with `file:line` and how it fails, and no style nits. Check each finding in the code, fix the real ones (with a test where one fits), and say which you dropped and why.
6. Check it end to end with `sh scripts/e2e start`, then `wait`, `keys` and `screen`: this clone's walle on a throwaway tmux server, never on the `walle` server in use. `start --seed` fills the list with a made-up session in each state and two worktrees; change a state in the run's `agents.json`.
   - Show the screen before and after the action, and check what it changed besides the screen: files, git, tmux options.
   - Try every way a user can get to the feature (each key, command and tab), or say which you skipped.
7. Clean up with `sh scripts/e2e stop`, and remove anything else the work left: throwaway servers, temporary files. Leave the worktree you're in, as removing it takes away the folder the session runs in. Another one can go once its pull request is merged, with `walle clean NAME --yes` from the main checkout. Never `git worktree remove --force`: `clean` refuses one with uncommitted changes or a session that may run there.
