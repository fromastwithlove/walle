# A seeded end-to-end run has real processes

**Context**: `scripts/e2e` (0004) starts with an empty list, so each check of a feature that needs a row made its own sessions and stand-in `claude` (#103). walle takes a session as running by what `claude agents` says and by its process, and closes one by signalling that process.

**Decision**: `start --seed` makes a repo with two worktrees and a session in each state. Each running one has a real process, a `sleep` in a pane of the run's outer tmux server. The stand-in `claude agents` answers from `agents.json` in the run's folder, without the sessions whose process is gone. `CLAUDE.md` asks for the screen before and after an action, its side effects, and every way to the feature.

**Why**: As panes, the processes end with the server that `stop` kills anyway. Process ids in a file were turned down: by the time of `stop` they could be another program's. Leaving out ended processes is what Claude Code does, so a session closed in walle shows as ended. `--seed` with a folder of your own was turned down, as its worktrees would be made in that repo. So were a written map of walle's features, a second manual to keep in step, and made-up issues, as the addresses of GitHub and Linear are fixed in the code.

**Consequences**: Plain `start` stays empty, with the same stand-in. Opening a session still runs a `claude` that ends at once. Deleting one in a run moves its made-up transcript to your own Trash, the one write outside the run's folder: walle calls `/usr/bin/trash` by its full path, and that doesn't go by HOME. A new state in `STATES` fails the tests until it's seeded. The sessions end by themselves after a day.
