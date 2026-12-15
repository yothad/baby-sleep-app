# 0002: Agents plan and build; questions go under "Needs your OK"

- **Date:** 2026-12-05 · **Decided by:** Yotam
- **Track:** process
- **Status:** accepted
- **Came from:** setting up the agent loop (DEVELOPMENT.md §2, §5)

## Context
Many tasks touch something Yotam should approve: the database, access, deploy/CI, deleting data, settings and outside services, or an unclear requirement. Stopping to ask before building leaves tasks idle for a day per question, because Yotam answers after the nightly cycle.

## Options
1. **Ask first, build after the answer.** Good: nothing built in vain. Bad: a day's wait per question; few PRs per cycle.
2. **Choose the recommended option, build it, and write the plan and questions in the PR.** Good: work keeps moving, and Yotam answers with the code in front of him. Bad: sometimes a PR is changed after his answer.

## Decision
Option 2. The developer writes the plan **and** the code in one draft PR. At the top, "Needs your OK" lists the flagged areas, the plan and every question with the option chosen and why; the PR gets `needs-decision`. Yotam answers after the cycle, and the PR is changed on his command. A separate question issue is used only when there's no PR to put the question in (DEVELOPMENT.md §5).

## Consequences
- Issues written before 5 Dec that say "ask before building" now mean "plan and build, with the plan in the PR".
- Such PRs wait for Yotam (at most 2 at a time, [0003](0003-agents-merge-into-dev.md)).
- Agents never change settings in outside services themselves; the PR says what Yotam should set where.
- Large features are the exception: they get an approved PRD first ([prd/](../prd/README.md), 15 Dec).

## When to revisit
If many PRs are rebuilt after Yotam's answers, or questions pile up unanswered.
