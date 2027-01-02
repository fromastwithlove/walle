# Known limits

Rare cases that walle gets wrong, and that are left as they are. They don't need an issue. Someone who runs into one in ordinary use should open one: then it isn't rare.

What gets fixed is what loses work or does the wrong thing in ordinary use. What's here takes an unusual git state or two things within the same moment, and guarding against each one would cost more code than it's worth.

- **A bisect in a worktree without a branch.** `walle clean` and `⌫` go by the commit the worktree is on, so commits that only the bisect still knows are lost with it. End it first with `git bisect reset` (#139).
- **Something opened while `walle stop` or `walle uninstall` asks.** It ends with the rest.
- **A `walle.*` git setting added, or walle's link replaced by a file, while `walle uninstall` asks.** It's removed too.
- **Two clones with the same folder name.** They share the DerivedData folder name of older walle versions, so cleaning a worktree in one can remove the other's build. Xcode builds it again.
