# 0016: The name "Gili" stays in code examples and tests for now

- **Date:** 2026-12-15 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted (until the repo is private again)
- **Came from:** the 15 Dec docs review (PR #268)

## Context
Rule 4 says no real family data in tests, logs, issues or docs. The repo is public until next month, and the first name "Gili" appears in a few code examples, comments and tests (`cli.py`, `routers/sleep.py`, `tuning.py`, `tests/test_cli.py`). It is also in the git history.

## Options
1. **Replace it with a made-up name now.** Good: follows rule 4. Bad: the history still has it.
2. **Leave it for now.** Good: no churn; the repo goes private next month. Bad: a first name stays public until then.

## Decision
Option 2. Agents don't replace or report these existing mentions. Rule 4 still holds for everything new: never add the name, or any other real family detail, anywhere.

## When to revisit
If the repo stays public, or before Google Play (Milestone 4).
