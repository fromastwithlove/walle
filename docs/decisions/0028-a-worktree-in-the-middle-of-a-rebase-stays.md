# A worktree in the middle of a rebase stays

**Context**: 0027 looks at a detached worktree's last commit only. A rebase that has stopped is detached too, and holds commits it hasn't got to yet. When it started without a branch, nothing else has them: cleaning lost them, without a word when it stopped before the first one, or after following walle's own advice to make a branch.

**Decision**: While a rebase is under way in a worktree, on a branch or not, walle refuses to remove it, with `--yes` too, and says to finish or abort it first. After that, 0027 applies. This adds to 0027, whose reasons still hold.

**Why**: Either way out brings the commits back to where the check of the last one sees them. Turned down:

- Checking the commit the rebase started from, and refusing only when nothing has it: it would let a few more worktrees go, but not see commits the rebase has made or changed since, and it reads more of git's own files.
- Refusing only without a branch: `git checkout -b` works in the middle of a rebase, and the commits still to come are on no branch then either.
- Advising `git switch -c NAME`, which git refuses during a rebase: it also does during a cherry-pick, where `git branch NAME` is right.

**Consequences**: A worktree stays even when its rebase has nothing to lose, such as one of a branch, which keeps its commits until the end. walle looks for the folders git keeps for a rebase; if git ever renames them, only the check of the last commit is left. `git rebase --quit` also counts as finished, and leaves the commits that were still to come.
