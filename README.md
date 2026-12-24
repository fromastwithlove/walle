# walle

[![Tests](https://github.com/fromastwithlove/walle/actions/workflows/tests.yml/badge.svg)](https://github.com/fromastwithlove/walle/actions/workflows/tests.yml)
![macOS 15+](https://img.shields.io/badge/macOS-15%2B-lightgrey)
![No dependencies](https://img.shields.io/badge/python%20packages-none-lightgrey)

Run several [Claude Code](https://claude.com/claude-code) sessions at once and see which one needs you. walle is a tmux workspace for Claude Code on macOS: your sessions in a list on the left, Claude on the right, and each ticket in its own git worktree, removed again in one step, caches included.

[Install](#install) | [Quick start](#quick-start) | [Keys](#keys) | [Commands](#commands) | [FAQ](#faq) | [Issues](https://github.com/fromastwithlove/walle/issues)

```
 Sessions 4   Issues 7           │
                                  │ Claude Code
   my-app                         │
       2h  Fix login crash        │ > _
 ❯ ✻  now  Add dark mode          │
     ⑂ ABC-123  ✎2                │
   !     5m  Login screen         │
   other-repo                     │
   ●   1h  Refactor parser        │
                                  │
 ⎇ main  ↑1  ✎2                   │
 opus 5.5 high  42k ctx ↻1        │
──────────────────────────────────│
 enter open   n new               │
 t worktree   s shell             │
 x close      del delete          │
 / search     space mark          │
 tab issues   ? more              │
──────────────────────────────────│
 walle 14:03:27 │ cpu 17% mem 0.8G │ ✻ Add dark mode   ! Login screen   ● Refactor parser
```

`✻` Claude is working, `!` it needs your OK or an answer, `●` it's waiting for you. The status bar shows the same marks, so you see a `!` from any window. Below the list: the selected session's branch, git state, model, effort, context and cost.

## Why walle

- **Every Claude at a glance.** Start as many as you like; the marks tell you which one to look at next.
- **A worktree per ticket.** Each gets its own folder and branch, and one key removes the folder, its sessions and its Xcode caches. The branch goes only once its work is on `origin`.
- **Leaves your setup alone.** walle runs its own tmux server, so `~/.tmux.conf` and your tmux sessions aren't touched. Your Claude settings stay as they are: the Claudes walle starts get its hooks and status line through `claude --settings`, and that status line still runs yours.
- **Hard to lose work.** Deleted sessions go to the macOS Trash, so Finder can bring them back. Your Linear and GitHub issues are only read, never changed.
- **Nothing to install but walle.** Python 3.9+ (macOS's own `python3` is fine), no packages.

## Install

You need macOS 15 or newer, tmux 3.3 or newer, git, Python 3.9+ and Claude Code.

```sh
git clone https://github.com/fromastwithlove/walle.git ~/walle
mkdir -p ~/.local/bin
ln -s ~/walle/walle ~/.local/bin/walle    # any folder on your PATH
walle update                              # answer y to switch to the newest release
```

`walle update` moves it to each new release. To work on walle, answer no, stay on `main` and update with `git pull`.

To uninstall, run `walle uninstall`: it lists what walle left (the workspace, its cache, settings and state log, its git config, your Linear key, the link and the clone), asks, and removes it. Files go to the Trash. Your worktrees in `<repo>/.worktrees` and your Claude sessions are your work, so they stay.

## Quick start

1. `walle` in a repo opens the workspace. Run it again later to come back.
2. `t`, a ticket like `ABC-123` and `⏎`: walle finds or creates its branch, makes `<repo>/.worktrees/ABC-123`, and starts Claude there with a first message to read the ticket. `tab` in the form changes the branch or what it starts from. Or press `tab` in the list and `⏎` on one of your issues.
3. Start another one the same way, and go do something else. When a Claude needs you, its name shows `!` in the status bar.
4. `⇧→` to answer it, `⇧←` back to the list, `⏎` to open another session.
5. Once the worktree shows `merged`, or `done` for its issue, `⌫` on it removes it.

The Issues tab is optional: it lists your Linear cycle with a personal API key in the macOS keychain, and the open GitHub issues of the repos walle knows with git's credential for the repo, or `gh`. Without either it has nothing to show and asks for nothing. Setup in `walle help`; how tokens are kept in [SECURITY.md](SECURITY.md).

## Keys

| Key | |
| --- | --- |
| `⏎` | open the session; on a project or worktree, a new Claude there |
| `n` | a new Claude in that folder |
| `!` | the next session that needs you |
| `t` | a new worktree, with Claude in it |
| `s` | a shell in that folder |
| `⌫` | delete a session, or remove a worktree |
| `/` | search as you type |
| `tab` | sessions or issues |
| `?` | every key and mark |
| `⇧←` `⇧→` | switch between the list and Claude |
| `Ctrl-A [` | hide or show the list |
| `Ctrl-A k` | scroll back through Claude's output |
| `Ctrl-A d` | detach; everything keeps running |

The prefix is `Ctrl-A`, since Claude uses `Ctrl-B`.

## Commands

```sh
walle                          # open the workspace, or come back to it
walle new ABC-123 login page   # Claude in a new worktree of the repo you're in
walle clean ABC-123            # remove that worktree, its sessions and (Xcode) caches
walle list                     # all sessions (--json for scripts)
walle issues                   # your Linear cycle and GitHub issues
walle stop                     # end the workspace; sessions stay resumable
walle update                   # move to the newest release
walle uninstall                # remove walle and everything it left; your worktrees stay
walle help                     # the manual: every command, key and setting
```

Colours, the list's width, branch types and Claude's first message in a worktree are configurable, some per repo with `git config`; your own tmux settings go in `~/.config/walle/tmux.conf`. See `walle help`.

## FAQ

**I already use tmux.** walle runs its own server (`tmux -L walle`) and never reads `~/.tmux.conf`, so the two don't mix. Settings for walle's tmux go in `~/.config/walle/tmux.conf`.

**`Ctrl-A` is my shell's start of line.** `Ctrl-A Ctrl-A` sends it through. Or pick another prefix with `set -g prefix C-s` in `~/.config/walle/tmux.conf`; the hints follow it.

**Copying over SSH gives me old text.** Your terminal has to accept copies from programs, and Apple's Terminal reportedly doesn't. Running `ssh` inside a walle on your own Mac works in any terminal, with tmux 3.7 or newer there; more in `walle help`, under "Copying over SSH".

**Do I need worktrees, Linear or Xcode?** No. `n` starts Claude in any folder, the Issues tab shows only what you've set up, and the Xcode cleanup only happens in repos that have DerivedData.

**Something broke after a Claude Code update.** Problems in Claude Code that walle works around have the [upstream](https://github.com/fromastwithlove/walle/issues?q=is%3Aissue%20state%3Aopen%20label%3Aupstream) label; if yours isn't there, please open an issue.

## Similar tools

walle is for Claude Code on macOS, with your issues next to your sessions. If that's not you, these also run several agents in tmux, most with a git worktree each: [claude-squad](https://github.com/smtg-ai/claude-squad), [workmux](https://github.com/raine/workmux), [dmux](https://github.com/formkit/dmux) and [claude-tmux](https://github.com/nielsgroen/claude-tmux).

## Contributing

How to run this clone, the tests and a release: [CONTRIBUTING.md](CONTRIBUTING.md). Plans are [GitHub issues](https://github.com/fromastwithlove/walle/issues).

## License

[MIT](LICENSE)
