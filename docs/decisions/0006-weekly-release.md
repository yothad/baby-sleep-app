# 0006: A weekly release agent; Yotam merges the release with a merge commit

- **Date:** 2026-12-06 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** setup task S0.17 in BACKLOG.md (DEVELOPMENT.md §3 "Releases", `.claude/agents/release.md`)

## Context
`dev` collects many small agent PRs. Without a routine, leftover review suggestions, stale docs and dead code build up, and releases to production happen irregularly.

## Options
1. **Release by hand, whenever.** Good: no extra process. Bad: tidy-up never happens; releases are large and rare.
2. **A release agent every Monday (and on demand): tidy `dev` in small reviewed PRs, bump the version, open the release PR.** Good: a steady rhythm, clean `dev`, release notes written for Yotam. Bad: up to 5 extra PRs a week.

## Decision
Option 2. Phase 1 tidies `dev` (at most 5 behaviour-preserving PRs a week, each through QA and the reviewer); phase 2 opens the release PR from `dev` into `main` with notes. Versions follow semantic versioning (minor if any feature). **Yotam merges the release PR with "Create a merge commit", never squash**: squashing would make `dev` and `main` look different to git, and every later release would conflict. The merge commit is tagged `vX.Y.Z`.

## Consequences
- A post-release check reads production health once after each release (read-only) and reports it in the next cycle.
- Suggestions not applied are listed in the release PR and kept in [NOT_APPLIED.md](../NOT_APPLIED.md).
- From January 2027 the release PR reminds Yotam to back up production first ([0011](0011-backups-by-hand.md)).

## When to revisit
If the tidy-up PRs become noise, or releases need to be more or less frequent.
