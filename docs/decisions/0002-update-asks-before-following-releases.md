# walle update asks before a branch follows releases

**Context**: A fresh clone is on `main`, so installing needed a long `git tag` line to check out the newest release. `walle update` could make that switch, but a clone on `main` right after `git pull`, where someone works on walle, looks the same as a fresh one: no local changes, nothing that isn't on `origin`.

**Decision**: On a branch with no local changes and no commits that aren't on `origin`, `walle update` asks in the terminal whether to follow releases, and checks out the newest one on `y`. Without a terminal, with local work, or on `n`, it leaves the branch alone and says to use `git pull`, as before.

**Why**: Switching by itself would detach someone working on walle from their branch. A flag (`walle update --release`) was turned down: the install would need to name it, and the question explains the choice right where it's made, while a flag has to be known beforehand.

**Consequences**: Installing is clone, link, `walle update`. A script that runs `walle update` without a terminal never switches. Someone working on walle who runs `walle update` with nothing unpushed gets the question too, and answers no.
