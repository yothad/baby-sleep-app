---
description: Run one Track A cycle (QA → developer → QA re-test → reviewer) and report.
---

Run one development cycle for the Baby Sleep Log app, following `docs/DEVELOPMENT.md` §4.

1. **Status check:**
   - List open issues labelled `track:app`, open PRs labelled `agent`, and dilemmas whose **Decision** was filled in since the last cycle.
   - If 2 agent PRs are already waiting for Yotam, do only steps 2 and 6.
2. **QA pass:** use the `qa` agent to test the areas most at risk: what changed since the last cycle, then the items in its checklist. It files new bugs as issues.
3. **Pick one task:** the highest priority (S1 → S2 → next BACKLOG feature → S3/S4) that isn't labelled `needs-decision`. Prefer tasks whose dilemma was just decided.
4. **Build:** use the `developer` agent on that issue. It opens a draft PR.
5. **Verify and review:**
   - Use the `qa` agent to re-test the PR.
   - Then use the `reviewer` agent.
   - If changes are requested, back to the developer (max 2 rounds).
   - When approved: mark the PR **ready for review** and label it `ready-for-yotam`.
6. **Report:** end with a short summary for Yotam:
   - bugs found (with severity);
   - the PR ready to merge (link + one line on what to try after merging);
   - new dilemmas needing a decision (one line each);
   - anything blocked;
   - **chatbot:** "OK", or what broke in the chatbot check;
   - **free-tier watch:** any service near its limit (Supabase, Render, Groq, Gemini, GitHub Actions; see DEVELOPMENT.md rule 8). Say "all fine" if none.

If Claude's usage limit runs out mid-cycle, stop, leave a progress note on the PR or issue, and resume from it after the reset.

Never merge, never push to `main`, never touch production.
