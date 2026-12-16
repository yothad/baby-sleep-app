---
description: Run a Track A cycle (QA, then per task spec → developer → QA re-test → security & privacy if flagged → reviewer), keep going while there's room, then report.
---

Run the development loop for the Baby Sleep Log app, following `docs/DEVELOPMENT.md` §4.

**Current milestone** (DEVELOPMENT.md §4 "What gets worked on, in order"): `gh api repos/yothad/baby-sleep-app/milestones -q 'sort_by(.number)[0] | "\(.title): \(.open_issues) open"'`. Build only its issues; say its name and how many of its issues are open at the top of the report.

**Launch agents by type, with a short brief** (saves tokens, #190): start each step's agent with the Agent tool's `subagent_type` set to its name (`qa`, `spec`, `developer`, `security-privacy`, `reviewer`, `release`), never `general-purpose` or a fork. Why: every call an agent makes re-reads its whole context (97% of the cycles' tokens were these re-reads). A general-purpose agent's context holds every tool the session has, including connector tools it never uses, plus whatever rules are pasted into its request; a repo agent holds only its own tools and its own file. The brief is short: the issue or PR number, the branch, what to do now, and in a later round only the open review points. Don't paste rules that the agent's own file already has.

0. **Fresh stats** (DEVELOPMENT.md §4 "Every agent run starts with fresh stats"): set up the working database (migrations, synthetic data) and run `uv run baby-sleep recompute-stats`.
1. **Status check:**
   - Open PRs labelled `agent`: how many wait for Yotam ("Needs your OK" / `review-unresolved`), and any comments from him to act on.
   - Question issues (`needs-decision`) Yotam answered since the last cycle. If an answer sets a lasting rule, the PR that applies it adds a decision record (`docs/decisions/README.md`).
   - Triaged issues of the current milestone (`P1`/`P2`/`P3`, not `needs-triage`, not `needs-decision`), and any open **S1** not triaged yet.
   - **A release merged into `main`** whose PR doesn't have the label `post-release-checked`: run the post-release check now (`.claude/agents/release.md`, Phase 0 step 3). Its result is the **first section of the report** ("Post-release check vX.Y.Z: OK", or what's wrong and what Yotam should do); nothing is written on the merged PR except the label.
2. **QA pass:** use the `qa` agent on what changed since the last cycle, then its checklist, including the chatbot check (DEVELOPMENT.md §2). It files new issues as `needs-triage`.
3. **Review Yotam's chatbot PRs:** any open PR labelled `track:chatbot` or on a `*/chat-*` branch, without a review of its latest commit gets `qa` then `reviewer` (comments only; see their Track B sections). Doesn't count toward the 2-PR limit.
4. **Update waiting PRs** (only those Yotam answered or commented on; leave the others alone, DEVELOPMENT.md §4 "Limits"): make the changes Yotam asked for, then bring the branch up to date with the latest `dev` (rebase, or merge `dev` in) and rerun the local checks. If his answers removed every "Needs your OK" item and QA + reviewer approve the result, it may be merged like any other PR (step 5.6).
5. **Build** (keep going while there are tasks; at most 2 PRs may wait for Yotam's OK):
   1. Pick the next task in the order of DEVELOPMENT.md §4 "What gets worked on, in order": "Do first" in `docs/BACKLOG.md` (only items in the current milestone), then an S1 without a priority label, then the current milestone's triaged issues: the highest priority first, and inside it bug → feature → chore in turn (start with a bug; a chore is anything not labelled `bug` or `feature`). If 2 PRs already wait for Yotam's OK, skip tasks that would need his OK (flagged areas, §2). When the current milestone has nothing left to build, stop building and say so; never start the next milestone yourself.
   2. **Spec check:** run the `spec` agent on the task. If the issue says clearly what to build and has a checkable **Done when**, it says "ready" and you go on. If it had to park a question (`needs-decision`), take the next task.
   3. Flagged areas and open questions don't stop the build: the developer plans **and** codes, with the plan and questions under "Needs your OK" (DEVELOPMENT.md §2, §5).
   4. `developer` builds it and opens a draft PR (label `agent`).
   5. `qa` re-tests the PR, then `reviewer` reviews it. If the PR touches a flagged area (DEVELOPMENT.md §2) or personal data (who can see what, what is logged, stored, sent out or deleted), `security-privacy` reviews it too, before the reviewer, and the reviewer treats its must-fix points as its own. Changes requested → back to the developer, up to 3 rounds.
   6. **Before marking ready** (DEVELOPMENT.md §4 "When the tests run"): bring the branch up to date with the latest `dev` (rebase, or merge `dev` in; the only time), then run **the one full check**: ruff, mypy, the whole suite on local Postgres (`export TEST_DATABASE_URL=$(bash scripts/local-postgres.sh)`, then `uv run pytest -n auto` and `uv run pytest -m e2e`). If it fails, it goes back to the developer like a review point, and this step runs again after the fix. Rerun QA's re-test if `dev` changed in the same area. Merge PRs one at a time, so the next one is updated after this one lands, not before.
      - **QA passed, `Review: approve`, chatbot check OK, and no "Needs your OK"** (the merge rule, DEVELOPMENT.md §1 rule 2): mark it ready for review, which starts CI (drafts run none). Wait for that run to finish. Only a run started after the PR was marked ready counts: the "skipped" runs from its draft days are not green. If it fails, fix it like any other review point. When it is green (or no CI started because the PR changes only docs, `.claude/` or top-level `.md` files), squash-merge into `dev` yourself (REST: `PUT /repos/yothad/baby-sleep-app/pulls/{n}/merge` with `merge_method=squash` and the PR title as `commit_title`), delete the branch, and note it for the report.
      - **Has "Needs your OK":** leave it a **draft** (so updates don't start CI), labels `ready-for-yotam` and `needs-decision`. Don't merge. Once Yotam's answers are built in, it goes through 5.6 like any other PR.
      - **Not approved after round 3:** leave it a draft, labels `review-unresolved` and `ready-for-yotam`, open points at the top of the PR. Don't merge.
   7. Repeat from 5.1.
6. **When nothing buildable is left** (no triaged tasks in the current milestone, or only tasks needing Yotam's OK while 2 PRs already wait for it): keep doing work that doesn't pile up: more QA, question issues for tasks that can't be built yet. Never build code without a PR.
7. **Report** (the last message of the session; Yotam reads it in the Claude app):
   - **Merged into `dev` by the agents:** for each merged PR, short notes:
     - what changed and why (2–3 lines, plain words), with the issue it closed;
     - how it was tested (levels: unit / API / smoke / e2e) and QA's re-test result;
     - the reviewer's **suggestions that weren't applied**, and anything QA or the developer noted for later (follow-up issues filed, with links);
     - shared files touched, new dependencies, steps after release (e.g. `recompute-stats`), if any;
     - what to try on staging (from the PR's "How to try it").
   - **PRs waiting for you:** link, one line, the "Needs your OK" items; mark `review-unresolved` ones.
   - **Screenshots:** for every PR in the report that changes the screen (merged or waiting), show its 360 px screenshots right in the report with the session's file-sharing tool (English; Hebrew too if the layout changed), each set with a one-line caption. Use the latest version of the PR. They come from the developer's and QA's reports (agents can't attach images to a PR on GitHub).
   - **New issues to triage:** one line each, with severity. If there are any: "Say *priorities* to go through them."
   - **Questions for you:** every question from the PRs' "Needs your OK" sections and any question issues, one line each with the option the agent chose. "Answer on the PR, or tell me, and the PR will be changed."
   - **S1 found:** at the very top, if any.
   - **Chatbot:** "OK", or what broke in the chatbot check; plus reviews posted on your chatbot PRs (link + the main lesson in one line).
   - **Free-tier watch, Render (read-only metrics, docs/MCP.md):** if the Render MCP server is connected, read `get_metrics` for both services (`$RENDER_PRODUCTION_SERVICE_ID`, `$RENDER_STAGING_SERVICE_ID`) since the 1st of the month: outbound bandwidth, and instance hours estimated from the instance count (both share `RENDER_FREE_HOURS_PER_MONTH` in `services/usage.py`). Report the numbers and the share of the limit, and say it's an estimate; above 70% goes at the top of the report. If it isn't connected, say so.
   - **Free-tier watch, the rest:** agents don't read production data, so they can't read the other real numbers. Run `uv run baby-sleep usage` on your local working database only to check that the command still works (it prints its table and exits 0). Its numbers come from a local database and say nothing about the free tiers, so **never** write "all fine" from them. In the report write: "Free-tier watch: not checked — run `uv run baby-sleep usage` with the production settings (`DATABASE_URL` and the `LLM_*` settings). Also check GitHub Actions minutes and Supabase egress on their dashboards (and Render hours if the Render MCP server wasn't connected)." (DEVELOPMENT.md rule 8). Don't ask for production access.
   - **Stopped because:** nothing buildable left / 2 PRs waiting for your OK and only flagged tasks left / usage limit.

Usage limit runs out mid-cycle: stop, leave a progress note on the PR or issue, resume after the reset (DEVELOPMENT.md §1 rule 8). Nothing lives only in this session (§4 "Limits").

Merge only into `dev`, only by step 5.6. Never push directly to `dev` or `main`, never merge into `main`, never touch production (§1 rule 2).
