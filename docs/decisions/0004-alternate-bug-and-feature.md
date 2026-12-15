# 0004: The loop alternates a bug and a feature

- **Date:** 2026-12-05 · **Decided by:** Yotam
- **Track:** process
- **Status:** superseded by [0017](0017-bug-feature-chore-in-turn.md) (15 Dec 2026: chores take a turn too)
- **Came from:** the first priorities session (DEVELOPMENT.md §4, "What gets worked on")

## Context
With bugs always first, features would wait behind a long tail of small bugs; with features first, bugs would pile up.

## Options
1. **Bugs before features.** Good: a stable app. Bad: features stall.
2. **Strict priority across both.** Good: simple. Bad: depends on every label being exactly right.
3. **Alternate: after a bug, the top feature; after a feature, the top bug.** Good: both move every cycle. Bad: a P2 bug can wait behind a P1 feature for one turn.

## Decision
Option 3, starting with a bug. "Do first" items in BACKLOG.md come before everything, and an S1 without a priority label is built immediately. If one kind has nothing triaged, take the other.

## Consequences
The agent-cycle command (step 5.1) and DEVELOPMENT.md §4 follow this order. From 15 Dec, priorities also follow the roadmap milestones ([ROADMAP](../product/ROADMAP.md)).

## When to revisit
If one kind keeps running empty, or a milestone needs mostly one kind of work.
