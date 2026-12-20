# 0004: Project dashboards in Grafana

- **Issue:** #376 · **Milestone:** not set; only Yotam sets it (open question 1) ([ROADMAP](../product/ROADMAP.md))
- **Status:** draft
- **Flagged areas** (DEVELOPMENT.md §2): database (a new `metrics` schema and new logins) · outside services (Grafana Cloud, new; GitHub, Render and Supabase read) · settings and secrets · deploy and CI (a new scheduled workflow) · read access to production counts
- **Number:** 0004, because 0003 is the task table's PRD (#374, PR #375, still open).

## Problem
Yotam is the only user of this feature; parents and consultants never see it. The numbers that say how the project is doing are spread over the nightly report, `uv run baby-sleep usage` (which he must run by hand with the production settings), GitHub and four provider dashboards. None of them shows a trend, so "are the agents costing more this week?", "is a free tier filling up?" and "are the first families still using the app?" each take a morning to answer. He wants one place, by day, for the last 30 days.

## User stories
- As the **owner**, I want token use per agent and per model by day, so I can see whether the model and effort chosen per agent are worth it.
- As the **owner**, I want the bugs, features, chores and analyses finished per day, so I can see what the loop delivers.
- As the **owner**, I want each service's use by day, production and staging apart, so a free tier never runs out by surprise (rule 7).
- As the **owner**, I want active users, new users, interactions and chat use by day on production, so I know whether the first families keep using the app.

## Decided (Yotam, 20 Dec 2026)
- **Tool:** Grafana Cloud, free tier, stack `https://tinymonorail3193.grafana.net`, region Germany (Render and Supabase are in Frankfurt). The service account `claude-dashboards` (Editor) exists; its token is a network secret of the cloud environment `baby-sleep-app`, never in the repo.
- **Storage:** a `metrics` schema in the **staging** database only. No metrics schema in production. Every row says which environment it describes (`prod` / `dev`).
- **Collector:** a daily job reads counts and aggregates, read-only, from production and from staging, and from GitHub, and writes the results for both into staging's `metrics` schema.
- **Grafana connects only to staging**, with a read-only database user that sees only the `metrics` schema. Grafana never connects to production.
- **Yotam creates the database logins and the GitHub secrets himself.** Agents never touch production settings; each PR gives him the exact SQL and steps.
- **Later:** the official Grafana MCP server (`mcp-grafana`), so other sessions and agents can read and edit the dashboards (slice 6).

## Acceptance criteria
For the whole feature; each slice's issue lists its own. "Day" here is the **UTC calendar day**, as in `services/usage.py`: these are project and provider numbers, not sleep data, so rule 11's sleep day doesn't apply (open question 9).
- **Given** each of the four dashboards, **when** Yotam opens it, **then** it shows the last 30 days, one point per day, and screens 3 and 4 show `prod` and `dev` as separate series or a switch.
- **Screen 1, agent tokens:** **given** night records on #344 (the JSON that `scripts/night_usage.py` writes), **then** a line chart shows total tokens per day per agent role, and one per model; a night with no record shows a gap, not zero.
- **Screen 2, code changes:** **given** PRs merged into `dev`, **then** each is counted once, on the day it merged, as a bug, feature, chore or analysis (the mapping is open question 3).
- **Screen 3, usage by service:** per environment, LLM calls and tokens per provider and model (from `llm_calls`), 429 refusals, and database size against 500 MB; for the repository, GitHub Actions minutes per workflow; Render per service (open question 5). Each number that has a free limit in `tuning.py` is shown against it.
- **Screen 4, user interaction:** per environment, new users, active users, interactions by kind, and chat use (definitions: open question 4). Demo babies (`is_demo`) aren't counted.
- **Given** the daily collector, **when** it runs twice on the same day, **then** the tables are unchanged (it replaces the days it recomputes); **when** a day was missed, **then** the next run fills it (each run recomputes the last 35 days where the source keeps history).
- **Given** one source fails (production unreachable, a secret missing, GitHub's API refusing), **then** the other sources are still written, the run ends red, and nothing is half-written for the failed source.
- **Privacy:** **given** any table in `metrics`, **then** its columns are only: day, environment, a label from a fixed list (agent role, model, provider, workflow, kind) and numbers. A test fails if a column could hold a user id, a baby id, an email, a name or free text. The collector's log prints row counts only (the repository is public today, so its Actions logs are too).
- **Given** the Grafana login, **when** it selects from any table outside `metrics`, **then** Postgres refuses; it can't write anywhere. **Given** the collector's production login, **then** it can't write, and it reads only what open question 6 settles.
- **Given** the app, **then** nothing changes: no new route, no new app table, no change on any screen, so no new strings and no English/Hebrew or 360 px check. `APP_LOGIC.md` §15 (Operations) gets the collector and the dashboards; `docs/SETUP.md` gets Yotam's steps.
- **Cost:** nothing paid. Grafana stays on the free tier after its 14-day trial with no card on file; the daily job takes under 3 minutes (about 90 of the 2,000 Actions minutes a month once the repository is private again, [decision 0007](../decisions/0007-ci-minutes.md)).

## Not in this feature
- A screen in the app, or anything parents or consultants see.
- Alerts, emails or messages from Grafana (the cycle report's free-tier section stays as it is).
- A metrics schema in production; Grafana or any agent connecting to production.
- Token use of Yotam's own interactive sessions (open question 2); history from before the collector's first run where the source doesn't keep it (database size, Render).
- Supabase egress and Auth numbers, which need an account-wide Supabase token: the screen links to Supabase's usage page instead.
- Per-user or per-family numbers of any kind. Sleep numbers (they're the app's own dashboards).
- Replacing `baby-sleep usage` or `night_usage.py`: the collector reuses their counting rules, it doesn't rewrite them.

## Screens and wording
Four Grafana dashboards in one folder, English only, default range 30 days: **1. Agent tokens** (two line charts: per role, per model; list-price cost as a second pair) · **2. Code changes** (stacked bars per day by kind) · **3. Usage by service** (one row per service; `prod` / `dev`) · **4. User interaction** (`prod` first). The dashboards are kept as JSON files in the repo and sent to Grafana by a script, so a change to a dashboard is reviewed like code (open question 8).

## Data and privacy
- **Stored (staging, `metrics` schema):** daily counts and totals only, as in the privacy criterion. Nothing is stored in production.
- **Leaves production:** counts per day, read by the collector with a read-only login. No rows, ids, emails, names, sleep times or chat text. With two or three families a count such as "2 active users" still says something about known people: that is why only Yotam's Grafana account sees it, no dashboard is shared by public link or snapshot, and the security and privacy agent reviews every slice.
- **Who can see it:** Yotam in Grafana; anyone with staging database access, which includes the agents through the read-only Supabase MCP (open question 7).
- **Kept:** no automatic deletion in the first version (a few hundred small rows a month). Staging has no backups: if the staging project is lost, GitHub-based history can be rebuilt, the rest starts again (open question 10).
- **Secrets:** all new ones are GitHub Actions secrets or the cloud environment's network secrets, set by Yotam; none in the repo, none printed.

## Slices
One PR each, in this order; each works on its own, lists Yotam's steps under "Needs your OK", and gets the security and privacy review. A dashboard slice is done when its dashboard file is in the repo, the collector's tests pass on local Postgres with synthetic data, and a screenshot of the dashboard with synthetic or staging numbers is in the PR.
1. **Storage and connection:** the `metrics` schema on staging (how it's created: open question 6), a writer login for the collector limited to `metrics`, the read-only Grafana login, the Postgres data source in Grafana, and the script that sends dashboard files to Grafana, with one "it works" dashboard. Done when: Grafana's "Save & test" passes through Supabase's session pooler (Grafana Cloud needs IPv4); the Grafana login is refused outside `metrics`; the privacy test on column names exists.
2. **Collector skeleton and code changes (screen 2):** the scheduled workflow, the idempotent write, and merged PRs per day by kind from GitHub's API (no database secret from production yet). Done when: two runs give the same rows; a missed day is filled; screen 2 shows 30 days.
3. **Agent tokens (screen 1):** the #344 night records per role and model. Done when: a record with two roles and two models gives the expected rows; a night without a record is a gap; screen 1 shows both charts.
4. **Usage by service (screen 3):** `llm_calls`, 429s and database size from both databases (the first slice that reads production: Yotam's read-only login and secret), Actions minutes per workflow, Render per service. Done when: the numbers for staging match `uv run baby-sleep usage` run against staging on the same day; limits are drawn from `tuning.py`.
5. **User interaction (screen 4):** new and active users, interactions by kind and chat use, per environment. Done when: a synthetic database with known users and events gives the expected counts, and demo babies are left out.
6. **Grafana MCP:** an `mcp-grafana` entry in `.mcp.json`, the tools agents may not call, and `docs/MCP.md`. Done when: a session lists the dashboards through it; whether agents get read-only or edit rights is asked in that PR.

## Open questions
Each with the recommended option. Yotam answers on the PRD PR.
1. **Which milestone?** It serves no exit criterion directly, and an issue with no milestone isn't built. Recommended: Milestone 1, since screen 4 is how "the first families are still logging after 2 weeks" would be watched and screen 3 is the free-tier watch. Alternative: `backlog` until Milestone 1 closes. The priority is yours too.
2. **Screen 1: nightly cycles only, or your interactive sessions too?** Recommended: nightly only for now (the records on #344 exist for them; #344 has no comments yet, so history starts with the next cycle). Your sessions' transcripts are on other machines; adding them later means running `night_usage.py` there and posting its record the same way.
3. **Screen 2: what is counted, and as what?** Recommended: PRs merged into `dev`, by merge day, from the title prefix: `fix` = bug, `feat` = feature, a PR that only adds files under `docs/analysis/` = analysis, every other prefix (`chore`, `refactor`, `docs`, `test`, `ci`, PRD drafts) = chore, as in [decision 0017](../decisions/0017-bug-feature-chore-in-turn.md). Release PRs into `main` aren't counted (the same work again). Alternative: closed issues by label, which misses chores without an issue.
4. **Screen 4: definitions.** The app records what people write, not what they look at. Recommended: **new user** = an account created that day that has signed in; **active user** = someone who that day logged or added a sleep, wrote a comment or asked the chatbot (shown per day and as a 7-day count); **interactions** = sleeps logged, comments written and chat questions, each its own line; **chat use** = questions asked, people who asked, and answers by step (data / FAQ / cache / RAG) from `llm_calls`. Someone who only opens the app isn't counted. Alternative: record a "last seen" time per user in the app, a new column in production and its own issue.
5. **Screen 3: Render and Supabase.** Recommended: Render's bandwidth and running hours per service through Render's API, with a read-only Render key as a new Actions secret (the developer confirms in the PR that the key can read them); Supabase: database size from the databases themselves, egress stays a link to Supabase's usage page. Alternative: leave Render as a link too.
6. **How the schema and the production login are made.** (a) The `metrics` schema: recommended, a SQL file in the repo that the collector applies to staging only ("create if missing"), outside Alembic, since Alembic runs the same migrations on both databases and you decided production gets no schema. Alternative: Alembic everywhere, with an empty copy in production. (b) The production login: recommended, one that can only run a counting function and can't select a table; the function is installed in both databases so the collector reads them the same way. It stores nothing, but it is a small object in production: OK? Alternative: a login with read rights on the few columns counted, which is simpler but could read rows.
7. **Agents will see production's counts** (through staging's `metrics`, with the Supabase MCP and later the Grafana MCP). Today agents read no production data at all. Recommended: accept it, counts only, and write it down as a decision record. Alternative: keep `metrics` out of what the agents' Supabase token can read.
8. **How a dashboard change reaches Grafana.** Recommended: the files in the repo are the source; after a dashboard PR merges into `dev`, the session that merged it runs the script with the `claude-dashboards` token it already has. Changes made by hand in Grafana are overwritten at the next run, so a change you like there is exported back into a PR. Alternative: a workflow sends them on every merge (one more secret, more minutes).
9. **Days and the run time.** Recommended: UTC days everywhere, and the collector at about 06:10 UTC, after the nightly cycle has posted its record. Alternative: Israel days for screens 2 and 4.
10. **History lives on staging.** The daily demo refresh already keeps the free staging project from pausing. Recommended: accept that staging has no backup. Alternative: a monthly export of `metrics` to a file you keep.

## How we'll know it worked
Two weeks after slice 5: the collector has run every day without a hand, Yotam opens Grafana rather than four dashboards and a terminal, the free-tier section of the cycle report agrees with screen 3, and no service has billed anything.

## Change log
- 20 Dec 2026: draft, from Yotam's request and decisions in a session.
