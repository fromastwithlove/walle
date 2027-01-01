---
paths:
  - "src/walle/**"
  - "scripts/bench"
---

# Quality and performance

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
