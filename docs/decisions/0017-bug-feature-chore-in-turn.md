# 0017: Bug, feature and chore in turn, inside the highest priority

- **Date:** 2026-12-15 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted (supersedes [0004](0004-alternate-bug-and-feature.md))
- **Came from:** "do agents do chores too?" after #278

## Context
Decision 0004 alternated bugs and features. Chores (docs, refactors, tests, CI, analysis: about a third of Milestone 1) were neither, so the rules didn't say when the loop takes one; in practice they waited for the weekly release agent. It also didn't say whether priority or the alternation comes first.

## Options
1. **Keep bug/feature; chores only through the release agent.** Good: features keep moving. Bad: chores Yotam prioritised (even a P1) wait for Monday, at most 5 a week.
2. **Bug → feature → chore in turn, inside the highest priority that has work.** Good: every kind moves; a P1 always comes before a P2. Bad: features move a bit slower.
3. **One queue by priority only, no rotation.** Good: simple. Bad: one kind can crowd out the others.

## Decision
Option 2. A chore is any issue not labelled `bug` or `feature`. Priority first; inside a priority, bug → feature → chore, starting with a bug, skipping a kind with nothing left. The release agent's weekly tidy-up still runs as before.

## Consequences
- DEVELOPMENT.md §4 "What gets worked on, in order", `.claude/commands/agent-cycle.md` step 5.1 and BACKLOG.md follow this.
- No new label: `bug` and `feature` exist; everything else is a chore.

## When to revisit
If features stop moving because bugs and chores keep filling the turns.
