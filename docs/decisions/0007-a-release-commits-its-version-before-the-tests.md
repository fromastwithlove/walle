# A release commits its version before the tests

**Context**: A release ran its macOS tests first, which can wait 10 to 15 minutes for a runner, then pushed the version commit and its tag to `main` together. That push failed when anything else reached `main` in the meantime, so a push during the wait cost the whole release (#50).

**Decision**: A Linux job commits the version to `main` first and passes that commit on. The macOS tests run on exactly that commit, and the release job tags it and creates the GitHub release. This changes the order in 0005, where the tests came first. When the tests fail, `main` keeps the version commit without a tag, and the next run releases that version, with the fixes since, whatever part it was given.

**Why**: The tag still goes only on a tested commit, and the commit is already on `main`, so nothing waits on `main` staying still. semantic-release also commits the version before tagging. A release pull request merged by hand, as release-please does, was turned down: one more step for each release. So was rebasing the version commit onto a `main` that moved: the tag would then be on a commit that wasn't tested.

**Consequences**: A failed release leaves `main` saying a version that has no release yet, until the next run releases it. `walle update` follows tags, so nobody gets that commit as a release. The version job's own push can still fail if `main` moves in its few seconds; running it again is enough.
