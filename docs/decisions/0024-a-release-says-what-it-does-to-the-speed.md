# A release says what it does to the speed

**Context**: Each change to a hot path is timed against `main` (0013), on one machine and with a script that isn't kept. Small steps in the wrong direction can add up over a release without one that stands out, and nobody else sees the numbers (#107).

**Decision**: `scripts/bench` times two versions in turns on the same made-up data: opening walle, a key, `walle list`, the status line, and CPU and memory while idle. The Release workflow runs it for the new version and the release before, on one Linux runner beside the tests, and the table goes into the notes. A gap smaller than the middle half of either version's runs is "no clear difference". A slower result only warns, and a benchmark that fails or takes over 15 minutes leaves the notes without a table. This replaces the part of 0013 that turned down a benchmark script in the repo; the rest of it stays.

**Why**: 0013 found that each hot path needs a different script. That's still so for a single change, but what people notice is the same few things in every release. Both versions run on the same machine in turns because shared runners differ from one another and change speed while they run. Turned down:

- Timing limits, in the tests or for a release: they fail on a busy machine.
- hyperfine, which can't take turns between two commands or time a screen; pyperf and asv, which are packages.
- A macOS runner, though walle is for macOS: the middle half of its runs was about 20% wide, on Linux 3%, so a step of 10% didn't show, and one try got no machine in 15 minutes. Between 0.3.0 and this change a Mac and the Linux runner said nearly the same: `walle list` 24% and 25% faster, memory 4% and 5% more.
- Numbers kept from release to release: they'd come from different runners.
- A significance test: the middle half needs no explaining in the notes, and is the stricter one at 20 runs.
- One long look at the idle CPU: the same version took between 8% and 12% from one start to the next, so each sample is a fresh start, for 10 s, in which the list reloads exactly once.

**Consequences**: The times in the notes are a Linux machine's, so for a Mac only the differences say something, and what gets slower on macOS alone doesn't show; `scripts/bench` on a Mac does show it. A release waits for the benchmark when it takes longer than the tests. Small steps below the spread still go unseen, most of all in the idle CPU. The data has many sessions, but no worktrees, big repos or dozens of panes, so a change to `git_state` or the pane scan still needs a measurement of its own. What Claude Code itself costs isn't in the numbers, as `claude` is a stand-in. When the list looks different, what the script waits for on the screen has to follow, and a release before that change can have empty cells.
