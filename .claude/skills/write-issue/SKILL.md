---
name: write-issue
description: Write a walle issue, or make one ready to build, so that a new session can build it without guessing. Use before creating or editing any GitHub issue for walle, and when an issue has something open.
---

# Writing an issue

The session that builds it knows only the issue and the repo. What isn't there, it guesses. So the thinking goes in here, and building needs no choice that changes what walle does.

One issue is one outcome that can be released and reverted alone. Refactoring and a change in behaviour are two issues.

## Before you write

1. Look for an issue that has it already, open or closed.
2. Reproduce a bug with made-up data: real git in a temporary repo, or `sh scripts/e2e start --seed`. For a feature, look at what walle does there today.
3. Find every way there. Search for the callers of each function involved, then go through them: the list (each tab, in tmux and outside), the commands with their flags, the popup, the hooks, `walle update` and `uninstall`.
4. Read `docs/decisions/` and the manual for what walle promises today, and the rules in `.claude/rules/` for the files it touches. Where the issue changes one of these, it says so.
5. Settle what's open. What the code or the docs of Claude Code, tmux or git answer, look up. What's a matter of taste or changes what people see, ask the user, one question at a time and with your suggestion.

## The text

The title is a plain sentence about the outcome, without a prefix, as walle names the worktree after it. The sections, in this order; leave out one that has nothing to say, except **Done when**, **Stays the same** and **Open**:

```markdown
What happens, to whom, and why it matters, in two or three sentences.

## Reproduce
The steps and what was seen, on which commit. Say so if it's only from reading the code.

## Done when
| When | Then |
| --- | --- |
| a session starts in the worktree while `walle clean` asks | it says so and removes nothing |

## Stays the same
- What works today next to it and must go on working.

## Every way there
- `walle clean NAME`, with and without `--yes`: has the bug
- `⌫` in the list: checks again already

## Not part of this
- What a reader could expect here, and the issue that has it.

## Plan
- What comes before it, and where the change goes.
- What was decided, and what was turned down and why.
- Docs, a decision record or not, and what to measure.

## Open
Nothing.
```

- Each row of **Done when** becomes a test: something you do or that happens, and what you then see. "Handles errors well" isn't one. What walle says is there word for word. Include what can go wrong: nothing there, more than one, names that clash, no network, a command that fails, something that changes while walle asks.
- In **Plan**, describe the result and the limits, not each line of code. Mark what was tried and what's only an idea.
- What an AI found out goes under a heading with `[AI]`.
- Say how it works for someone with another setup (see `CLAUDE.md`).
- No private data: check the whole text before you send it.

## Is it ready?

Have someone try who doesn't know what you meant. Give a new agent (read-only, such as `Plan`) only the issue and the repo, tell it that nobody will answer questions, and ask for four lists, without filler:

1. **Guess**: what it would decide itself where two builders would do visibly different things.
2. **Conflict**: where the issue contradicts the code, the manual, a decision, another issue or itself, with `file:line`.
3. **Missed way**: another way to the same behaviour that would keep the bug, with `file:line`.
4. **No test**: a row that nothing could decide.

Check each point in the code, and settle the real ones in the issue. It's ready when nothing is left under **Open** and what a new agent finds is rare and does no harm: that goes under **Not part of this**. Two rounds are enough, as a new reader always finds something. Small issues need this too: nine that looked finished had ten guesses and nine missed ways, two of them bugs of their own.
