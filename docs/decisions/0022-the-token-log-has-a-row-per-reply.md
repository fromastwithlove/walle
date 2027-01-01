# The token log has a row per reply

**Context**: What a session spent is only in its transcript, and that goes after Claude Code's `cleanupPeriodDays` or with its worktree (#108). A look back (#42) needs it for longer. A transcript repeats a reply's usage on several lines, and a fork copies its session's replies with their ids and times under its own session id, with no sign that they're copies.

**Decision**: `$XDG_STATE_HOME/walle/tokens.db`, an SQLite database, has a row per reply: its time, its kinds of tokens, and where it came from (session, folder, branch, model, fast mode or not, subagent or not). The key is a hash of the message id. A line with more tokens replaces the one there; else the first session read keeps the reply, so a session is read before its forks, by when its file was made, and before its subagents. The list reads the transcripts that changed in a thread of its own, when it starts and every 10 minutes, and `move_to_trash` reads a session's once more before it goes; for `⌫` the list does that while it asks, so the keys don't wait for a big one. At 50 MB the oldest tenth goes. It's on by default, and `WALLE_TOKEN_LOG=off` turns it off.

**Why**: The ids have to be kept in any case, as totals can't tell a copy from a new reply once the original is gone. With them as the key, repeated lines, a second read and forks need no code of their own, and the pauses and context sizes #42 is after stay too. Turned down:

- A line per session, day and model, with the ids beside it: 19 bytes a reply instead of 42, but with code of its own to replace a session's totals and to leave out copies.
- JSON lines, as the state log has: an append can't replace a row, so each look at a running session would add its totals again, and the copies need an index anyway.
- Counting in `parse_claude`, which reads the same lines: it runs at every reload for each running session, and the totals needn't be fresher than a transcript's life, a day at least. On its own the reload costs what it did (17 ms of CPU with 300 sessions, 87 ms when a 30 MB transcript grew), and a look by the log 11 ms, or 74 ms with that transcript; the first one reads 680 MB in 3 s.
- Money: prices change, and a plan isn't billed by token.

Of what else a line says, fast mode is kept: it costs more per token, on a subscription it's paid from usage credits, and nothing else records it. Left out, as #42 compares shares of the cost and not bills:

- `service_tier`: Claude Code sends no batches, and a priority tier is a commitment that's no longer sold.
- `inference_geo`: US-only inference costs 1.1 times as much for every kind of token, and is usually set for all of an organization, so shares stay the same.
- `server_tool_use`: it stayed 0 in transcripts with a dozen web searches, as Claude Code makes those in requests of their own. So it wouldn't count them.
- `fallback_credit`: the credit is already in the kinds of tokens, as cache reads instead of writes. An attempt the first model declined is in `iterations`, but not whether it was billed.

The higher price of a long prompt on some models needs no field: a row has the size of its prompt.

**Consequences**: Transcripts that Claude Code deletes while the list isn't running are missed, and so is what's written in the last 10 minutes of a session deleted without walle. A fork deleted before the list ever read its original keeps the replies they share, and so can one on a file system that doesn't tell when a file was made; the sums stay right. Transcripts don't name the plan or account, so two on one machine are counted together. The line format isn't documented; what walle doesn't know is skipped. Reading it needs SQLite, which macOS has, and a Python built without it keeps no log.
