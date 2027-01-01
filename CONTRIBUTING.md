# Contributing

walle is plain Python (3.9+, no packages) with curses and its own tmux server.

```sh
./walle            # this clone's code
uv run pytest      # the tests, with a temporary HOME
sh scripts/e2e     # start, check and stop this clone's walle on a throwaway tmux server
python3 scripts/bench              # is this clone faster or slower than main? about 3 minutes
python3 scripts/bench v0.3.0 v0.4.0   # the same for any two versions, branches or commits
```

- Docs change with the code: `src/walle/data/walle.1` (shown by `walle help`) is the full reference, checked with `mandoc -T lint`; `README.md` stays short.
- Examples in code, tests and docs are made up (`APP-123`, `Fix login crash`, `my-app`), never taken from a real tracker or repo.
- With Claude Code, the rules and steps come from `CLAUDE.md` and `.claude/` ([why](docs/decisions/0025-rules-load-where-they-are-needed.md), [corrected](docs/decisions/0026-what-0025-got-wrong.md)); without it, `.claude/skills/` is worth reading too: what an issue needs, and the steps to build one.
- Plans are [GitHub issues](https://github.com/fromastwithlove/walle/issues): enhancements, bugs, and [upstream](https://github.com/fromastwithlove/walle/issues?q=is%3Aissue%20state%3Aopen%20label%3Aupstream) ones for Claude Code problems walle works around. The next release's milestone comes first, then `Later`.

A release: run the Release workflow in the Actions tab and pick patch, minor or major. It commits the version to `main` first, then tests and tags that commit, so pushing to `main` meanwhile is fine. When its tests fail, fix them and run it again: it releases the same version.

Beside the tests it runs `scripts/bench` against the release before and puts the table in the notes. A slower result or a benchmark that fails only leaves a warning on the run's page; without a table the notes have no Speed section.

`main` only takes pull requests, so the workflow pushes its version commit with a deploy key ([why](docs/decisions/0012-a-deploy-key-pushes-the-version-commit.md)). To set it up, or to replace the key:

1. Make a key pair without a passphrase, outside the clone so it can't be committed: `ssh-keygen -t ed25519 -N "" -C "walle release" -f "$(mktemp -d)/release_key"`. It prints where the files are.
2. Settings → Deploy keys: add `release_key.pub` with "Allow write access".
3. Settings → Environments: make `release`, or open it if a run already made it. Limit its deployment branches to `main` first, then add `release_key` as its secret `RELEASE_KEY`.
4. Settings → Rules → Rulesets → `main`: add "Deploy keys" to the bypass list, set to always allow.
5. Delete both files, and the old deploy key if there was one.
