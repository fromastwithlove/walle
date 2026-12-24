# The new-worktree form is one screen, and no key waits for git

**Context**: The form went through three steps, name, type and branch, each with its own `⏎` (#19). The base couldn't be changed, and a typed `GH-12` didn't get the issue's title. Each key in the name also ran up to 3 git processes on the key loop: 127 ms a key in a repo with 5,300 branches (median of 30, macOS).

**Decision**: Name, type, branch and base are on one screen. `tab` goes between them, `⏎` creates from any of them, and what isn't edited follows the name. The type is a `tab` stop of its own, drawn as the branch's prefix, with all types below it. A ticket on its own takes its issue's title from the issues cache; a GitHub issue that isn't there is asked for once, after a pause in typing. The branches are read in one go in the background, at the start and after the fetch, and each key only filters them in memory.

**Why**: `⏎` from any field is what forms do (HTML's implicit submission), and one `tab` stop with arrows inside is how a group of choices works (the W3C's radio group). Turned down:

- `←` `→` changing the type while the cursor is in the branch: they're needed to edit it.
- Running the lookups in a thread on each key: the same work many times over, and answers that come out of order.
- Waiting for the title on `⏎`: a slow network would hold up something that works without it.
- A list of branches that has to be picked from for the base: tags and commits are fine too.

**Consequences**: `⏎` still waits for the fetch, so a branch that `origin` already has isn't made twice; `esc` stops the wait. A folder that exists now opens on the first `⏎`, as `walle new` does. The branches are as old as the form's fetch: one made elsewhere while it's open is only noticed by git.
