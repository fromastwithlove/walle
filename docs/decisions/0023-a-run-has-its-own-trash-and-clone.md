# An end-to-end run has its own Trash and its own clone

**Context**: Deleting a session in an end-to-end run moved its made-up transcript to your own Trash, a limit 0021 names: `/usr/bin/trash` goes by neither HOME nor PATH (#105). `walle uninstall` was worse off: in a run it still meant the clone the script is in, and every `walle` on your PATH that links to it.

**Decision**: `WALLE_TRASH` sets the command that moves files to the Trash, `/usr/bin/trash` by default; `to_trash` in `sessions.py` is the one place that runs it. A run sets it to a stand-in that moves them to a folder in the run, and refuses what's outside the run. walle runs there from a copy of this clone, and `sh scripts/e2e walle ARGS` runs its commands. This lifts that limit of 0021.

**Why**: nnn has the same setting, `NNN_TRASH`. Looking `trash` up in PATH was turned down: another `trash` installed there may not use Finder's, and walle promises Finder can bring sessions back. So was moving files to `~/.Trash` ourselves, which loses Finder's Put Back. A stand-in alone was turned down too: `stop` deletes the run's folder, so an uninstall there would have lost the real clone for good. A copy, unlike a new clone, has the changes you haven't committed.

**Consequences**: Every way to delete can be checked in a run, `walle uninstall` included, and none reaches your files, your clone or your global git config. `walle update` there can't move your clone either, but has no release to go to. An edit to walle shows in a run only after another `start`. In a run `walle --version` gives the package's version, as the copy has no tags. Another Trash for Linux (#44) has one place to go.
