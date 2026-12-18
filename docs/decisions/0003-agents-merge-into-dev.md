# 0003: Agents merge their own PRs into `dev` when nothing needs Yotam

- **Date:** 2026-12-05 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** setting up the agent loop (DEVELOPMENT.md §1 rule 2, §4 Limits)

## Context
Every agent PR waited for Yotam to merge it, although most were small and already re-tested by QA and approved by the reviewer. `dev` only deploys to the staging app; nothing reaches families without a release that Yotam merges.

## Options
1. **Yotam merges every PR.** Good: he sees every change. Bad: he becomes the bottleneck; PRs go stale and conflict.
2. **The loop squash-merges into `dev` when every gate passes; Yotam merges releases into `main`.** Good: steady flow, and Yotam still approves everything that reaches production. Bad: he sees changes after they're on staging.

## Decision
Option 2. The loop squash-merges its own PR into `dev` only when QA passed, the reviewer approved, CI is green on a branch up to date with `dev`, the chatbot check passes, and there's no "Needs your OK". Anything with "Needs your OK" or `review-unresolved` waits for Yotam, and **at most 2 such PRs may wait** at a time. Agents never push to `dev` or `main`, never merge into `main`, never deploy.

## Consequences
- The cycle report lists every merged PR with short notes, so Yotam reviews after the fact.
- The release PR ([0006](0006-weekly-release.md)) is where Yotam approves what reaches production.
- The 2-PR limit keeps his queue small; the loop keeps building tasks that don't need him.

## When to revisit
If something merged by the loop breaks staging more than rarely, or once real families depend on staging.
