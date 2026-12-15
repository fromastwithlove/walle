# Tests run on Linux, and on macOS before a release

**Context**: walle is for macOS, so every push ran its tests on two macOS runners. The tests take under a minute, but a push often waited 10 to 15 minutes for a macOS runner, and quick pushes queued behind each other.

**Decision**: Pushes and pull requests run the tests on `ubuntu-latest`, with the same two Pythons. A release runs them on `macos-latest` first, and its own job (git, Python and `gh` only) runs on Linux. A newer push or pull request commit cancels a test run of the same branch that hasn't finished.

**Why**: Linux runners start within seconds, and the tests use only Python and git, with tmux faked (the end-to-end script's test needs a real tmux and is skipped without one); the Linux job installs mandoc, which macOS has, so the manual is still checked on every push. Keeping macOS for every push, or one macOS job beside Linux, was turned down: the wait for that one job stays.

**Consequences**: A macOS-only break shows at the latest when a release runs, not on the push that caused it; the release then stops before tagging. Not every commit on `main` gets a run when pushes come quickly. It's a first step towards running walle on Linux (#44).
