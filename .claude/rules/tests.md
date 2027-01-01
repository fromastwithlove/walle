---
paths:
  - "tests/**"
---

# Tests

- A test for changed behaviour has to fail without the change. Run the new tests before you build, and look at why each one fails: a wrong name or a missing import proves nothing.
- A test for what stays the same has to pass before and after.
- One test for each row under "Done when", and one for each point under "Stays the same" that no test covers yet.
- Test what happens in between, not only before and after: a session that starts while walle asks, a folder that goes while it reads, an answer that comes late. Hold the slow part back with an event, never with `sleep`.
- Test every way in that the issue lists: the key, the command, the popup, in tmux and outside it.
- No timing limits, as they fail on a busy machine: test the cause, such as how many processes a scan starts or that the cache is used.
- Never change what an old test expects to get it through, unless the issue says that this behaviour changes.
- A test that fails now and then shows a real race until you've shown that it doesn't (both in #112 were real).
- A test that something keeps away from your keychain, browser or Terminal needs a stand-in in their place too: on the unchanged code it would reach the real ones.
- Made-up data only, and a temporary HOME (`conftest.py` sets it). Real git in a temporary repo beats a stand-in for git.
