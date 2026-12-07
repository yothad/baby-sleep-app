---
description: Weekly release — tidy dev through small reviewed PRs, bump the version, open the release PR (dev → main) for Yotam.
---

Run the `release` agent (`.claude/agents/release.md`) for the Baby Sleep Log app, following `docs/DEVELOPMENT.md` §3 (Releases).

- **Weekly:** every Monday morning as a scheduled task, after the nightly cycle. **On demand:** whenever Yotam says "release".
- If Yotam asks for a quick release ("release now, no tidy-up"), skip Phase 1 and do Phase 2 only.
- Phase 1 PRs follow the normal loop: `qa` re-test, `reviewer` review, merged into `dev` by the rule in DEVELOPMENT.md §4, or left for Yotam when they have "Needs your OK". At most 5 per week.
- End with the agent's report: the release PR and its "after merging" steps, the tidy-up PRs, coverage before → after, security findings, branches deleted, issues filed for next week.

Never merge into `main`, never push directly to `dev` or `main`, never touch production. The release PR is merged by Yotam, with **"Create a merge commit"**.
