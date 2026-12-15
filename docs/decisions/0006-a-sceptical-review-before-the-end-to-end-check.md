# A sceptical review before the end-to-end check

**Context**: The steps for an issue (0004) end with tests and a check in real tmux, both run by the Claude that wrote the change. It checks what it meant to build, so a wrong assumption in the plan passes its own tests.

**Decision**: A new step between the tests and the end-to-end check: a new agent on the session's own model reads the issue and the diff, without the plan or the reasoning behind it, and reports bugs, broken rules from `CLAUDE.md`, missing tests or docs and what breaks on other setups. The author checks each finding in the code, fixes the real ones and says which it dropped. This adds to the steps in 0004.

**Why**: A reviewer that only sees the issue and the diff isn't led by the author's reasoning. A smaller model was turned down: it costs less, but misses the subtle bugs the step is for. So was a review in the same conversation, which only rereads its own reasoning. Findings are checked before they're fixed, because a reviewer asked to doubt also reports problems that aren't there.

**Consequences**: Each issue takes one more agent run at the full model's cost. Fixes from the review still go through the end-to-end check, as it comes after.
