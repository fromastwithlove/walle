# A commit counts as kept when a branch, a tag or a remote branch has it

**Context**: A worktree without a branch (a detached checkout) can hold commits that are nowhere else, and cleaning it removed them without a word (#114). With the folder goes its own reflog, so nothing leads to them afterwards.

**Decision**: A detached worktree goes only when a branch, a tag or a remote branch contains its last commit, asked with one `git rev-list` and asked again right before the folder is removed. Otherwise, and when git can't tell, walle refuses, with `--yes` too, and names the command that makes a branch there. One that is on another branch than when walle asked stays as well.

**Why**: Branches and tags stay until someone deletes them by name. Turned down:

- A reflog or a stash: git expires the first by itself, and the second isn't where anyone looks for a commit.
- Another detached worktree on the same commit: cleaning that one next would rely on this one.
- Making the branch for you: it needs a name, and a leftover branch for each throwaway checkout is clutter nobody asked for.
- Asking "remove it anyway?": `--yes` would answer that without anyone reading it.
- Fetching first: the last fetch can only be missing something, so at worst walle refuses.
- Leaving `⌫ removes the worktree` below the list for a detached worktree whose commit is kept: knowing that costs a process for each (0009).

**Consequences**: Throwing away a detached experiment takes a step more: a branch there, or `git worktree remove` yourself. Commits the worktree was on earlier aren't looked at, only its last one. A remote branch that was deleted on the host since the last fetch still counts.
