# Contributing

walle is plain Python (3.9+, no packages) with curses and its own tmux server.

```sh
./walle            # this clone's code
uv run pytest      # the tests, with a temporary HOME
sh scripts/e2e     # start, check and stop this clone's walle on a throwaway tmux server
```

- Docs change with the code: `src/walle/data/walle.1` (shown by `walle help`) is the full reference, checked with `mandoc -T lint`; `README.md` stays short.
- Examples in code, tests and docs are made up (`APP-123`, `Fix login crash`, `my-app`), never taken from a real tracker or repo.
- Plans are [GitHub issues](https://github.com/fromastwithlove/walle/issues): enhancements, bugs, and [upstream](https://github.com/fromastwithlove/walle/issues?q=is%3Aissue%20state%3Aopen%20label%3Aupstream) ones for Claude Code problems walle works around. The next release's milestone comes first, then `Later`.

A release: run the Release workflow in the Actions tab and pick patch, minor or major. It commits the version to `main` first, then tests and tags that commit, so pushing to `main` meanwhile is fine. When its tests fail, fix them and run it again: it releases the same version.
