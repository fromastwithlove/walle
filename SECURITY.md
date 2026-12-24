# Security

## Reporting a vulnerability

Please don't open a public issue. Use **Report a vulnerability** on this repo's Security tab (GitHub's private vulnerability reporting), and include what you found and how to reproduce it.

## What walle reads, and where it keeps it

walle runs on your Mac and talks to no server of its own.

- **Linear:** a personal API key from the macOS keychain (item `walle-linear`). Add it yourself with `security add-generic-password -U -s walle-linear -a "$USER" -w`, so it never lands in your shell history or a dotfile. walle only reads with it.
- **GitHub:** the credential git already uses for a repo's remote (`git credential fill`, never prompting), else `gh auth token`. walle only reads issues with it.
- To mark worktrees whose issue is done, the names of worktrees that look like an issue key (`APP-123`) go to Linear, and the numbers of those like `GH-12` to GitHub, each only when you use it. The number of a `GH-12` you type for a new worktree goes to GitHub too, for its title, when walle doesn't have that issue yet.
- Tokens stay in memory: walle never writes them to disk, logs or tmux, and sends each only to its own service (`api.linear.app`, `api.github.com`).
- **Cache:** the issues list is kept in `~/.cache/walle/issues.json`, readable only by you. Delete it any time; walle fetches again.
- Claude Code's own session files are read in place, under `~/.claude`.

## Private data in contributions

This repository is public. Code, tests, docs, commit messages, issues and pull requests must never contain anything from private sources: ticket keys, titles or descriptions from Linear, Jira or private repos, team, project or cycle names, people, or work repo names. Use made-up examples such as `APP-123`, `Fix login crash` and `my-app`.
