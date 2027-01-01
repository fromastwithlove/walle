# The rules load where they're needed, and an issue is written to be built without guessing

**Context**: In one audit on 1 January 2027, eleven bugs turned up, five of which could lose work or end the wrong process. Of the 35 bugs so far whose lines could be traced, 33 came with code from before 15 December, when walle got its steps for an issue (0004) and its review (0006). What did get through since shows a pattern: a fix for one way to do something left the others as they were. #75 made the list look again before it removes a worktree, and `walle clean` kept the bug (#115). #82 had the list attach to background sessions, and `walle resume` didn't (#120). `CLAUDE.md` had grown to 1,800 words that were loaded for every task, and the issues said when they're done, but rarely what must stay the same, which ways lead there, or what had been decided. Nine of them that looked ready were given to a new agent that had only them and the code: it found ten things it would have to guess, eight contradictions and nine ways that were missing, and two of those were bugs nobody had seen. After they were rewritten in the new form, a second one had 16 points instead of 28, most of them rare, and one led to another bug.

**Decision**:

- `CLAUDE.md` keeps what's always true, with short lists of what to do always, ask first and never do. Rules for a part of the code are in `.claude/rules/` and load with its files. The steps are two skills, `write-issue` and `work-on-issue`, and the review is an agent of its own, `reviewer`.
- An issue has fixed sections. New are "Stays the same", "Every way there", "Not part of this" and "Open". It's ready to build when a new agent that gets only the issue finds nothing to guess.
- New tests are run on the unchanged code first and have to fail for the issue's reason.
- Each bug also asks why nothing caught it, and changes one thing: a test, a check, or a rule, in that order.
- `tests/test_guidelines.py` checks what a program can: the length of `CLAUDE.md`, that rules match files that exist, and that decisions don't share a number.

**Why**: Anthropic asks for a `CLAUDE.md` under 200 lines, as Claude follows a longer one less, and for rules with paths and skills for the rest. OpenAI's Codex team tried one big file first and went to a short one that points to others; Stripe loads nearly all its rules by folder. "Stays the same" is from Kiro's bug specs, "Open" from GitHub's Spec Kit, and what an issue leaves out from Google's design docs. Google's BugFixAgent runs each new test on the unpatched code, as one that passes there proves nothing. Spotify's check of a change against its task stops about a quarter of them, mostly for doing more than was asked. Turned down:

- Only more rules: in two studies, files like `CLAUDE.md` didn't measurably raise how often agents solve a task, and in one they cost over 20% more. They help with conventions an agent can't see in the code, so that's all that goes in, and a check comes before a rule.
- An overview of the code for agents: one of the studies found those don't help.
- GitHub's issue forms: they're for the website, and walle's issues are made through the API.
- Spec Kit itself: a specification, a plan and a task list for each change are too much for issues of this size.
- More reviewers of the same kind: in Google's trial, a second one with the same checklist questioned under 5% of what the first let through.

**Consequences**: Writing an issue takes longer, and building one takes less thought. Rules with paths load only when a file is opened with the Read tool, so the steps name them too. A reviewer on the same model shares its blind spots; one from another company would see others, but not everyone has one. The steps don't reach the code from before them: that takes an audit of its own. This adds to 0004 and 0006, whose reasons still hold.
