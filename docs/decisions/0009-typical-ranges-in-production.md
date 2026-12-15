# 0009: Show the typical ranges for age in production, as they are

- **Date:** 2026-12-10 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted (values validated in #215)
- **Came from:** the trends screen, PR #210 (#33) (DEVELOPMENT.md §2, `tuning.TYPICAL_RANGES_IN_PRODUCTION`)

## Context
The trends screen can shade the typical range of sleep for the baby's age. The values come from `planning/data/age_bands.json`, which belongs to the chatbot track, and every band was still marked `needs_review`.

## Options
1. **Hide them in production until the values are reviewed.** Good: no unreviewed numbers in front of parents. Bad: the screen ships without its most useful context.
2. **Show them in production now, as the file has them, with an off switch.** Good: parents see context now. Bad: unreviewed values are visible.

## Decision
Option 2. Production shows the bands as they are in the file, whatever their `needs_review` flag; `tuning.TYPICAL_RANGES_IN_PRODUCTION` turns them off. Validating the values is tracked in #215.

## Consequences
- A chatbot PR that changes `age_bands.json` changes what parents see, so it must run the app tests and say so (DEVELOPMENT.md §2, "Chatbot data read by the app").
- Agents only read the file.

## When to revisit
When #215 reports on the values, or if a parent or consultant questions a range.
