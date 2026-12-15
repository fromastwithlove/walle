# 3. The list writes the state log

Status: accepted, December 2026 (#41)

## Context

walle sees each running session move between `✻`, `!` and `●`, then forgets it. Keeping those changes is what any look back at your work needs, and the history only exists from the day walle starts keeping it. Two places know the states: walle's hooks in Claude, and the list, which reads the hooks' states from the panes several times a second and corrects them.

## Decision

- The list appends one JSON line per change to `$XDG_STATE_HOME/walle/states.jsonl` (`~/.local/state/walle/` by default): the time in UTC, the session, its folder, the old and the new state. A `null` old state means the list didn't know it, and a `null` new state means the session stopped.
- It writes only in the workspace, and only on a change.
- At 5 MB the log moves to `states.1.jsonl`, replacing the one there. It's on by default, readable only by you, and `WALLE_STATE_LOG=off` turns it off. `walle uninstall` lists it and moves it to the Trash.

## Why

- The list is where the states are right. No hook fires on Esc or on the answer to a permission prompt, so only the list knows when those states ended. The list also guesses the states of Claudes started without walle's hooks. Logging from the hooks would also start a process on every tool call.
- One list runs per workspace, so the lines aren't written twice.
- JSON lines can be appended without reading the file, survive a cut-off last line, and are easy to read with `jq` or a few lines of any language. Each change is a single `write` on a file opened for appending.
- A size cap keeps the file bounded without rewriting it. Dropping old lines by age would mean rewriting the file. At a few hundred bytes a change, 5 MB is months of use, so two files keep months of history in at most 10 MB.
- The state directory and not the cache, because anyone may delete the cache, and the XDG spec names state for history and logs.

## Consequences

- Nothing is written while the list isn't running, for example when it's hidden or the workspace is stopped. The next line for such a session has a `null` old state. A session that stopped meanwhile gets no end line.
- The row times from #6 still start fresh when the list restarts. The log could fill them in later, as long as it can tell that no change was missed.
- A background session that drops out of `claude agents` for one reload shows up as stopped and then started again.
