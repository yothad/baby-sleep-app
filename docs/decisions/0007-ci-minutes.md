# 0007: Keep the rules that save GitHub Actions minutes

- **Date:** 2026-12-15 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** the 15 Dec review of the agent cycle (PR #268)

## Context
A private repo gets 2,000 free GitHub Actions minutes a month, and paying for more breaks the "no money" rule. So the loop saves minutes: draft PRs run no CI, a branch is brought up to date with `dev` only once (right before it's marked ready), a push to `dev` runs only the smoke tests, and the full suite runs in the agents' own sessions on local Postgres (DEVELOPMENT.md §4, "When the tests run"). The repo became public on 14 Dec, and public repos get standard runners free, which raised the question of dropping these rules.

## Options
1. **Drop the rules while the repo is public:** CI on every push. Good: simpler, catches more. Bad: the repo goes back to private in January 2027, so the rules would come back a few weeks later: two flagged CI changes for nothing.
2. **Keep the rules.** Good: nothing to change now or later. Bad: slightly less CI than possible for a few weeks.

## Decision
Option 2: keep the minute-saving rules as they are.

## Consequences
DEVELOPMENT.md §4 stays as it is. When the repo is private again, check the Actions usage page after the first week.

## When to revisit
If the repo stays public for good, or the minutes run out in a month.
