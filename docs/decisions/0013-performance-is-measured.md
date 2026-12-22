# Performance is measured before an approach is chosen

**Context**: walle runs all day beside Claude and heavy builds, and much of it runs again and again: the pane scan up to 4 times a second, the status bar's load every second, the hooks on every tool call. Small costs add up there unnoticed. In December 2026 `walle _statusline` took 85 ms a run (median of 25, macOS), about 20 ms of it Python starting and 27 ms importing modules it doesn't use. Nothing asked the Claude that writes a change to look at this.

**Decision**: `CLAUDE.md` sets a standard for every change: it names the hot paths, asks for the realistic options to be timed before one is chosen and for the result to be timed against `main`, and has the numbers reported. The steps for an issue (0004, 0006) include it in the plan, after the tests and in the review.

**Why**: Cost is counted as time per run × how often it runs, so the effort goes where it's felt. Measuring every change was turned down: a number for a command run once a week only adds work. So were timing limits in the tests, which fail on a busy machine; tests check the cause instead, such as how many processes start. A benchmark script in the repo was turned down for now, as each hot path needs a different one.

**Consequences**: Changes to a hot path take longer, and one that makes it slower needs a reason and the user's OK. The numbers come from one machine, so only a before and after from the same one compare. The list of hot paths in `CLAUDE.md` has to follow the code.
