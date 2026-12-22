# Milestones have headings, and the later ones start folded

**Context**: The Issues tab listed a GitHub repo's issues in the order of their milestones, but nothing showed where one ended and the next began (#51). With a heading each, a long milestone pushes the next headings off the screen, so the plan still can't be seen at a glance.

**Decision**: Each open milestone gets a heading under its repo, with its due date and GitHub's own counts. `⏎` folds or unfolds it, and so do `←` and `→`. The repo's first milestone and "No milestone" start unfolded, the others folded; what you change is kept in memory until the list restarts. Folding never hides that something needs you: a search looks into folds, the tab's count includes them, a folded heading shows `!`, and `!` unfolds the milestone of the issue it selects. The milestone of the selected issue also stays unfolded when a fetch puts another one first.

**Why**: Which milestone is first comes from the order the tab already has, so this works for any naming. "No milestone" starts unfolded because a new issue nobody has planned yet lands there. `⏎` on a parent and the arrows are what tree views do (the W3C's pattern, lazygit). Turned down:

- Everything unfolded at the start: the later headings are off the screen in a repo with many issues.
- Saving the folds to a file: the next milestone comes first, and so unfolds, once the one before it is closed; saved folds would go stale.
- Counting only issues, which GraphQL can do: the heading would disagree with the milestone's page on GitHub, which `b` opens.
- Dropping `⚑ 1.2` from the details line: in a long milestone the heading is out of sight.
- `!` treating an issue in a fold like one hidden by a search (0008): you typed the search, but the fold may be walle's default.

**Consequences**: The counts include pull requests and, in a repo that isn't yours, issues assigned to others, so they can be higher than the rows below. The rows for Linear stay as they were, by cycle.
