---
paths:
  - "src/walle/worktrees.py"
  - "src/walle/sessions.py"
  - "src/walle/workspace.py"
  - "src/walle/tui.py"
  - "src/walle/cli.py"
  - "src/walle/uninstall.py"
  - "src/walle/update.py"
---

# Deleting, closing and overwriting

walle removes worktrees, branches and sessions, and ends processes. What's lost there is lost for good, so these hold for each of them:

- **Look again right before.** What was read before a question, a fetch or a wait is only good for showing. Read it again after the answer, `--yes` included.
- **Not knowing means keeping.** `isLive` is `True`, `False` or `None`, and only `False` lets a session go (decision 0017). A command that fails or answers oddly counts as not knowing. Only a fetch that fails doesn't: the last one counts then, and the question says so (decision 0020).
- **Only what was confirmed.** Keep the ids from the question. What's new since then stays, and nothing takes the place of a target that's gone.
- **Look in every place that knows.** A Claude that just started has no transcript yet, one in a pane may not be in `claude agents` yet, one that moved to another folder is listed under its first, and `claude agents` can fail. None of them alone says that nothing runs.
- **Nothing beside it.** Cleaning up after one thing never touches another: `git worktree prune` forgets every worktree whose folder is away for the moment.
- **The exact thing, not its name.** A branch is `refs/heads/NAME` with its full commit, a folder its full path, a pane its own process. Names clash: with tags, with folders called the same, with a shell that's used again.
- **Git does what the user's settings say, too.** With `fetch.pruneTags` or another `remote.origin.fetch`, a plain `git fetch --prune` deletes your own branches and tags (#134). Name the refs a command may write, and test it with such a setting.
- **Say what would be lost.** A commit that no branch, tag or remote branch has, a change that isn't committed, a process that isn't Claude's: refuse, and say how to keep it.
- **One function for every way in.** The list, the commands and the popup call the same function, which does the checks. A check in only one of them is a bug in the others (#75 fixed the list, and `walle clean` kept the bug as #115).
- **Git's own refusals stay.** Never `--force`, and never `rm` in place of `git worktree remove`.
