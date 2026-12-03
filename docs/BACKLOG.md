# Bugs and development plan

Newest items at the top of each section. Status: `todo` · `in progress` · `done`.
How work flows (agents, PRs, questions): [DEVELOPMENT.md](DEVELOPMENT.md). Once GitHub Issues are set up, each item below becomes an issue, and this file keeps only the overview.

## Setup, before the agent loop starts (one-time, with Yotam)

Status on 3 Dec 2026, in order:

| # | Task | Who | Status |
|---|---|---|---|
| S0.1 | Merge the chatbot (Hebrew/English, `sleepstats`, chatbot v1) into `main` | Yotam | **done**: PR #1, 1 Dec |
| S0.2 | Give the Claude GitHub app access to `baby-sleep-app` | Yotam | **done**: 2 Dec |
| S0.3 | **Guidelines PR:** `CLAUDE.md`, `docs/DEVELOPMENT.md`, issue templates, this backlog, `.claude/agents/*`, `.claude/commands/agent-cycle.md`, the PR template | Claude | **this PR**. After merging, delete the local draft copies in Yotam's folder (`CLAUDE.md`, `docs/DEVELOPMENT.md`, `docs/BACKLOG.md`, `docs/dilemmas/`, `setup/`) before pulling |
| S0.4 | Push `chatbot-eval` and open its PR (evaluation suites, Track B) | Yotam | **done**: PR #3, 2 Dec |
| S0.5 | **Chat visibility setting (optional):** the chat is live for everyone and works (Yotam, 2 Dec). Later, if needed: a `CHAT_ENABLED` / allow-list setting for experiments, and hide 💬 Ask when no LLM key is set | later | decided: live for now |
| S0.6 | **Production stats backfill:** `uv run baby-sleep recompute-stats` with the production `DATABASE_URL`, once real families use the app. Nobody is logging real data yet (Yotam, 3 Dec); agents keep their own working databases fresh instead (DEVELOPMENT.md §4) | Yotam (production access) | later |
| S0.7 | **GitHub labels** (meanings: DEVELOPMENT.md §1, Labels). Branch protection on `main` needs GitHub Pro for a private repo, so it's skipped (no money): `main` stays safe through the agent rules, CI, and Render deploying only when checks pass | Claude | **done**: 3 Dec |
| S0.8 | **Browser test harness:** `tests/e2e/` with the fake Supabase sign-in used for the sign-up work, plus `uv run baby-sleep qa-seed` (synthetic families, roles, an ended consultant), and the `smoke` pytest marker | first agent task | todo |
| S0.9 | **Where and when agents run:** Claude Code in the cloud, with GitHub; nightly plus on demand (DEVELOPMENT.md §4) | Yotam | **decided**: 3 Dec |
| S0.10 | **Free-tier watch:** a `uv run baby-sleep usage` command that reports Supabase DB size, LLM calls/tokens per provider today and this month (from `llm_calls`), against each free tier's limits; Render and GitHub Actions usage checked from their dashboards/API where free. Used in every agent cycle report | agent | todo |
| S0.11 | **Hebrew pass:** translate all English-only strings into `he.json` and check RTL | later | English only for now (Yotam, 2 Dec) |
| S0.12 | **Nightly agent cycle:** a scheduled task at ~02:00 Israel time running `/agent-cycle`, with a phone notification | Claude, after this PR is merged and the labels exist | todo |
| S0.13 | **Priorities session: feature ideas.** Go over feature ideas together, then turn the backlog into GitHub issues with labels and P1/P2/P3. The agent loop only works on issues, so this comes before the first cycle | Yotam + Claude | next, after this PR |
| S0.14 | **Cloud environment for the agents:** in the Claude Code cloud environment's settings, add only what agents need: free-tier LLM keys for the chatbot check (Groq/Gemini), nothing else. **Never** the production `DATABASE_URL`, Supabase service key or Render keys. Check that a scheduled run can work without stopping for approvals | Yotam (settings), Claude (guides) | todo, before S0.12 |
| S0.15 | **`dev` branch and staging app** (decided 3 Dec, before real families get access). Steps: create `dev` from `main`; CI also runs on pushes to `dev`; a second free Render service deploying `dev`; a second free Supabase project for staging (its own database and sign-in, so staging never sees families' data); staging variables on Render; then GitHub's default branch → `dev`, so PRs target it automatically. Free Supabase projects pause after a week idle: unpause in one click | Claude writes the plan and the code (`render.yaml`, `ci.yml`, docs) for Yotam's OK; Yotam does the Supabase/Render/GitHub settings with Claude's guide | **in progress**: `dev` created 3 Dec; code in the staging PR; settings: [SETUP.md §8](SETUP.md#8-staging-the-dev-app) |

After S0.8, the loop starts with **F4 Dashboards**, slice F4.1.

## Bugs

### B1. Stay signed in in the installed app · `todo`
**Problem:** the installed app (home-screen icon) should keep you logged in until you log out yourself. Today people end up on the log-in screen again.

**To investigate:**
- **When does it happen?** After a few hours, after closing the app, after a phone restart, after reinstalling, or after every deploy?
- **Where is the session stored?** supabase-js keeps it in the app's local storage and refreshes it automatically. Uninstalling the app from the home screen can clear that storage; reinstalling then needs one new log-in, which is expected.
- **Our own code:** `api()` in `static/app.js` signs out when a request still gets 401 after one refresh attempt. A failed refresh (no network, or the server asleep or restarting) shouldn't log anyone out; only a real "refresh token invalid" should.
- **Supabase settings:** Authentication → Sessions. Make sure no session time-box or inactivity timeout is set. The free plan's default sessions don't expire.

**Fix idea:**
- Only sign out on an explicit invalid-refresh-token error.
- On resume (`visibilitychange`), call `getSession()`, which refreshes an expired access token when needed, before calling the API.
- Add a test that simulates an expired access token with a valid refresh token.

## Features

### F4. Dashboards: how is the baby sleeping? · `todo` (epic; `sleepstats` is in `main` since PR #1)
**Goal:** parents and the consultant see at a glance how sleep is going and where it's heading. Every number comes from `sleepstats` (definitions: [SLEEP_METRICS.md](SLEEP_METRICS.md)). The dashboard never computes its own.

Delivered as small PRs, in this order:

| Slice | What | Done when |
|---|---|---|
| F4.1 | **API:** `GET /api/babies/{id}/stats?days=7\|14\|30` returns the daily rows plus the window summary (medians/means, complete-day counts) from `sleepstats.summarize()`. Read access (parents, active consultant) | Numbers equal the known values of the synthetic babies in `chateval/scenarios.py`; outsiders and ended consultants get 404 |
| F4.2 | **"Last night" card** on the main screen: bedtime, wake time, night sleep, wakings, longest stretch. Plus "today so far": naps and the current wake window | Correct before and after the night is "settled" (§6 of SLEEP_METRICS); hidden with no data |
| F4.3 | **Trends screen** (📊 from the log): period switch 7/14/30 days. Charts: night + nap sleep per day (stacked bars), bedtime and wake time per day (dots with the median line), wakings per night | Works at 360 px; sparse data shows "3 of 7 days complete" instead of misleading averages |
| F4.4 | **Comparisons:** this week vs the previous week / vs 30 days (bedtime later or earlier, night sleep up or down), in plain words | Direction and size match `sleepstats`; no change is called "stable" below a threshold (question: which threshold) |
| F4.5 | **Consultant overview:** the client list shows each family's last-night summary and a flag when something changed a lot (e.g. wakings doubled vs the 14-day mean) | Only active families; no data from ended ones |
| F4.6 | **Data quality hints:** days with probably missing logs (implausible awake time for the age), an open sleep running too long (links to F1) | Never shown as errors; just "some days look incomplete" |

**Open questions:** an agent opens a question issue when it reaches them.
- **Chart library:** a small vendored library (e.g. uPlot) vs hand-made SVG.
- **Mean or median** for night sleep on the cards.
- **Threshold for "stable".**
- **Whether parents see age-band reference ranges.** That needs vetted content, so Track B.


### F3. Add many sleeps at once: a form screen and Excel upload · `todo`
**Why:** filling in a gap (a weekend at grandma's, the days before using the app, a paper log from the consultant).

- **Multi-row screen:** "Add several". It's a list of rows (date, fell asleep, woke up, notes) with **+ Add row**, and **Save all** at the bottom. Problems are shown per row before saving: overlaps, end before start, times in the future.
- **Excel / CSV upload:**
  - **Download template:** the same columns as the Excel export's "Sleep log" sheet, so an exported file can be edited and uploaded back.
  - **Upload → preview:** for each row, "will add", "duplicate, skipped" or "problem: …". Then **Import N sleeps**.
  - Times are read in the baby's timezone. Rows identical to an existing sleep are skipped, so uploading the same file twice is harmless.
- **API:**
  - `POST /api/babies/{id}/sleep/bulk` takes a JSON list of rows.
  - `POST /api/babies/{id}/sleep/import` takes the file; `?dry_run=true` returns the preview.
  - Both are parents only and **all-or-nothing**: if any row is invalid, nothing is saved.
  - Rows are marked `source = manual` (or a new `import` value), so the log shows how they got there.

### F2. "Was this right?" pop-up after an automatic stop · `todo` (needs F1)
**When:** the app opens (or comes back to the foreground) and a sleep was stopped automatically (F1) that nobody has reviewed yet.

**Pop-up:** "We stopped Gili's sleep at 14:30 after 2 h 30 m (the usual limit for a nap at her age). When did she actually wake up?"
- **[time picker]** → **Save**: updates the end time.
- **She was still asleep then** → asks for the real end time, or "still asleep now" (reopens the sleep).
- **That's right**: keeps it.

**Data:**
- New columns on `sleep_sessions`: `end_reason` (`button` | `manual` | `auto_limit`) and `reviewed_at`.
- The pop-up shows the oldest auto-stopped sleep with no `reviewed_at`.
- Whoever answers first (either parent) resolves it for both.

### F1. Automatic stop for a forgotten sleep · `todo`
**Problem:** someone taps SLEEP and forgets WAKE UP, so the sleep runs on for hours and spoils the log, totals and future predictions.

**Rule:** if a sleep is still open longer than a **maximum length**, end it at `start + maximum` and mark it `end_reason = auto_limit` (reviewed in F2).

**The maximum depends on:**
- **age band**, from the baby's birth date;
- **time of day:** a sleep starting in the evening or night (e.g. 18:00–06:00, baby's timezone) is a *night* sleep, otherwise a *nap*.

**Placeholder defaults, to be checked against the knowledge corpus and a consultant before use:**

| Age | Nap max | Night max |
|---|---|---|
| 0–3 months | 3 h | 6 h* |
| 4–6 months | 2 h 30 m | 12 h |
| 7–12 months | 2 h | 12 h |
| 12–24 months | 3 h | 13 h |
| 2 years + | 2 h 30 m | 13 h |

\*Newborns wake to feed, so a "night sleep" is a stretch rather than the whole night.

**Where it lives:**
- A config table, or `services/limits.py` with the defaults above, so each value is easy to tune.
- **Later:** a per-baby override set by the parents or consultant, and eventually a limit learned from the baby's own data (e.g. its 95th-percentile sleep length for that age and time of day).

**How it runs (no background server needed):**
- Check lazily whenever the log or status is read: `GET /sleep/status` and `GET /sleep` close any overdue open sleep first.
- Pressing WAKE UP on an overdue sleep asks: "This has been running 9 h. End it now, or at the usual limit (14:30)?"
- **Later:** a daily scheduled job can close forgotten sleeps even if nobody opens the app.

**Tests:**
- Each age band and nap/night boundary.
- Timezone edges (a nap that starts 17:50 vs a night sleep at 18:10).
- A baby with no birth date (fall back to the most generous band).
- The lazy check is idempotent.

## Already planned elsewhere
- Predictions, sleep plans, recommendations, notifications: see the roadmap table in the README.
- Hebrew interface (RTL), and the RAG chatbot and sleep-plan stages: see `docs/RAG_LEARNING.md` and `docs/decisions/`.
- **Google Play readiness:**
  - account deletion, in the app and via a web link;
  - a privacy policy page;
  - `/.well-known/assetlinks.json`;
  - decide on a custom domain *before* publishing, since the Play app is tied to its web address.
