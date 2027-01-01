# A project is its folder, and its name only shows it

**Context**: A project was known by its folder's name alone, so `~/work/api` and `~/home/api` were one: they shared a heading, `t` made the worktree in whichever came first, and the other's worktrees and GitHub issues were missing (#74). Forks, private copies and names like `web` or `app` make that common.

**Decision**: The key is the folder: the repo's main checkout for a session in a worktree, else the folder the session ran in. Two kinds of folder with their repo's name count as that repo, as they did: one inside it without a `.git` of its own (`my-app/src/my-app`), and a linked worktree kept elsewhere. The name is the folder's last part, and where several projects have the same one, as many parent folders go before it as it takes to tell them apart. The Sessions tab compares the projects of all sessions, whatever the search shows; the Issues tab and the repo picker compare their own repos.

**Why**: The folder is what Claude Code names a project's transcripts after, and what git's linked worktrees point back to. Names that get longer only where they clash are what Emacs and tmux-sessionizer do. Turned down:

- Asking git for each folder's repo: 757 ms for 36 folders (median of 20 runs, macOS), with a process each, in a load that runs every 10 seconds. The names take 0.06 ms for 600 sessions.
- `realpath` on each folder: Claude Code and git already give the real path.
- The full path, or always one parent: longer for everyone, in a list that's often narrow.
- Any part of the path that's unique, with `…` for the rest, as VS Code does: shorter, but it doesn't read as a folder.
- Taking a deleted folder for the live one with its name: that guess is the bug.

**Consequences**: Sessions of a moved or deleted copy get their own heading, and while they're there the live one has the longer name too. A repo can be `work/api` on one tab and `api` on the other, when the repo it clashes with is only on the first. In `walle list --json`, `project` is the longer name then, and `folder` tells projects apart. A session that has no folder in its transcript yet, in a folder no other session ran in, still goes by the end of Claude's name for it.
