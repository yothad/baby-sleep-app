# 0011: No automatic backups; Yotam backs up production by hand before each release

- **Date:** 2026-12-14 and 2026-12-15 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** PR #251 (docs/SETUP.md §4)

## Context
Production was backed up nightly by a GitHub Actions workflow that uploaded artifacts. The repo became public on 14 Dec, and anyone can download a public repo's Actions artifacts. Supabase's free plan keeps no backups of its own, and a separate private repo for backups had no Actions minutes left that month.

## Options
1. **Keep an automatic backup somewhere else** (another repo or service). Bad: minutes or money, and secrets in one more place.
2. **Back up by hand on Yotam's PC before each release.** Good: free, the data never leaves his PC, encrypted. Bad: relies on Yotam; no backup between releases.

## Decision
Option 2. The backup workflow was removed. Before merging each release PR, from January 2027, Yotam runs the two command blocks in `docs/SETUP.md` §4: `pg_dump` in Docker, encrypted with `gpg` (AES-256), the plain file deleted, the newest 5 kept, on his PC only.

## Consequences
- The release agent puts the reminder and the commands in every release PR and report from January 2027 ([0006](0006-weekly-release.md)).
- Deleted accounts' data stays in the newest 5 backups until they roll past it ([PRD 0001](../prd/0001-39-account-deletion.md), Q7).
- Data written between releases has no backup.

## When to revisit
When real families depend on the app daily (Milestone 1), or the repo is private again and an automatic backup is possible without exposing it.
