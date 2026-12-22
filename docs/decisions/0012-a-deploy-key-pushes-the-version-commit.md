# A deploy key pushes the version commit

**Context**: A release starts by pushing its version commit to `main` (0007). `main` now has a ruleset that only takes pull requests with both `pytest` checks passed, so the workflow's own token can't push there any more (#56).

**Decision**: The version job pushes with a deploy key, and deploy keys are on the ruleset's bypass list. The key is the secret `RELEASE_KEY` of the environment `release`, which only allows `main`, and only the version job uses that environment. The order of 0007 stays; this replaces only its assumption that the workflow's token can push to `main`. The tag is still pushed with that token, as the ruleset covers only `main`.

**Why**: Releasing stays one button. A repository secret could be read by a workflow pushed to any branch, which would get past the ruleset; the environment gives the key only to runs on `main`, whose workflows came in through a pull request. Turned down:

- A GitHub App, which GitHub recommends over deploy keys: its private key is a secret to keep too, and it needs one more step to get a token.
- A pull request for the version commit: its checks only start after a click when the workflow's token opens it, and then someone waits and merges. 0007 turned down a release pull request for the same extra step.
- Tagging a version commit that never reaches `main`: `main` would keep saying the old version.

**Consequences**: The key doesn't expire, and whoever has it can push anything to `main`. The bypass covers every deploy key of the repo, so another one with write access would get past the ruleset too. The key, the environment and the bypass entry are repo settings, not in git; `CONTRIBUTING.md` has the steps. Without the secret, the job falls back to the workflow's token and the ruleset refuses the push. Unlike that token's pushes, the key's start workflows, so the version commit also gets the Linux tests.
