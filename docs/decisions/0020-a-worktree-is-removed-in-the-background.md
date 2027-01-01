# A worktree is removed in the background, and its question doesn't stop the list

**Context**: `⌫` on a worktree checked it and removed it on the thread that reads the keys, so the list froze for as long as `origin` took to answer (up to a minute), and again while the folder and its DerivedData were deleted (#75). The fetch could also ask for a password in the middle of the list.

**Decision**: The check and the removal each run in a thread that only leaves its result; the key loop picks it up, draws and asks. One worktree goes at a time, with a line of its own below the list. Its question isn't modal: `y` removes, `n` or `esc` keeps, and every other key does what it always does. It waits while you type a search, pick a repo, read `?` or answer another question, and drops the keys pressed before it each time it appears. In the list the fetch goes through `quiet_git()`; `walle clean` still lets git and ssh ask, as it has the terminal. When `origin` can't be fetched, both say so in the question.

**Why**: A modal question, as before, would take the next key of someone who is moving through the list, and a `y` typed in a search would delete a worktree. Turned down as well:

- Several removals at once: git locks its config to delete a branch, so two can get in each other's way, and each needs its own question.
- Stopping when `origin` can't be fetched: offline, a worktree could then never go. What's deleted is still only what the last fetch showed to be on a remote.
- Deleting with `rm -rf` in a process of its own, in case Python held up the keys: while 300,000 files went, a key took 19 ms (median of 60, macOS, through tmux), the same as with nothing going on.

**Consequences**: Time passes between the check and the `y`, and the list works meanwhile. So walle asks Claude Code for the sessions again before the removal, a branch that got a commit since stays, and opening something in the worktree gives up the check. No worktree can be made in a repo while one is removed there, as the form reuses a folder that exists. A check given up on runs to its end unseen, its fetch for a minute at most. Outside tmux, walle finishes a removal before it quits or starts Claude, and ignores Ctrl-C until then; stopping the workspace during one still cuts it off. A key costs what it did (0.62 ms with 400 sessions, before and after).
