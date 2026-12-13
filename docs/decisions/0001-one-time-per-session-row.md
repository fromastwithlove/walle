# 1. One time per session row, counted from the state change

Status: accepted, December 2026 (#6)

## Context

Each session row shows one time. It was how long ago Claude last wrote to the transcript. For a `!` or `●` row that is close to how long the session has waited, but a background sub-agent or a late write moves it, and nothing says what the number means.

## Decision

- A row keeps one time, with nothing beside it.
- For `!` and `●` rows it counts from when the list saw the session get that mark. A permission prompt noted by walle's hooks counts from when it asked.
- When the list hasn't seen a change yet (just started, or a session it first sees), it falls back to the transcript's time. `✻` rows and sessions that aren't running keep the transcript's time.
- The manual says what the time means for each mark.

## Why

- A second number (wait time beside last activity) would make every row harder to read. It would also raise the question of which number matters.
- The list already reads each pane's state several times a second, so the time of a change costs nothing extra. It needs no new hook, file or setting, and it works for Claudes started without walle's hooks.
- A wrong time is worse than a less precise one. So whenever the list doesn't know when a mark began, it shows the transcript's time, as before.

## Consequences

- The time resets when the list restarts, until the next change. The state log (#41) can fill that in.
- `walle list` has no memory between runs and keeps the transcript's time.
