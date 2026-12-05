---
description: Run a Track A cycle (QA → developer → QA re-test → reviewer), keep going while there's room, then report.
---

Run the development loop for the Baby Sleep Log app, following `docs/DEVELOPMENT.md` §4.

0. **Fresh stats:** set up the working database (migrations, synthetic data) and run `uv run baby-sleep recompute-stats`. Every agent does this before testing.
1. **Status check:**
   - Open PRs labelled `agent` (how many are waiting for Yotam; any comments from him to answer).
   - Question issues (`needs-decision`) Yotam answered since the last cycle.
   - Triaged issues (`P1`/`P2`/`P3`, not `needs-triage`, not `needs-decision`), and any open **S1**.
2. **QA pass:** use the `qa` agent on what changed since the last cycle, then its checklist, including the chatbot check (DEVELOPMENT.md §2). It files new issues as `needs-triage`.
3. **Review Yotam's chatbot PRs:** any open PR labelled `track:chatbot` or on a `*/chat-*` branch, without a review of its latest commit gets `qa` then `reviewer` (comments only; see their Track B sections). Doesn't count toward the 2-PR limit.
4. **Update waiting PRs:** answer Yotam's comments, rebase on `dev` if behind, rerun checks.
5. **Build, while fewer than 2 agent PRs are waiting:**
   1. Pick the next task: an S1 without a priority label first. Otherwise keep the waiting PRs as **one bug + one feature**: if a bug PR is already waiting (or was just built), take the top triaged feature; if a feature PR is, take the top triaged bug; if none is waiting, take the top bug. Within each kind, P1 → P2 → P3, in the order of the work queue in `docs/BACKLOG.md`, skipping items whose dependency isn't merged yet; just-answered questions first. If one kind has nothing triaged, take the other kind. Never `needs-triage` or `needs-decision`.
   2. Flagged areas (DEVELOPMENT.md §2) and open questions don't stop the build: the developer plans **and** codes, writing the plan and questions under "Needs your OK" in the PR (label `needs-decision`).
   3. `developer` builds it and opens a draft PR (label `agent`).
   4. `qa` re-tests the PR, then `reviewer` reviews it. Changes requested → back to the developer, up to 3 rounds.
   5. Approved → mark the PR ready for review, label `ready-for-yotam`. Not approved after round 3 → label `review-unresolved` and `ready-for-yotam`, open points at the top of the PR.
   6. Repeat from 5.1.
6. **When 2 PRs are waiting or nothing triaged is left:** keep doing work that doesn't pile up: more QA, question issues for tasks that can't be built yet. Never build code ahead.
7. **Report** (the last message of the session; Yotam reads it in the Claude app):
   - **PRs ready for you:** link, one line on what it does, what to try after merging; mark `review-unresolved` ones.
   - **New issues to triage:** one line each, with severity. If there are any: "Say *priorities* to go through them."
   - **Questions for you:** every question from the PRs' "Needs your OK" sections and any question issues, one line each with the option the agent chose. "Answer on the PR, or tell me, and the PR will be changed."
   - **S1 found:** at the very top, if any.
   - **Chatbot:** "OK", or what broke in the chatbot check; plus reviews posted on your chatbot PRs (link + the main lesson in one line).
   - **Free-tier watch:** any service near its limit (Supabase, Render, Groq, Gemini, GitHub Actions; DEVELOPMENT.md rule 8), or "all fine".
   - **Stopped because:** 2 PRs waiting / nothing triaged left / usage limit.

If Claude's usage limit runs out mid-cycle, stop, leave a progress note on the PR or issue, and resume from it after the reset. Nothing may live only in this session: everything goes to GitHub.

Never merge, never push to `dev` or `main`, never touch production. All PRs go into `dev`.
