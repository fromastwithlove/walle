# What 0025 got wrong, and its sources

**Context**: On 2 January 2027 another model audited the changes of 0025, and its findings were checked in the code, the history and the sources. The decision holds, but parts of its reasons don't, and it links none of its sources.

**Decision**: These replace what 0025 says:

- **New tests**: only a test for changed behaviour has to fail on the unchanged code. One for "Stays the same" has to pass before and after. The same goes for the source of the rule: [Google's BugFixAgent](https://cloud.google.com/blog/topics/systems/bugfixagent-uses-gemini-to-automate-patch-remediation-at-scale) runs only its new regression test on the unpatched code.
- **When rules load**: [not only with the Read tool](https://code.claude.com/docs/en/memory#path-specific-rules), but also with Write and Edit, and when a shell command such as `cat` or `head` reads one matching file. They don't when a command such as `sed -i` changes one, so the steps go on naming them.
- **Where the bugs came from**: 34 of the 35 traced bugs are older than the steps, not 33. #120 didn't come with #82: `walle resume` and the list already differed on 3 December (`e7f1698`). #82 only missed it.
- **What the numbers show**: older code has had more time to show its bugs, so 34 of 35 isn't a rate. And 28 → 16 points are two readers' lists for nine issues, not a measured drop in bugs.
- **The review**: the reviewer gets the issue without its plan, and everything since the branch left `main`. An issue in the new form has the plan in it, which 0006 wanted to keep from the reviewer.
- **The check of the guides**: `tests/test_guidelines.py` also has a list of the files that have to be there. It passed with `deleting.md` or `work-on-issue` missing.

**Why**: The sources, with what each one does and doesn't say:

- [Anthropic](https://code.claude.com/docs/en/memory) asks for under 200 lines per `CLAUDE.md`. [OpenAI](https://openai.com/index/harness-engineering/) says that one big file failed, and has a short one of about 100 lines that points to others. [Stripe](https://stripe.dev/blog/minions-stripes-one-shot-end-to-end-coding-agents-part-2) gives its agents almost only rules for a folder or a file pattern.
- "Stays the same" is from [Kiro](https://kiro.dev/docs/specs/bugfix-specs/), "Not part of this" from [Google's design docs](https://www.industrialempathy.com/posts/design-docs-at-google/), and "Open" from the questions that [Spec Kit](https://github.com/github/spec-kit/blob/main/templates/spec-template.md) marks in its text.
- Two studies found no clear gain in solved tasks from files like `CLAUDE.md`: [one with four agents](https://arxiv.org/html/2602.11988v3) and [one with two](https://arxiv.org/abs/2607.27250). In the first, generated files cost 20% and 23% more, and ones written by developers at most 19%. Neither tried steps or rules like walle's.
- [Spotify's check](https://engineering.atspotify.com/2025/12/feedback-loops-background-coding-agents-part-3) stops about a quarter of the sessions, and doing more than was asked is the most common reason, not necessarily most of them.
- In [Google's trial](https://cloud.google.com/blog/topics/developers-practitioners/designing-better-loops-how-to-build-reliable-guardrails-for-multi-agent-coding), the second reviewer looked at what the first had approved. It says little about two that don't know of each other.

**Consequences**: Whether the steps let fewer bugs through isn't known yet. That takes counting the bugs that came with new changes over some months.
