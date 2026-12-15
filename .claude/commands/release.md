---
description: Weekly release — tidy dev through small reviewed PRs, bump the version, open the release PR (dev → main) for Yotam.
---

Run the `release` agent (`.claude/agents/release.md`) for the Baby Sleep Log app, following `docs/DEVELOPMENT.md` §3 (Releases).

- **Weekly:** every Monday morning as a scheduled task, after the nightly cycle. **On demand:** whenever Yotam says "release".
- If Yotam asks for a quick release ("release now, no tidy-up"), skip Phase 1 and do Phase 2 only.
- Phase 1 PRs (at most 5 per week) follow the normal loop: `qa` re-test, `reviewer` review, merged into `dev` by DEVELOPMENT.md §1 rule 2.
- End with the agent's report: the release PR and its "after merging" steps, the tidy-up PRs, coverage before → after, security findings, branches deleted, issues filed for next week.

The agent's limits apply (never merge into `main`, never push directly to `dev` or `main`, never touch production). Yotam merges the release PR with **"Create a merge commit"**.
