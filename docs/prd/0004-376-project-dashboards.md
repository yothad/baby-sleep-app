# 0004: Project dashboards in Grafana

- **Issue:** #376 · **Milestone:** Milestone 1, our family and a few friends use it ([ROADMAP](../product/ROADMAP.md)); priority not set yet
- **Status:** slices 1 to 6 approved (20 Dec 2026) by Yotam: he answered the questions in a session and asked for this PRD to be merged and built. **Slices 7 to 11 are a draft** (22 Dec 2026, from #260): not built until Yotam approves them (open questions 2 to 6).
- **Flagged areas** (DEVELOPMENT.md §2): database (a new `metrics` schema and new logins) · outside services (Grafana Cloud, new; GitHub, Render and Supabase read) · settings and secrets · deploy and CI (a new scheduled workflow) · read access to production counts · for slice 11 only: the app's own database (a migration), an app route and personal data
- **Number:** 0004, because 0003 is the task table's PRD (#374).

## Problem
Yotam is the only user of this feature; parents and consultants never see it. The numbers that say how the project is doing are spread over the nightly report, `uv run baby-sleep usage` (which he must run by hand with the production settings), GitHub and four provider dashboards. None of them shows a trend, so "are the agents costing more this week?", "is a free tier filling up?" and "are the first families still using the app?" each take a morning to answer. He wants one place, by day, for the last 30 days.

## User stories
- As the **owner**, I want token use per agent and per model by day, so I can see whether the model and effort chosen per agent are worth it.
- As the **owner**, I want the bugs, features, chores and analyses finished per day, so I can see what the loop delivers.
- As the **owner**, I want each service's use by day, production and staging apart, so a free tier never runs out by surprise (rule 7).
- As the **owner**, I want active users, new users, interactions and chat use by day on production, so I know whether the first families keep using the app.
- As the **owner**, I want to count families and not only people, and to see how many are still logging after two weeks, so I can answer Milestone 1's exit check from a number. *(draft, slices 7 and 8)*
- As the **owner**, I want to see which features and screens are used, and what consultants do apart from parents, so I know what to improve next. *(draft, slices 9 to 11)*

## Decided (Yotam, 20 Dec 2026)
- **Tool:** Grafana Cloud, free tier, stack `https://tinymonorail3193.grafana.net`, region Germany (Render and Supabase are in Frankfurt). The service account `claude-dashboards` (Editor) exists; its token is a network secret of the cloud environment `baby-sleep-app`, never in the repo.
- **Storage:** a `metrics` schema in the **staging** database only. No metrics schema in production. Every row says which environment it describes (`prod` / `dev`).
- **A cron job that runs daily and saves the data into staging's `metrics` schema.** This is the "collector" below: a scheduled GitHub Actions workflow that reads counts and aggregates, read-only, from production and from staging, and from GitHub, and writes the results for both into staging's `metrics` schema. Nobody starts it by hand.
- **Grafana connects only to staging**, with a read-only database user that sees only the `metrics` schema. Grafana never connects to production.
- **Yotam creates the database logins and the GitHub secrets himself.** Agents never touch production settings; each PR gives him the exact SQL and steps.
- **Later:** the official Grafana MCP server (`mcp-grafana`), so other sessions and agents can read and edit the dashboards (slice 6).

## Acceptance criteria
For the whole feature; each slice's issue lists its own. "Day" here is the **UTC calendar day**, as in `services/usage.py`: these are project and provider numbers, not sleep data, so rule 11's sleep day doesn't apply (answered, 9).
- **Given** each of the four dashboards, **when** Yotam opens it, **then** it shows the last 30 days, one point per day, and screens 3 and 4 show `prod` and `dev` as separate series or a switch.
- **Screen 1, agent tokens:** **given** usage records of **all** Claude Code sessions on this repository, the nightly cycles and Yotam's interactive sessions (answered, 2), **then** a line chart shows total tokens per day per agent role, and one per model, with nightly and interactive told apart; a day with no record shows a gap, not zero. A record holds counts and labels only (role, model, effort, token counts), never prompt or transcript text, and a session is never counted twice.
- **Screen 2, code changes:** **given** PRs merged into `dev`, **then** each is counted once, on the day it merged, as a bug, feature, chore or analysis, and the screen also shows the average number of review rounds and of QA rounds per PR (per day and per week) and the PRs that came from a PRD against those that didn't (definitions: answered, 3).
- **Screen 3, usage by service:** per environment, LLM calls and tokens per provider and model (from `llm_calls`), 429 refusals, and database size against 500 MB; for the repository, GitHub Actions minutes per workflow; Render's bandwidth and running hours per service (answered, 5). Each number that has a free limit in `tuning.py` is shown against it.
- **Screen 4, user interaction:** per environment, new users, active users, interactions by kind, and chat use (definitions: answered, 4). Demo accounts are counted like any other (Yotam, 21 Dec, below; the first version of this PRD left them out). The last day shown is yesterday: only finished UTC days are counted.
- **Given** the daily collector, **when** it runs twice on the same day, **then** the tables are unchanged (it replaces the days it recomputes); **when** a day was missed, **then** the next run fills it (each run recomputes the last 35 days where the source keeps history).
- **Given** one source fails (production unreachable, a secret missing, GitHub's API refusing), **then** the other sources are still written, the run ends red, and nothing is half-written for the failed source.
- **Privacy:** **given** any table in `metrics`, **then** its columns are only: day, environment, a label from a fixed list (agent role, model, provider, workflow, kind) and numbers. A test fails if a column could hold a user id, a baby id, an email, a name or free text. The collector's log prints row counts only (the repository is public today, so its Actions logs are too).
- **Given** the Grafana login, **when** it selects from any table outside `metrics`, **then** Postgres refuses; it can't write anywhere. **Given** the collector's production login (answered, 6b), **then** it is read-only and can select only the named tables and columns the counts need (ids and timestamps to count by), with no access to names, emails, chat text or any free-text field, and no new object is created in production besides the login and its one read policy. **For the counts of people (slice 5 on) this is stricter since 21 Dec:** the login gets no right on any further table; it may only call counting functions that return counts per finished day, in a schema of their own, `metrics_counts` (Yotam's answer on #402, below). Each slice that reads production lists its tables and columns under "Needs your OK" with the exact SQL for Yotam to run, and the security and privacy review checks that list. The collector's queries against production return counts per day only, never rows.
- **Given** the app, **then** nothing changes (slices 1 to 10; slice 11 is the one exception and needs Yotam's OK first): no new route, no new app table, no change on any screen, so no new strings and no English/Hebrew or 360 px check. `APP_LOGIC.md` §15 (Operations) gets the collector and the dashboards; `docs/SETUP.md` gets Yotam's steps.
- **Business definitions in one document:** **given** any number on any dashboard, **then** `docs/PROJECT_METRICS.md` says in plain words what it counts and where it comes from (next to `SLEEP_METRICS.md`, which does the same for sleep numbers). Yotam can change a definition there; the collector and the dashboards follow the document, and a PR that changes a metric changes the document in the same PR (the reviewer checks it).
- **Slices 7 to 11 (draft):** their own criteria are under "Slices"; the privacy rules they share are under "Data and privacy".
- **Cost:** nothing paid. Grafana stays on the free tier after its 14-day trial with no card on file; the daily job takes under 3 minutes (about 90 of the 2,000 Actions minutes a month once the repository is private again, [decision 0007](../decisions/0007-ci-minutes.md)).

## Not in this feature
- A screen in the app, or anything parents or consultants see.
- Alerts, emails or messages from Grafana (the cycle report's free-tier section stays as it is).
- A metrics schema in production; Grafana or any agent connecting to production.
- Token use of Claude sessions that aren't Claude Code on this repository (the claude.ai chat, other repositories); history from before the collector's first run where the source doesn't keep it (database size, Render, sessions that left no record).
- Supabase egress and Auth numbers, which need an account-wide Supabase token: the screen links to Supabase's usage page instead.
- Per-user or per-family numbers of any kind: slices 7 to 10 count **how many** families, never which one. Sleep numbers (they're the app's own dashboards).
- Weekly cohort tables (families by the week they joined, and how many still log 4, 8 or 12 weeks later): with two or three families, each line would be one family. Slice 8 has the one retention number that is needed now.
- A login for Yotam to query production from his own machine (an idea in #260): the counts are already on staging, where he can chart them in Grafana or query them for a notebook.
- Replacing `baby-sleep usage` or `night_usage.py`: the collector reuses their counting rules, it doesn't rewrite them.

## Screens and wording
Four Grafana dashboards in one folder, English only, default range 30 days: **1. Agent tokens** (two line charts: per role, per model; list-price cost as a second pair; nightly / interactive) · **2. Code changes** (stacked bars per day by kind; average review and QA rounds per PR; with / without a PRD) · **3. Usage by service** (one row per service; `prod` / `dev`) · **4. User interaction** (`prod` first; slices 7 to 11 add their charts here, families first). The dashboards are kept as JSON files in the repo and sent to Grafana by a script, so a change to a chart is reviewed like code (answered, 8). The numbers themselves are read live from staging every time a dashboard is opened.

## Data and privacy
- **Stored (staging, `metrics` schema):** daily counts and totals only, as in the privacy criterion. Nothing is stored in production.
- **Leaves production:** counts per day, read by the collector with a read-only login. No rows, ids, emails, names, sleep times or chat text. With two or three families a count such as "2 active users" still says something about known people: that is why only Yotam's Grafana account sees it, no dashboard is shared by public link or snapshot, and the security and privacy agent reviews every slice.
- **Who can see it:** Yotam in Grafana; anyone with staging database access, which includes the agents through the read-only Supabase MCP (answered, 7: accepted, counts only).
- **Rules for slices 7 to 11 (draft):**
  - Counted inside each app database by a function in `metrics_counts`, as in slice 5. Ids are used only inside the function. The login still reads no further table.
  - Finished UTC days only, never today's.
  - Every change to those functions gets a security review, and Yotam runs the SQL again in both projects.
  - Minimum group size: open question 3 (recommended: none for now). No production number in an issue, a PR or a screenshot.
  - The demo is counted, by Yotam's answer of 21 Dec; #260 (15 Dec) wanted it left out, and the newer answer holds. Production has no demo baby. On staging the daily demo refresh makes at least one family active every day.
- **Kept:** no automatic deletion in the first version (a few hundred small rows a month). Staging has no backups: if the staging project is lost, GitHub-based history can be rebuilt, the rest starts again (answered, 10: accepted). After an account is deleted, days older than the 35 recomputed days keep their counts, with no time limit (Yotam, 21 Dec); what must be written down before account deletion ships is #404.
- **Secrets:** all new ones are GitHub Actions secrets or the cloud environment's network secrets, set by Yotam; none in the repo, none printed.

## Slices

**Where they stand on 22 Dec 2026.** "Merged" means merged into `dev`.

| Slice | State | Still open |
|---|---|---|
| 1. Storage and connection (#379) | merged (#388) | – |
| 2. Collector and code changes (#380) | merged (#392) | a clearer error for a bad connection string (#408) |
| 3. Agent tokens (#381) | first half merged (#395): the dashboard, from the records on #344 | interactive sessions don't post their record by themselves (#394); the dashboard is empty because records with a comment footer are skipped (#419; fix in PR #420, **not merged**) |
| 4. Usage by service (#382) | merged (#397) | 429 refusals for staging only (#396); Render hours are empty (#410); production's login can see the times of chat answers given without a model (#405); Supabase egress (open question 1) |
| 5. User interaction (#383) | built, **not merged** (PR #402) | the merge, then Yotam runs its SQL in both projects; the note on account deletion (#404) |
| 6. Grafana MCP (#384) | built, **not merged** (PR #406) | use from the nightly cycle (#407); a read-only key for the agents (#422) |
| 7 to 11 (#425, #426, #427, #428, #429) | **draft**, from #260 | Yotam's approval of this PRD change |

Also open: a nightly check that nothing in Grafana is shared publicly (#409).

One PR each, in this order; each works on its own, lists Yotam's steps under "Needs your OK", and gets the security and privacy review. A dashboard slice is done when its dashboard file is in the repo, the collector's tests pass on local Postgres with synthetic data, every number it adds is defined in `docs/PROJECT_METRICS.md`, and a screenshot of the dashboard with synthetic or staging numbers is in the PR.
1. **Storage and connection:** the `metrics` schema on staging, from a SQL file applied to staging only, outside Alembic (answered, 6a), a writer login for the collector limited to `metrics`, the read-only Grafana login, the Postgres data source in Grafana, and the script that sends dashboard files to Grafana, with one "it works" dashboard; `docs/PROJECT_METRICS.md` is created with its layout and the rules every metric shares (UTC days, environments, what is never stored); the decision record for answer 7. Done when: Grafana's "Save & test" passes through Supabase's session pooler (Grafana Cloud needs IPv4); the Grafana login is refused outside `metrics`; the privacy test on column names exists.
2. **Collector skeleton and code changes (screen 2):** the daily scheduled workflow (the cron job), the idempotent write, and from GitHub's API the PRs merged into `dev` per day by kind, with their review rounds, QA rounds and whether they came from a PRD (no database secret from production yet). Done when: two runs give the same rows; a missed day is filled; synthetic PRs with known comments and linked issues give the expected kinds, rounds and PRD flag (including a PR with no review comment and one whose issue links no PRD); screen 2 shows 30 days of counts, average rounds and with / without a PRD.
3. **Agent tokens (screen 1):** usage records of every Claude Code session on this repository, per role and model: the nightly records on #344, and a record from each interactive session. How an interactive session leaves its record is for this slice's plan; the likely way is a session-end hook in `.claude/settings.json` that runs the counting of `scripts/night_usage.py` on that session's own transcript and posts the record like the nightly one. (Split while building: the collector and dashboard came first, #395; the hook is #394.) Flagged: it changes the agents' rules (`.claude/`), so Yotam merges it. Known limits to settle in the PR: `.claude/settings.json` has no hooks today; project threads (the nightly cycle) don't apply that file, so the nightly keeps its own step 7; a hook needs a GitHub login where the session runs, and a cloud session may end before it finishes; `night_usage.py` picks "the latest cycle" by default, so it needs a per-session window. Done when: a nightly record and an interactive record with two roles and two models give the expected rows; the same session posted twice is counted once; a record contains no prompt or transcript text (a test reads a synthetic transcript with marker text and finds none of it in the record); a day without a record is a gap; screen 1 shows both charts with nightly and interactive apart; the PR says which kinds of session still leave no record.
4. **Usage by service (screen 3):** `llm_calls`, 429s and database size from both databases (the first slice that reads production: Yotam's read-only login with its list of tables and columns, and the secret), Actions minutes per workflow, Render per service; Supabase egress if open question 1 allows it. Done when: the numbers for staging match `uv run baby-sleep usage` run against staging on the same day; limits are drawn from `tuning.py`. (As built: 429s for staging only, because counting production's would mean reading free text; #396.)
5. **User interaction (screen 4):** new and active users, interactions by kind and chat use, per environment. Changed on 21 Dec (below): counting functions instead of extra columns for the production login, and the demo is counted. Done when: a synthetic database with known users and events gives the expected counts, demo accounts included.
6. **Grafana MCP:** an `mcp-grafana` entry in `.mcp.json`, the tools agents may not call, and `docs/MCP.md`. Done when: a session lists the dashboards through it; whether agents get read-only or edit rights is asked in that PR (answered 21 Dec: read-only).

**Draft slices, from #260** (22 Dec 2026; not built until Yotam approves them). All depend on slice 5. Dashboard 4 counts **people**; it can't say how many **families** use the app, because two parents of one baby are two people, and someone who only comments or asks the chatbot is active too. "Family" below means **one baby** (open question 4); "logged" means the sleep's row was created on that UTC day, whatever day the sleep was.

7. **Active families and sleeps per family** (#425): per UTC day and environment.
   - **Active families:** babies with at least one sleep logged that day; and the same over the 7 days ending that day, each baby counted once.
   - **Sleeps per active family:** sleeps logged ÷ active families, for the day and for the 7 days. No value when no family was active.
   - **Given** baby A with 3 sleeps logged on a day (2 by one parent, 1 by the other) and baby B with 1, **then** that day shows 2 active families and 2.0 sleeps per active family, next to 3 active people if B's parent is a third person.
   - **Given** a baby with only a comment or a chat question that day, **then** it is not an active family.
   - **Given** a file import of 30 old sleeps, **then** the family is active on the day of the import only, and that day's average shows the spike.
8. **Families still logging after two weeks** (#426): the roadmap's number, "a family counts if it logged at least one sleep in each of its first two weeks".
   - **Start:** the UTC day the baby's first parent joined (for a baby a parent adds, the day it was added). Week 1 is days 1 to 7, week 2 is days 8 to 14.
   - **Two running totals per day:** families that have finished their 14 days, and how many of those logged in both weeks. The dashboard shows "x of y".
   - **Given** a family that logged on days 1 and 9, **then** it counts as kept once day 14 is over; **given** one that logged on days 1 to 6 only, or on day 8 only, **then** it is in y and not in x; **given** one on its day 10, **then** it is in neither.
   - **Known limits:** a family that is deleted leaves both totals, so the number can look better than it was. Staging's number means little: the demo trims its old sleeps.
   - It replaces the line in `docs/PROJECT_METRICS.md` (PR #402) that says to read this from the 7-day line of active people: that line counts people, comments and chat, so it can't answer it.
9. **Features that already leave a trace** (#427): no change to the app. Of the sleeps logged per day, how many were started with the big button, how many were typed in, how many have a where/how tag, how many have a note (whether there is one, never its text).
   - **Given** four sleeps, one with the button and a tag, one typed in with a note, two from a file, **then** the day shows button 1, typed in 3, tagged 1, with a note 1. The app stores a file import and "Add several" as typed in, so they can't be told apart.
10. **Consultants apart from parents** (#428): comments written per day, and people who wrote one in the last 7 days, by role on that baby (parent / consultant).
    - Comments are the only thing a consultant writes on a baby they follow: they can't log sleeps or use the chatbot (inviting parents and changing their own end date aren't counted). Reading isn't recorded, so a consultant who only reads shows as no activity.
    - **Given** a comment by a parent and one by a consultant on the same baby, **then** the day shows 1 and 1; a consultant whose access has ended still counts as a consultant; **given** an author who is no longer in the family or whose account is deleted, **then** the comment is counted as `other`.
11. **Which screens are opened** (#429): the one slice that changes the app, because the app records nothing about what people look at.
    - **Recommended form (open question 6):** one total per UTC day and screen, from a fixed list of screen names. No person, baby, role or time of day is stored.
    - **Given** a signed-in person who opens Trends twice, **then** that day's `trends` total goes up by 2, and nothing stored says who it was; **given** a name that isn't on the list, **then** the server refuses it; **given** no connection, or an error from the server, **then** the screen opens as usual and that opening isn't counted.
    - The privacy policy (#40) says that screen openings are counted, before this reaches production.

## Open questions
Question 1 is about slice 4. Questions 2 to 6 decide slices 7 to 11.

1. **Supabase egress on screen 3** (moved here from #259, closed 20 Dec 2026 as covered by this feature). Egress is the free limit most likely to run out first (5 GB a month), and today screen 3 only links to Supabase's usage page (answer 5). Can a Supabase token limited to the **production project** with **Usage analytics: read only** read egress (and API requests), or does egress need an organization-level permission? Supabase bills per organization, so an organization token would see more than this app.
   - **Recommended:** Yotam checks once, when he makes the token, which numbers the project-only permission gives. If it gives egress, the daily collector reads it with the other screen-3 numbers, against `SUPABASE_EGRESS_GB_PER_MONTH` in `tuning.py`, as a new Actions secret named in slice 4's PR. If it doesn't, egress stays a link (as now); no organization-level token.
   - Other option: allow an organization-level read-only token for egress.
2. **Who builds slices 7 to 11, and when?** #260 said "not for the agent loop: Yotam wants to do this analysis himself with Claude" (his data science work) and "backlog for now (Yotam decides when)". On 22 Dec Yotam asked for its content here and for tasks. He didn't say that either of those changed.
   - **Recommended:** the agents build the counting and the charts, like slices 1 to 6; Yotam does the analysis on the stored counts himself (Grafana, or a notebook on staging's `metrics`). Slices 7 and 8 go in Milestone 1, because they answer its exit checks; the others wait.
   - Other options: Yotam builds all of it with Claude, and the agents stay out; or everything stays in the backlog.
3. **A minimum group size before a number is shown?** #260 suggested at least 5 families, so that nobody can be singled out. There are two or three families now, so a minimum of 5 would hide every number.
   - **Recommended:** no minimum while only Yotam and the agents on staging see the numbers, as already accepted for the counts of people. A minimum of 5 families applies before any of these numbers is shown to anyone else or published.
   - Other options: a minimum of 5 now (the charts stay empty until there are 5 families), or a smaller one, such as 2.
4. **What is a family, and when do its two weeks start?** The app has no "family" record, only babies and their members.
   - **Recommended:** one baby is one family, and the two weeks start when its first parent joins. Simple to check; a family with two babies counts as two.
   - Other options: babies that share a parent are one family; or the two weeks start with the first logged sleep (then a family that never logs isn't counted at all, and week 1 is always met).
5. **May the counting functions read the table of family members?** Slice 5's functions don't. Slices 8 (when the first parent joined) and 10 (parent or consultant) need it. The decision on counting functions (0022, in PR #402) says to look again when they need another table.
   - **Recommended:** yes, inside the functions only: the login still reads no such table, and only counts come out.
   - Other option: no. Then slice 10 isn't built, and slice 8 starts the two weeks when the baby was added (wrong for a family a consultant adds before the parent joins).
6. **Should the app record which screens are opened?** It would be the first record of what people look at, not only what they write.
   - **Recommended:** yes, later, as daily totals per screen with nothing about the person; first slice 9, which needs no change to the app, and the line in the privacy policy (#40).
   - Other options: record who opened what (it could say how many people use a screen, but it is personal data that must be protected and deleted with the account); or don't record it.

Earlier: the last question (review rounds when the comments and the round numbers written in them disagree, as on #372: "round 1" then "Round 3" in two comments) was left unanswered when Yotam asked for the merge, so the recommended rule applies until he says otherwise: count the comments that are there (2 on #372).

## Answered by Yotam, 20 Dec 2026
1. **Milestone:** Milestone 1 (set on #376). The priority is still his to set.
2. **Agent tokens cover all sessions:** the nightly cycles and his interactive sessions. Requirement: every Claude Code session on this repository leaves a usage record of counts and labels only (slice 3 says how).
3. **Code changes:** PRs merged into `dev`, counted on the UTC day they merged; release PRs into `main` aren't counted. For each PR:
   - **Kind**, from the title prefix: `fix` = bug, `feat` = feature, a PR that only adds files under `docs/analysis/` = analysis, every other prefix (`chore`, `refactor`, `docs`, `test`, `ci`, PRD drafts) = chore, as in [decision 0017](../decisions/0017-bug-feature-chore-in-turn.md).
   - **Review rounds:** the number of comments on the PR whose first line starts with `Review:` (`Review: approve`, `Review: changes requested (round n)`, `Review: not approved after 3 rounds`; `.claude/agents/reviewer.md`). A PR approved at once has 1; a PR never reviewed (an analysis, a PRD) has 0 and is left out of the average.
   - **QA rounds:** the number of comments whose first line starts with `QA: passed` or `QA: failed` (`.claude/agents/qa.md`), counted the same way.
   - **From a PRD:** yes when the issue the PR closes (`Closes #n` in its body) links a file under `docs/prd/` in its own body, as every slice issue does (for example #313 links PRD 0002); otherwise no.
   - How this is recorded today: all these comments are plain PR comments from the same account (no GitHub "review" objects, no labels), sometimes with leading `#` or `*`, so the first line's text is the only marker; the "## Review" block in the PR body is not kept up to date and isn't used. Security and privacy comments aren't counted as review rounds.
4. **User interaction, accepted for now:** **new user** = an account created that day that has signed in; **active user** = someone who that day logged or added a sleep, wrote a comment or asked the chatbot (shown per day and as a 7-day count); **interactions** = sleeps logged, comments written and chat questions, each its own line; **chat use** = questions asked, people who asked, and answers by step (data / FAQ / cache / RAG) from `llm_calls`. Someone who only opens the app isn't counted (the app doesn't record it). New requirement: all definitions live in `docs/PROJECT_METRICS.md`, which Yotam can review and change later.
5. **Render and Supabase:** Render's bandwidth and running hours per service through Render's API, with a read-only Render key as a new Actions secret (the developer confirms in the PR that the key can read them); Supabase: database size from the databases themselves; egress stays a link to Supabase's usage page.
6. **(a) The `metrics` schema** comes from a SQL file in the repo that the collector applies to staging only ("create if missing"), outside Alembic, so production gets no copy. **(b) The production login gets read rights** on the few columns that are counted, not a counting function: nothing new in production besides the login. It is read-only and limited to named tables and columns, without names, emails, chat text or free text; the list and the SQL come with each slice, and the security and privacy review checks it.
7. **Agents may see production's counts** through staging's `metrics` (the Supabase MCP, later the Grafana MCP): accepted, counts only, written down as a decision record (slice 1).
8. **The dashboard files live in the repo and are the source.** A new or changed chart is a PR; after it merges into `dev`, the session that merged it runs the script that copies the files to Grafana with the `claude-dashboards` token. A chart changed by hand in Grafana is overwritten at the next copy, so a change he likes there is exported back into a PR. The **data** is separate and always live: every time a dashboard is opened, Grafana reads the numbers straight from staging's `metrics` tables, as fresh as the last daily run.
9. **Days and run time:** UTC days everywhere; the collector runs at about 06:10 UTC, after the nightly cycle has posted its record.
10. **History lives on staging, with no backup:** accepted. The daily demo refresh already keeps the free staging project from pausing.

## Changed by Yotam's answers, 21 and 22 Dec 2026
Slices 5 and 6 aren't merged yet. These answers are built in their PRs, except where an issue is named: that part is still to do.
- **Counts of people come from counting functions (#402; replaces 6b for slice 5).** Functions in production and staging return only daily counts of finished UTC days. The login may call them and gets no right on any further table. A change of a definition means Yotam runs the SQL again. The decision record, 0022, comes with that PR.
- **The demo is counted (#402; replaces "demo babies aren't counted").** People testing on staging do real things there. A sleep logged by hand on Demo Baby is still not counted, because the daily refresh deletes it first; whether to change that is asked in #402.
- **An `emergency` chat answer is counted as an ordinary `chat` answer (#402),** so the word is never stored. The number can still be worked out by subtracting the LLM calls; accepted.
- **Counts from before an account was deleted are kept, with no time limit (#402).** See #404.
- **The Grafana MCP is read-only (#406).** The nightly cycle must be able to use it (#407), and the agents' Grafana key becomes read-only (#422), which moves the copying of dashboard files (8) to a GitHub workflow.

## How we'll know it worked
Two weeks after slice 5: the collector has run every day without a hand, Yotam opens Grafana rather than four dashboards and a terminal, the free-tier section of the cycle report agrees with screen 3, and no service has billed anything.

For slices 7 and 8: Yotam ticks (or doesn't tick) Milestone 1's "still logging after 2 weeks" from the dashboard, without a query on production.

## Change log
- 22 Dec 2026: brought up to date with what was built and with Yotam's answers of 21 and 22 Dec; draft slices 7 to 11 and open questions 2 to 6 added from #260 (usage analytics), at Yotam's request.
- 20 Dec 2026: open question 1 added, Supabase egress on screen 3, moved from #259 (closed as covered by this feature).
- 20 Dec 2026: approved; Yotam asked in the session for the merge and for the slices to be built. Review rounds are counted from the comments (the recommended rule; he left that question unanswered).
- 20 Dec 2026: Yotam's answers written in (Milestone 1; tokens of all sessions; review rounds, QA rounds and PRD or not on screen 2; a definitions document, `docs/PROJECT_METRICS.md`; 5, 6a, 7, 9, 10 as recommended; 6b: read rights on the counted columns; 8: dashboard files in the repo). Open: one counting rule for review rounds.
- 20 Dec 2026: draft, from Yotam's request and decisions in a session.
