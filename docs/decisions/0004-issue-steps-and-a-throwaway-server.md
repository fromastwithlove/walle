# 4. Set steps for an issue, checked on a throwaway tmux server

Status: accepted, December 2026 (#49)

## Context

Claude working on a walle issue chose its own steps. It skipped some, mostly the check in real tmux, and test runs left tmux servers, sockets and temporary folders behind. walle always uses the socket name `walle`, so a check could only run on the server in use.

## Decision

- `CLAUDE.md` sets the order: research, read the code and decisions, plan, tests first, check end to end, clean up. The research goes into a comment on the issue, and a decision record keeps only the path chosen.
- `scripts/e2e` runs this clone's walle on a throwaway server: a temporary folder as `TMUX_TMPDIR` and HOME, an outer tmux server running `./walle` at 160×45, a wait that polls the screen, and a stop that kills both servers and removes the folder.
- In that run, `claude` is a stand-in that does nothing, and walle starts in a new git repo in that folder.

## Why

- Claude Code's guidance names a check Claude can run as the most useful line in `CLAUDE.md`, and asks for a short file in plain words. So the section is six short steps, and the details live in the script.
- tmux puts a `-L` socket under `TMUX_TMPDIR`, so a temporary one gives walle its own server without changing walle. A setting for walle's socket name was turned down: it changes walle for a check. So was a window on the server in use, as fzf's tests do: it isn't isolated.
- The script's own tmux calls give the socket by full path (`-S`). With `-L` and the folder gone, tmux would look in `/tmp`, where the real server is.
- The stop removes the folder and not only the servers, as tmux doesn't always remove its socket when it ends badly (libtmux's tests note the same).
- tmux's tests, libtmux and fzf all wait for what's on screen, polling every 0.05 s for up to 10 s, never for a fixed time.
- With a temporary HOME, Claude Code isn't logged in: its login is in the Keychain, keyed to the config folder. Most checks are about walle and tmux, and a stand-in also works where Claude Code isn't installed. A new git repo keeps worktrees made in the check out of this clone.

## Consequences

- A check that needs a real Claude, such as walle's hooks in a live session, isn't covered by the script.
- The run's folder is noted in the clone's git folder, so each worktree has its own, and `start` replaces the one before. A run whose note is lost stays until the system cleans its temporary folder.
- The script runs with `sh scripts/e2e`, as it isn't marked executable.
