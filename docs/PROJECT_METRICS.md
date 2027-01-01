# Project metrics: what each number on the project dashboards means

The project dashboards in Grafana show how the **project** is running (agent tokens, code changes, free-tier use, how the app is used), by day, for Yotam only. Parents and consultants never see them. This page is their **business definitions**, the way [SLEEP_METRICS.md](SLEEP_METRICS.md) is for sleep numbers: every number on every dashboard is defined here in plain words, with where it comes from and where it is stored.

**Yotam may change any definition here.** The collector and the dashboards follow this page: a PR that adds or changes a metric changes this page in the same PR (the reviewer checks it), and a change Yotam makes here becomes an issue for the collector to follow.

Feature: #376, [PRD 0004](prd/0004-376-project-dashboards.md). Built in six slices; this page grows with each one.

```
production DB ─┐  read-only login, totals and counts per day only (#382, #383)
staging DB    ─┤  read-only login (#382)
Render API    ─┼─► daily collector (GitHub Actions, ~06:10 UTC, #380) ─► staging DB, schema `metrics`
GitHub API    ─┘                                                               │ read-only login
                                                                               ▼
                                     grafana/dashboards/*.json ──copy──►  Grafana Cloud (4 dashboards)
```

## 1. Rules every metric shares

- **A day is the UTC calendar day**, 00:00 to 24:00 UTC. Not the sleep day of SLEEP_METRICS §1: these are project and provider numbers, not sleep data (PRD answer 9). Providers (Groq, Gemini, GitHub, Render) count their own limits in UTC days too.
- **Environments:** every row that describes the app says which one: `prod` (production, the `main` app families use) or `dev` (staging, the `dev` app). Numbers about the repository (GitHub, agent tokens) have no environment.
- **Stored: counts and totals only**, one row per day and label. Each column of a `metrics` table is one of:
  - `day`, a `date` (the UTC day): the only date column a table may have;
  - `environment`, `prod` or `dev`;
  - a short **label** from a fixed list (an agent role, a model, a provider, a workflow, a kind), at most 40 characters;
  - a **number** (a count, a total, minutes, tokens, bytes).
- **The one number that points at something** (#510): `task_tokens` holds the numbers of this repository's issues and PRs, which are public. No title and no text.
- **Never stored:** ids of any row (user, baby, sleep, session), emails, names, phone numbers, access tokens, birth days or any other date than `day`, sleep times, chat or comment text, or any other free text. A test (`tests/test_project_metrics_schema.py`, "the privacy test") reads every column of every table, view and materialized view in `metrics` from Postgres's own catalog, and fails if:
  - a column is anything but the four kinds above (a `date` not named `day` included);
  - its name is `id` or ends in `_id`;
  - its name contains `user`, `baby`, `email`, `name`, `text`, `content`, `note`, `person`, `parent`, `consultant`, `member`, `family`, `account`, `phone` or `token`. The one exception is the whole word `tokens` (a count of LLM tokens, as in `input_tokens`).

  A count of people is named for what it counts (`active_people`, `new_signups`), never with one of the words above.
- **Labels hold only their fixed list** (#380): each label column has a database CHECK listing its values (`kind IN ('bug', 'feature', 'chore', 'analysis')`), and every `environment` column has `CHECK (environment IN ('prod', 'dev'))` (the test fails on a table without it). Two labels have no fixed list, because a new agent or model appears by itself: the agent **role** and the **model** of `agent_tokens` (#381) and `task_tokens` (#510). Their CHECK holds them to the shape of a label instead (letters, digits and `. _ : / + -`, at most 40 characters, never a space, `@`, a line break or 8 digits in a row), and anything else is written as `other`: by the script before a record is published, and again by the collector before a row is stored. The collector's tests also read the **values** stored in every label column and fail on one that looks like an email, a UUID, a long number or free text (`label_value_problems` in `project_metrics/schema.py`).
- **Small numbers:** with two or three families, "2 active" still says something about known people. So only Yotam's Grafana account sees the dashboards; none is shared by public link or snapshot.
- **A missing day** is a gap on a chart, not a zero, unless the definition says the source always answers (then a day with nothing is a real zero).
- **Recomputed, not added up:** each collector run replaces the last 35 days it can recompute, so running twice gives the same rows and a missed day is filled the next day (#380; `tuning.METRICS_RECOMPUTE_DAYS`). The agent tokens are recomputed for 400 days instead (`tuning.AGENT_TOKENS_RECOMPUTE_DAYS`, #496): a session's record comes after its last day and may replace an older one on other days, so a shorter window could lose days or count them twice. Two kinds of number can't be recomputed that far (#382): a database's size can only be read "now", so each run writes today's value and leaves earlier days as they are; Render keeps a short history, so only the last 7 days are replaced (`tuning.RENDER_RECOMPUTE_DAYS`).
- **Each environment's rows are replaced apart** (#382): when production can't be read, its earlier rows stay and staging's are still written (and the other way round).

## 2. Where the numbers live

- **Staging database, schema `metrics`** (never production, [decision 0020](decisions/0020-agents-see-production-counts.md)). Created by [`src/baby_sleep/project_metrics/schema.sql`](../src/baby_sleep/project_metrics/schema.sql), outside Alembic: no app model, no migration. The collector applies it at the start of each run ("create if missing").
- **Logins** (set up once by Yotam, [SETUP.md "Project dashboards"](SETUP.md#project-dashboards-grafana)):
  - `metrics_collector` owns `metrics`: creates its tables and writes them. No right on the app's tables.
  - `metrics_grafana` may only read `metrics`, nothing else, never write. It is the login of Grafana's data source `baby-sleep-metrics`, through Supabase's session pooler.
    - **A missing read rule can't hide the numbers from it unnoticed** (#436): at the end of every run the collector gives each `metrics` table that lacks one the policy `metrics_grafana_reads` (`FOR SELECT TO metrics_grafana USING (true)`), new tables included, whether row level security is on or off (the collector switches it on for `plan_limits`, #497, and `task_tokens`, #510, and leaves the others as they are, #443). A table that would still hide its rows, or that `metrics_grafana` has no `SELECT` right on, makes the run red, after the day's rows are written. Not caught: a *restrictive* policy added by hand, which can still hide rows with a green run ([what to do](SETUP.md#project-dashboards-grafana)). Code: `project_metrics/grafana_access.py`.
  - `metrics_reader` (#382), one in **each** app database, reads the few columns the collector counts from, and nothing else: no right on `metrics`, no write. See "How the app databases are read" under Usage by service. It is a login of its own, never `metrics_collector`: the collector owns the schema Grafana reads, and a view it made there would run with its rights, so it must have none on the app's tables (a test checks that such a view is refused).
- **Dashboards:** JSON files in [`grafana/dashboards/`](../grafana/dashboards/), copied to Grafana's folder "Baby Sleep project" by `uv run baby-sleep grafana-dashboards` (the files win over hand edits). Grafana reads the numbers live from `metrics` each time a dashboard opens.

## 3. The metrics

Each entry: **name** · what it counts, in plain words · source · stored in (table.column) · added in.

### Connection check (dashboard "0. It works")

- **metrics schema version** · the highest version of `schema.sql` applied to staging; 1 since #379, 2 since #380 (`code_changes`), 3 since #381 (`agent_tokens`), 4 since #382 (the usage tables), 5 since #383 (the user-interaction tables), 6 since #497 (`plan_limits`), 7 since #510 (`task_tokens`), raised by each slice that adds a table. If the dashboard shows it, Grafana's data source, its login and the schema all work · `schema.sql` itself · `metrics.schema_version.version` (with `day`, the UTC day it was first applied) · #379.

### Code changes (dashboard 2)

Every PR **merged into `dev`**, counted once, on the UTC day it merged (GitHub's `merged_at`). Release PRs into `main` aren't counted (their changes were counted when they merged into `dev`); PRs closed without merging aren't either. A day with no merged PR has no row and no bar: GitHub always answers, so that is a real zero. Source: GitHub's REST API, read by the collector with the workflow's own read-only token. Stored in `metrics.code_changes`, one row per day, **kind** and **from a PRD**. No PR number, title, author or text is stored. Added in #380.

How a PR is sorted (PRD 0004, answer 3; code: `project_metrics/code_changes.py`):

- **kind** (`kind`): from the title's Conventional Commits prefix ([decision 0017](decisions/0017-bug-feature-chore-in-turn.md)):
  - `fix(...)` → **bug**; `feat(...)` → **feature** (the case of the prefix doesn't matter, `feat!:` counts);
  - otherwise, a PR whose changed files are **all** under `docs/analysis/` → **analysis**;
  - anything else → **chore**: `chore`, `refactor`, `docs`, `test`, `ci`, PRD drafts, a release PR into `dev`, an unknown prefix or none.
- **review rounds**: the number of the PR's comments whose **first line** starts with `Review:` (`Review: approve`, `Review: changes requested (round 2)`, `Review: not approved after 3 rounds`). Leading `#`, `*` and spaces are skipped, so `## Review: approve` counts. The comments that exist are counted, not the round number written in them: #372 has "round 1" and "approve", so 2. `Security & privacy:` comments and comments that only mention "Review:" later in the line aren't rounds. Upper or lower case doesn't matter.
- **QA rounds**: the same, for first lines that start with `QA: pass` or `QA: fail`, which covers `QA: passed` / `QA: failed` too (`**QA: passed**` and `QA: pass (head …)` count). A `QA:` line without a verdict (`**QA: reproduced**`) isn't a round.
- **Whose comments count** (both kinds): only comments by the repository's **owner, members and collaborators** (GitHub's `author_association` `OWNER`, `MEMBER` or `COLLABORATOR`). The repository is public, so anyone else could write `Review: approve` on a PR; those comments are ignored. Today the agents and Yotam all comment from the owner's account. Added in review round 1 of #392.
- **Older wordings aren't counted.** Only the exact forms above are rounds. Before about 14 Dec 2026, QA often wrote its verdicts in other forms (`QA (round 2): pass`, `QA re-test (round 3): pass`, `## QA round 2: passed`): about 67 of 123 QA verdicts from 16 Nov to 13 Dec don't match, and 5 of 57 since. About 13 older review comments read `Review round 2 (head …)`. So QA rounds per PR (and, less, review rounds) are too low for those weeks; those days leave the 35-day window by mid January 2027. Writing the verdicts in the exact form is QA's and the reviewer's rule (`.claude/agents/qa.md`, `reviewer.md`), not the collector's.
- **from a PRD** (`from_prd`, `yes`/`no`): `yes` when an issue the PR closes (GitHub's closing words in its body: `Closes #n`, `Fixes #n`, `Resolves #n`) links a file under `docs/prd/` (`docs/prd/<name>.md`, as a path or inside a link) in **its own body**. `no` when the issue links none, the PR closes no issue, or the issue doesn't exist.

The numbers (per day, kind and from a PRD):

- **PRs merged** · how many PRs merged that day · `code_changes.prs`.
- **Review rounds per PR** · the review rounds of the PRs that had **at least one**, divided by how many they are. A PR never reviewed (an analysis, a PRD draft, or a PR from before the reviewer wrote `Review:` comments) is counted as a PR but left out of the average · `code_changes.review_rounds / code_changes.reviewed_prs`. On the dashboard: per day, per week (Monday to Sunday, UTC) and for the whole range; a day or week with no reviewed PR has no point.
- **QA rounds per PR** · the same for QA · `code_changes.qa_rounds / code_changes.qa_prs`.
- **From a PRD** · PRs from a PRD and without one, per day, and the share from a PRD over the range · `code_changes.prs` by `from_prd`.

Rounds are read again at every run for the last 35 days, so a review comment written after the merge counts from the next run on.

### Agent tokens (dashboard 1)

How many tokens Claude Code used on this repository per day, per **agent role** and per **model** (and, in a closed row at the bottom, what they would cost at API prices): to judge whether the model and effort chosen per agent are worth it. Source: the **usage records** posted as comments on issue [#344](https://github.com/yothad/baby-sleep-app/issues/344), read by the collector through GitHub's REST API. Stored in `metrics.agent_tokens`, one row per day, **session kind**, **role** and **model**. Added in #381, changed in #496. Code: `scripts/period_usage.py` with `scripts/token_counts.py` (write the records), `project_metrics/agent_tokens.py` (reads them).

**A usage record** is a block of JSON in a comment. It holds **numbers and fixed labels only**: never a prompt, an answer, a file's content, a task's title or a line of a log. The issue is public, so everything in a record is. A session that has another repository attached as well counts whole, so work on that one, and its issue numbers, are in it too. A role is written only if it is one of this repository's agents (`.claude/agents/`), the main session or one of Claude Code's own agents, a model only if it is a Claude model id, else `other`. Two kinds:

- **period** (`kind: period_usage`): what **all cloud sessions on this repository** used **from the end of one nightly cycle to the end of the next**, made and posted a few minutes after the cycle ends (`.claude/commands/agent-cycle.md` step 9). See "How a period is measured" below.
- **session** (`kind: session_usage`): the older form, one session posted by hand. #344 has one, of 20 to 23 Dec 2026 (326 M tokens). It is still counted; nothing writes this form any more, because Yotam works in the cloud only (26 Dec 2026).

How a record is counted:

- **Day** (`day`): a period counts whole on **the date in Israel when it began** (Yotam, 26 Dec 2026). If a cycle ends on 1/1 at 04:00 and the next on 2/1 at 04:00, all that was used in between, his work by day and the second cycle, is on 1/1. The old session record has no days, so it counts whole on the UTC day the session started.
- **Session kind** (`session_kind`): `nightly` is what the nightly cycle used, from its scheduled start to its end; `interactive` is everything else.
- **Role** (`role`): the agent that sent the messages: `orchestrator` is the main session (in an interactive session, the Claude that Yotam talks to); the others are the subagents by their type (`developer`, `qa`, `reviewer`, `spec`, `general-purpose`, …). One role is not an agent: `not-split-by-agent`, shown as **not split by agent** (see "How a period is measured").
- **Model** (`model`): the model id the API reported (`claude-opus-5-5`); a release date at the end of an id (`-20250929`) is dropped.
- **Counted once.** Two periods never overlap, because each begins at the exact moment the one before ended. If the step ran twice and two records do overlap, the one that ends last is used; the same session posted twice likewise.
- **Skipped:** a period longer than 36 hours, or a record that ends after the day of the run. Either would take the place of good records.
- **Whose records count:** only comments by the repository's owner, members and collaborators, as for the review rounds above. The script reads earlier records under the same rule, and copies nothing of them as it is.
- **What a record's comment looks like:** it starts with the record's marker (`<!-- period-usage v1 -->` or `<!-- session-usage v1 -->`) and holds exactly one fenced block, the `json` record, at its end. Only the footer that Claude Code's cloud sessions add to every comment ("Generated by Claude Code") may follow it. Any other comment is skipped, and so is a record that is malformed: broken JSON, a second block, a missing or negative count, a count above 10^12 or a cost above $100,000 for one role and model, a time without a zone or outside 2026 to 2100, a session record without a session label of 16 hex characters. The run doesn't fail.
- **A day with no record has no row**, and the charts show a gap, not zero: no record means "not recorded", not "no tokens". On a day that has a record, a role or model that isn't in it is a real zero, unless a session is missing that day (`not-measured`, below).

The numbers (per day, session kind, role and model; each a sum over that day's records):

- **Messages** · API messages (one per answer of the model; a message Claude Code logs twice is counted once) · `agent_tokens.messages`.
- **Input tokens** · tokens sent that were not read from or written to the cache · `agent_tokens.input_tokens`.
- **Cache read tokens** · tokens of the prompt read from the cache (the largest count by far, and the cheapest) · `agent_tokens.cache_read_tokens`.
- **Cache write tokens** · tokens written to the cache, 5-minute and 1-hour writes together · `agent_tokens.cache_write_tokens`.
- **Output tokens** · tokens the model wrote, **thinking included** · `agent_tokens.output_tokens`.
- **Thinking tokens** · the part of the output that was thinking. Already inside output tokens: never added to it again · `agent_tokens.thinking_tokens`.
- **Total tokens** · input + cache read + cache write + output · `agent_tokens.total_tokens`. This is the number on the token charts.
- **Value at API prices** (list price) · what those tokens would cost in US dollars at the public price per million tokens of each model (the table `PRICES` in `scripts/token_counts.py`, from the pricing page on 17 Dec 2026; a 1-hour cache write costs more than a 5-minute one). **Not a bill and not what is paid**: a subscription has a fixed fee, whatever is used. It is the way to compare roles and models on one scale. Messages on a model with no known price count in tokens and add 0 to the cost · `agent_tokens.list_cost_usd`.

On the dashboard, tokens come first: the total, the tokens per day with a record (the total divided by the days that have a record), the number of such days, the **days with a session missing** (their numbers are too low; stored as an empty row with role and model `not-measured`), total tokens per day by role and by model, and nightly against interactive. The value at API prices is only in the row **"Value at API prices (not your bill)"** at the bottom, closed until you open it (#496: at the top it read as a bill). The **Sessions** switch at the top limits everything but the nightly-against-interactive charts to nightly, interactive or both. The days with a session missing follow it too (#519): the nightly thread is never the missing one (without it a day has no record), so with nightly alone that number is 0.

**How a period is measured** (`scripts/period_usage.py`). The cloud keeps no transcript files of the nightly thread, so the sessions' **event logs** are read. The agent `usage-reader` only pages through them; Claude Code saves each page to a file on the machine (under `~/.claude/projects/`, or in the nightly thread under `/tmp/claude-tool-results/`), and the script looks in both places, counts from the files and deletes them.

- **The totals are the session's own, exact.** Each time a turn ends, Claude Code writes the session's running totals per model into the log, subagents included. A session's use in a period is the change between its last such total before the period began and its last one before it ended. So nothing falls between two periods or is in both; work that wasn't finished when the period ended is in the next one. A session may open with a result that lists no model: it counts from zero only if that result says its own turn used nothing (each token count there, all zero, and no cost above zero) and no call came before it; otherwise the session is missing (#519).
- **Input and cache tokens per role are exact**: each message in the log has them.
- **Output is exact per model, not per role**: a message in the log shows only a small part of its output (1 to 2.4%). It goes to a role when only that role used the model in that turn, and to the main session when no other agent worked. The rest is **not split by agent**, never estimated: about 1% of the tokens, but around a quarter of the value at API prices. The same line has the few calls that leave no message (a compaction, the suggestions the app shows after a turn).
- **So compare roles on input and cache only.** A role's full cost goes up or down with who else used its model that night. The comparison in the comment (this cycle against the last one recorded before it) leaves output out and flags a role at more than 25% up or down, or another model. It is made only between two period records.
- **Which sessions:** the nightly thread; every session in the list of cloud sessions; the runs and threads of the scheduled tasks that the nightly thread can see (only those of its own Claude project); and every session whose link is in a commit on a branch, or in a pull request opened, since a day before the period began (a session can go on working after its last commit; one that wasn't used in the period is left out). The last source is for scheduled runs outside that project, such as the weekly release. Each counts only if the repository is attached to it, also when it was added later. Sessions of other projects are left out, and an id written into a public text adds nothing. A linked session that can't be looked up counts as missing, and may do so in two records in a row, even if it did nothing in the second.
- **A session that can't be measured is said, not hidden:** a page is missing where the script can tell (a gap between pages, an older page, or the newest page: the reader reports the newest event when it began, #519), its totals fell (they were started again), or its log has a form the script doesn't know. Totals that started again and passed the old ones within one turn are not found: see "What the record can't find" below. For a missing page, or a session that was at work when the period began, the script first says where to read on; further back, it asks for a page that begins 50 events after the oldest one saved, so that page also holds events already saved and is long enough to be saved. A lost newest page isn't read again (it would be the same short page): that session is missing at once, unless a saved event is already after the period's end (it went on working while it was read). What is still missing after that is left out, the others are recorded, and the record (`sessions_missing`), its text and the dashboard say so.
- **Never without the nightly thread:** it is most of the use, so without it there is no record, and the period stays open for the next cycle to try again. If it still can't be measured once a later one can (its totals were started again, for example), it is given up: that day stays empty, and the next record's comment names the time.
- **Only what was listed is counted.** The script reads only files that Claude Code saved for `list_events`. A log of a session that the reader didn't list (another project's, or a forged one) stops everything: "not measured".
- **A cycle** starts with the scheduled message that begins with `/agent-cycle` or `Run /agent-cycle`; a reminder that only names it doesn't count. **Its end** is the last result before the message the cycle schedules for itself, or the first one after it if the report was still being written. If that didn't come, it is the last result before the next message from outside. A missing record is made by the next cycle, before anything else. A cycle that was cut off, or that has a page missing, has no end; its tokens are in the next period.
- **When a cycle was missed,** a period would be 48 hours or longer. One of more than 36 hours is cut every 24 hours from its start, so each part is on its own day.
- **The first record** after #496's merge begins at the end of the cycle before it, which must be there without a missing page. Records older than a week aren't continued from: the days between are a gap.
- **Its limits** (#519). Each makes a record too low; the first two are named as missing sessions, the others aren't:
  - **A session with a single short page.** Claude Code saves only long answers to a file; a short page is shown to the reader instead, and the script never sees it (the reader counts it with `--not-saved`). In a longer log the script asks for a page that overlaps the short one and 50 saved events (an oldest part longer than 50 events takes a second round); a session whose only page is short can't be saved that way, and stays named as missing. So does a session whose newest page was short.
  - **A session already counted until a given time.** A session with a record of its own (the older `session_usage` form) up to a moment inside a period: the script can't begin counting a session at a given time, so for that period it is listed as missing.
  - **Sessions without a repository.** A session that worked for this project but has no repository in its data (a coordinator session, for example) is left out by "only sessions of this repository", and no record says so.
  - **Pull requests that link to the project.** A pull request opened from a project thread links to the Claude project, not to the session (36 of 276 so far). Today the commits on its branch name the session; if a branch is deleted after the merge and the pull request was the only trace, that session is lost without a word.
  - **Link forms that aren't recognised.** Only `https://claude.ai/code/session_…` counts. A link followed directly by `_` or `-` (such as `_link_` in italics), or written with `http://` or `www.`, isn't recognised, and nothing says so. In the real commits and pull requests every session link was recognised.
  - **A cut-off list of commits.** A list that was cut off but still reaches back more than a day before the last record is taken as complete. `git log` writes the newest first, so only a commit with an odd date (older than its place in the list) could be lost.
- **Per agent and task (`runs`)** · for each agent that ran: its role, model, messages, input and cache tokens, and the number of the issue or PR in its label ("Build #412"), if there is exactly one. Never the label itself. Collected since #496, read since #510: see "Tokens per task" below. On a day with so many agents that the comment would pass GitHub's 65,536 characters, they are left out and the record says how many (`runs_left_out`); the totals stay.

**What the record can't find** (the numbers are too low, and the record doesn't say so):

- **A session's totals that started again and passed the old ones within one turn.** The script finds a restart only when a total falls; when the new totals are already higher at the next result, only what they grew by is counted, and no session is named as missing (a test shows it: `test_totals_started_again_and_past_the_old_ones_within_one_turn_are_not_found`). Never seen in real logs.
- **A scheduled run outside the nightly thread's Claude project that made no commit and opened no pull request** in the period or the day before it (a weekly release that stopped early, for example). No list shows it to the nightly thread and nothing on GitHub names it, so the record is too low **and doesn't say so**: "0 missing" means none of the sessions it knows of.
- A session that died before its turn ended, if nobody writes in it again: Claude Code writes the totals only when a turn ends.
- A thread of a Claude project that isn't tied to a scheduled task, unless it made a commit or opened a pull request: no list names it.
- A follow-up that didn't run, when no cycle ran in the week after it.
- The claude.ai chat and any Claude outside Claude Code; everything from before the records started; work done more than 400 days before the day of the run.

### Tokens per task (dashboard 1, under the charts)

How many tasks each agent worked on, and how many tokens a task takes (#510). Source: the `runs` in the period records on #344 (what each agent sent, and the number in its label, see "How a period is measured") and, for each number, the issue or PR on GitHub. Stored in `metrics.task_tokens`, one row per day, session kind, number, role and model. The day, the session kind and "counted once" are the same as for the agent tokens. History starts with the first usage record after 26 Dec 2026. Code: `project_metrics/task_tokens.py`.

- **Task** · a GitHub issue. An agent's run belongs to it when the agent's label names exactly one number ("Build #412", "Review PR #490") and that number is the issue, or a PR that closes it (`Closes #n` in the PR's text, GitHub's own keywords). GitHub's answer says whether a number is a PR, not the words of the label · `task_tokens.task_number`; the number in the label is `task_tokens.github_number`.
- **Kind of task** · from the issue's labels: `bug`, `feature` or `analysis`; with none of them it is a **chore** (decision 0017). With two, the first in this order counts. No issue has the label `analysis` today, so an analysis counts as a chore until it gets one · `task_tokens.task_kind`.
- **Tokens** · input + cache read + cache write of the agent's own messages, **exact**. **Output is not in it** (about 1% of all tokens): the logs give it per model, not per agent, and it is never estimated · `task_tokens.sent_tokens`.
- **Tasks per agent role** · the number of different tasks the role worked on in the time range. A task that went through four roles counts once for each, so the roles don't add up to the number of tasks. The same for models.
- **Average tokens per task** · by agent role: that role's tokens on tasks, divided by the tasks it worked on. By model: that model's tokens on tasks, divided by the tasks it was used for. By kind of task: all agents' tokens on tasks of that kind, divided by the number of those tasks. Only days in the time range count, so a task that began before it, or isn't finished, has only a part. The main session's own tokens are not in any average.
- **Not on a task**, each its own line, never shared out over tasks; together with the tasks they add up to all input and cache tokens of the records:
  - **main session** (`main-session`): the orchestrator's own tokens. It works for many tasks at once.
  - **no single task** (`no-single-task`): the label names no number or several, or a PR that closes several issues.
  - **not linked to an issue** (`not-linked`): a PR that closes no issue, or a number that isn't in this repository (any more: deleted or moved).
  - **agent not known** (`agent-not-known`): a few calls the log gives without saying who made them, or a day with so many agents that the record leaves them out.
- **Fresh for 35 days, then kept.** Each run reads from GitHub again what the numbers of the last 35 days are, so a label or a `Closes #n` corrected in that time is followed, also for the days before it. Older days keep what was stored. If a task's kind differs between old and new days, the dashboard uses the newest for all of them: a task has **one kind**, and the kinds add up to all tasks.
- **What it can't see:** in a session that has another repository attached too, a number of that repository looks like one of ours.

### Plan limits (dashboard 1, at the top)

How close the Claude plan is to its **weekly** and **5-hour** limits (#497). While Claude Code works, it logs what share of each limit is used. `scripts/period_usage.py` takes that from the same event logs as the tokens and puts it in the same record on issue #344. Stored in `metrics.plan_limits`, one row per day; the day is the one the record's tokens count on. Code: `project_metrics/plan_limits.py`.

**What is public.** The issue is public, so the record holds only what these panels need (Yotam agreed, 26 Dec 2026):

- the last weekly percentage of the period, the **hour** it was read, and the **date** the week resets, not the time;
- the highest 5-hour percentage of the period, with **no time at all**. That window begins when he starts using Claude, so its times would show when he works.

After a missed cycle a period is cut every 24 hours, so the hour of the weekly reading can then be one by day.

The numbers:

- **Weekly limit used, newest reading** · the share of the weekly limit used, at the last reading. "No current reading" when that week has reset since, or when nothing was ever read · `plan_limits.weekly_used_pct` · #497.
- **Newest reading of the weekly limit** · when it was read, the date of the reset (in Israel), and whether that week is still running. On the date of the reset itself the number still shows, marked "Resets today: may be lower by now"; after it, the number is left out · `weekly_used_pct`, `weekly_read_hour` (whole hours from 00:00 UTC of `day`), `weekly_reset_days` (days from `day` to the date of the reset). They are numbers because a table here holds no time or date but `day` · #497.
- **Weekly limit used per day** · the last reading of each day: it climbs through the week and drops at the reset · `weekly_used_pct` · #497.
- **Highest 5-hour limit use per day** · the highest reading of each day · `five_hour_max_pct` · #497.

What to know when you read them:

- **They are never live.** The newest is from the end of the last recorded cycle and arrives with the daily run after it, so it is usually up to a day old or more. The live number is on Claude's own usage page.
- **They exist only for times a recorded session was working** (see "What the record can't find" above), but each percentage is of the whole plan, everything it is used for. So the weekly number is right at its time; the highest 5-hour use of a day may have been higher while nothing was recorded.
- **When the tokens can't be measured, the limits still are:** they get a comment of their own (`<!-- plan-limits v1 -->`), and the tokens of that time stay open for the next cycle to count. A day without a reading has no bar.
- **There is no monthly limit** in the log, so none is shown. The log sometimes has other limits, one of them without a name; those are left out, not guessed.
- **Percentages are rounded down** to one decimal, so 100% means all of it. Above 100 is possible with extra usage; anything above 150 is written as 150.
- **A reading that can't be right is skipped**, and the tokens of its record still count: no number, below 0, read outside the record's own time, or a reset further away than the window is long.
- **Of two records of one day, the one that ends last counts**, then the one posted last. So a wrong number is corrected by posting the period again, or by deleting its comment.
- The **Sessions** switch doesn't change these panels.

### Usage by service (dashboard 3)

How much of each **free tier** is used per UTC day, so none runs out by surprise (rule 7: no paid services), with `prod` and `dev` apart. Added in #382. The limits are the constants of `src/baby_sleep/tuning.py` (each says where it comes from and when it was read); the dashboard file holds the same numbers and a test compares them. The same rules as `uv run baby-sleep usage`, which stays as it is: the counting code is shared (`services/usage.py`), the dashboard only adds the history and production.

**LLM use** · stored in `metrics.llm_usage`, one row per day, environment, **provider** and **model** · code: `project_metrics/app_usage.py`.

- **Calls** (`calls`) · chatbot answers that used an LLM: rows of the app's `llm_calls` table **with a model**, on the UTC day of `created_at`. An answer from the FAQ, the cache or the data alone has no model and isn't counted. An answer that failed the numbers check and was asked again is one call with the tokens of both requests, so calls can be a little below the provider's own count.
- **Input tokens**, **output tokens** (`input_tokens`, `output_tokens`) · the sums of those rows. "Tokens" on the charts is the two together.
- **Provider** (`provider`) · `llm_calls` stores the model only; the model's name decides the provider (`gpt-oss`, `llama`, `qwen` → `groq`; `gemini` → `gemini`; anything else → `other`, which has no limit to compare with). This is `provider_for` of `baby-sleep usage`, run without LLM settings.
- **Model** (`model`) · the model name as stored, when it has the shape of a label (§1); otherwise `other`.
- **Against the limits** · calls as a share of the provider's free daily requests (`GROQ_REQUESTS_PER_DAY` 1,000; `GEMINI_REQUESTS_PER_DAY` 250) and Groq's tokens as a share of `GROQ_TOKENS_PER_DAY` (200,000). Gemini has no daily token limit. Lines at 80% (`NEAR_LIMIT_SHARE`) and 100%.
- **A lower bound:** a request the provider refused still counts against Groq's daily limit but leaves no call. Gemini resets its day at midnight Pacific time, not UTC, so its day is up to 8 hours off.
- A day with no call has no row and no point: the database always answers, so that is a real zero.

**Rate-limit refusals (429)** · `metrics.llm_rate_limits`, one row per day, environment and provider · **`dev` only**.

- **Refusals** (`refusals`) · requests a provider refused with HTTP 429, counted from the text of `chat_traces.error` on the UTC day the trace was written (`rate_limit_errors`, as in `baby-sleep usage`). The text is matched inside the database; only the provider's name and a count come out, so the error text itself never leaves staging's database. A lower bound: the text is cut at 2,000 characters.
- **Why not production:** they can only be counted by reading a free-text column of a table that holds parents' chat text, and the production login reads no free text (Yotam's answer on #382). Issue #396 asks that the app record a 429 as a plain count; production's refusals come with it.
- The provider is the app's `LLM_PROVIDER_NAME` setting, lower-cased, when it has the shape of a label; otherwise `other`.

**Database size** · `metrics.database_size`, one row per day and environment.

- **Size** (`size_bytes`) · `pg_database_size` of the whole database **at the time of the collector's run** (about 06:10 UTC), against Supabase's free 500 MB (`DATABASE_LIMIT_BYTES`). One value per day: a second run the same day replaces it. History starts with the first run, and a day without a run has no row. Staging's size includes the `metrics` schema itself.

**GitHub Actions run time** · `metrics.actions_minutes`, one row per day and **workflow** · no environment (about the repository) · code: `project_metrics/actions_minutes.py`.

- **Runs** (`runs`) · the **finished** runs of the workflow that were created that UTC day, whatever their result. A run still waiting or going is counted by a later run of the collector.
- **Minutes** (`minutes`) · their run time: from when the run started (its last attempt, if it was re-run) to when it finished. **Run time, not billed minutes:** GitHub bills each job rounded up to a whole minute and adds jobs that ran side by side, so a run with three parallel jobs bills more than its run time; and it bills nothing while the repository is public. Time spent waiting for a runner isn't counted.
- **Workflow** (`workflow`) · the workflow's **file name** (`ci.yml`, `project-metrics.yml`), not its display name, which is free text. A run without a workflow file → `other`.
- **The month's total** · the minutes added up from the 1st of the month (UTC), against GitHub's free 2,000 minutes a month for a private repository (`GITHUB_ACTIONS_MINUTES_PER_MONTH`).
- Source: GitHub's REST API (`GET /actions/runs`, one request per day), with the workflow's own read-only token.

**Render** · `metrics.render_bandwidth` and `metrics.render_hours`, one row per day and environment (`baby-sleep` is `prod`, `baby-sleep-staging` is `dev`) · code: `project_metrics/render.py`.

- **Running hours** (`hours`) · how long the service was running that UTC day: the number of its **CPU samples** × 1 minute (`RENDER_SAMPLE_SECONDS`). Render has a CPU sample every minute for each running instance, and none while a free service sleeps. **Why CPU samples (#410):** Render's own instance count has no data at all for these two services, asleep or awake. Render stamps a sample at the end of its minute, so the one at exactly 00:00 UTC is the last minute of the day before; today counts the hours so far; a day without samples has no row. Both services together against Render's free 750 hours a month (`RENDER_FREE_HOURS_PER_MONTH`).
- **Bandwidth** (`megabytes`) · megabytes the service sent that UTC day, the sum of Render's bandwidth values of the day.
- **What was checked and what is assumed (#410).** Checked read-only against Render on 22 Dec 2026: the shape of the CPU samples, that a week of them comes whole at 1 minute, that each is stamped at the end of its minute, the empty instance count, and that bandwidth comes hourly in MB and isn't a running total. Still assumed, or known to be inexact:
  - **Hours are slightly too low for a service that wakes up often:** an instance's first moments have no sample. Measured against samples of 30 seconds: about 2% too low on a day with 27 instances, nothing for a service that never sleeps. (Samples of 5 minutes were about 17% too low that day.)
  - **Two instances at once count twice** (a deploy may start the new one before the old one stops), as each uses instance hours. How Render bills such an overlap wasn't confirmed; at 1-minute samples none showed in the week that was checked (at 30 seconds, staging had at most 2.5 minutes in a day).
  - **Bandwidth's hour at midnight:** if Render stamps it at the end of its hour, as it does with CPU samples, one hour a day is counted on the next day.
  - **Fails loudly** (the source ends red with a short message, earlier rows stay): a CPU series whose points come at another step than 1 minute (a few missing points are fine in a longer series; an instance with only two points and one missing between them looks like another step and fails too, not seen in a real week; a series with a single point can't be judged and is counted), a series that doesn't name its instance, an unknown unit, a refused key.
  - **More than 25 hours in a day for one service** (over an hour of overlap) also fails: the table refuses it and the log says only `render hours: FAILED, earlier rows kept (CheckViolation)`. Neither service gets new hours until that day has left the 7 days recomputed, so for up to a week; the later days are then filled in.
  - **So: until a month was compared with Render's own usage page** (instance hours and bandwidth there against the dashboard's totals), **read these two charts as estimates.** The comparison is a step of its own in [SETUP.md](SETUP.md#project-dashboards-grafana).
- **Optional:** without the `RENDER_API_KEY` secret (a key with Monitoring: Read only) and the two services' ids both are skipped and the run stays green. The services aren't looked up by name: that needs a key that can also read their environment variables. The dashboard has a link to Render's own usage page either way.
- Only the last 7 days are recomputed. If Render keeps fewer days than that, the days it no longer returns keep the rows an earlier run stored (they aren't replaced with nothing). A day inside what Render returned, with no value for it, has no row.

**Supabase egress** · not collected (out of scope of #382). The dashboard has a link to Supabase's usage page, where the project filter chooses production or staging. Limit: 5 GB a month (`SUPABASE_EGRESS_GB_PER_MONTH`).

**How the app databases are read** (PRD answer 6b, [decision 0020](decisions/0020-agents-see-production-counts.md)):

- **Production** (the usage numbers; the user-interaction counts add no table right, see [User interaction](#user-interaction-dashboard-4)): the login `metrics_reader` may `SELECT` four columns of `llm_calls`: `created_at`, `model`, `input_tokens`, `output_tokens`. No other column (so never `user_id`, `baby_id` or `sources`), no other table, no write. Its SQL (`project_metrics/reader_production.sql`) adds the login, that grant, and one row-level-security policy on `llm_calls` for this login alone: the app's tables have row level security on with no policy, which hides every row from every login but the owner, so without the policy the grant would read nothing. No table or view is added. (Since #383 the same SQL also makes the three counting functions of the user-interaction counts, in a schema of their own.)
- **What is asked of production:** totals per day and model (`llm_use_by_model`), the database's size, and whether the login's policy is there. Never a row. A database's size needs no right on any table.
- **What the production login could read, beyond what is asked** (the grant list is the limit, not the collector's code):
  - **Rows, not only totals.** The four columns of **every** `llm_calls` row: one line per chatbot answer with its time to the microsecond, its model and its token counts. No user, no baby, no text. With two or three families, the times show when someone used the chatbot, without saying who. Only the collector's code keeps to daily totals; the database doesn't enforce it.
  - **The size of every table.** Like any Postgres login it can read Postgres's own catalogs, which hold each table's approximate row count and size on disk (`pg_class`, `pg_stat_user_tables`). So it can see roughly how many users, babies, sleeps and chat messages exist. No rows, and Postgres can't switch this off for one login.
  - **Who can use it.** The connection string is a repository secret, and GitHub gives a repository secret to any workflow on any branch pushed to the repository. `dev` has no branch protection and agents push workflow files. So whoever can push a branch (Yotam, and the agents' sessions) can reach what the login can reach: the two points above. "An agent never reads production directly" is a rule the agents follow, not something the setup enforces, unless the secrets move into a GitHub environment limited to `dev` (a question in #397).
- **If the policy is missing** (never created, or dropped), the login reads no row and gets no error. The collector checks for it first (`require_visible_rows`) and fails, so production's earlier rows stay and the run ends red, instead of 35 days being replaced by nothing.
- **Staging:** its own `metrics_reader` (`reader_staging.sql`) with the same four columns, plus `chat_traces.created_at` and `chat_traces.error` for the 429s. Staging holds no real family.
- Both logins start their sessions read-only, with a 30-second limit per query, and connect through Supabase's session pooler with TLS.
- **In the workflow's public log:** each source's name and `written`, or the kind of error. For the sources that read an app database **no row count** either: the number of rows of `llm use (prod)` is the number of days and models with chatbot use, so two mornings' logs would tell whether production's chatbot was used yesterday. Never a model name or a connection string. `collect-metrics --dry-run`, which prints rows, refuses to run in GitHub Actions.
- **Taking a login away:** `uv run baby-sleep metrics-reader-sql prod --remove` (or `dev`) prints the SQL. Its first three lines (`BEGIN; ALTER ROLE metrics_reader NOLOGIN; COMMIT;`) close the door at once and for good, even if a later line fails; the rest drops the policy, the counting functions with their schema, and the login.
- **Before production's counts are on a dashboard**, sharing is off in Grafana (snapshots and public links; Yotam's answer on #388).

### User interaction (dashboard 4)

Are the first families using the app? Per UTC day and environment, `prod` shown first (the **Environment** switch at the top of the dashboard shows `dev`). Added in #383; the definitions were accepted by Yotam on 20 Dec 2026 and are his to change here. Code: `project_metrics/app_interaction.py`. Counted **inside** each app database by two functions that return only counts per day (`metrics_counts.interaction_daily` and `metrics_counts.chat_answers`, in `project_metrics/reader_counts.sql`); the collector calls them and stores what comes back. User ids are used only inside the functions (to count distinct people) and are never returned, printed or stored. The collector's login reads no row of these tables: see [what the login can reach](#what-the-login-can-reach-for-these-counts) below.

**The app records what people write, not what they look at.** There is no "last seen" time, so **someone who only opens the app is counted nowhere**: not as active, not as an interaction.

Stored in `metrics.interaction_daily`, **one row per day and environment, days with nothing included** (all zeros): the database always answers, so a day with nothing is a real zero.

**Finished days only, through yesterday (UTC).** The functions never return today's unfinished day, whatever is asked, and the collector (which runs at about 06:10 UTC) stores none: the last day on the dashboard is yesterday. Why: a count of today goes up at each new sleep, comment or question, so whoever asked again and again would learn when each one happened.

- **New sign-ups** (`new_signups`) · accounts **created** that day (`users.created_at`) that **have signed in** (`users.auth_id` is set). An invited person whose row exists but who never signed in isn't counted. If they sign in later, they appear on the day the account was **created**, from the next run on, as long as that day is within the 35 recomputed days; a first sign-in more than 35 days after the account was made is never counted.
- **Active people** (`active_people`) · distinct people who that day did at least one of:
  - created a sleep row: started a sleep or added one (`sleep_sessions.created_by_id`, on the day of `created_at`);
  - wrote a comment (`comments.author_id`);
  - asked the chatbot (`chat_messages.user_id` where `role = 'user'`).
- **Active people, 7 days** (`active_people_7d`) · distinct people active on that day **or on the 6 UTC days before it**, each counted once. Someone active on day 1 only is counted on days 1 to 7 and not on day 8.
- **Sleeps logged** (`sleeps_logged`) · rows of `sleep_sessions` created that day, by the day the row was **created**, not the day of the sleep. **Not counted:** ending a sleep (WAKE UP), editing or deleting one. **A file import counts every imported sleep as logged on the day of the import**, so an import shows as a spike. A sleep logged and deleted before the next run is gone from the count.
- **Comments written** (`comments_written`) · rows of `comments` created that day.
- **Chat questions** (`chat_questions`) · rows of `chat_messages` with `role = 'user'` created that day.
- **People who asked** (`chat_askers`) · distinct people who asked at least one chat question that day.

Stored in `metrics.chat_answers`, one row per day, environment and **step**:

- **Chat answers by step** (`answers`, `step`) · rows of `llm_calls` created that day, by `llm_calls.step`: the name the chatbot's code gives the step that answered. Today the chatbot writes `chat` (an answer), `fallback` and `emergency`; the ladder's steps (`data`, `faq`, `cache`, `rag`, `no_sources`) appear by themselves when the chatbot writes them. **An `emergency` answer is counted as `chat`**, so the word `emergency` is never returned or stored, in production and in staging: with two or three families, "one emergency answer on that day" would be a health event of a family Yotam knows. It is folded inside the function; the collector folds it once more and the row model refuses the value. The answer is still one answer, and its question one chat question. **This keeps the label out, not the number.** An emergency reply is given without calling an LLM, and dashboard 3 stores each day's LLM calls (`metrics.llm_usage`). So for a day, *chat answers minus LLM calls* (or *chat questions minus LLM calls*) is the number of "emergency answers, or answers given when every provider failed"; on a day without a `fallback` that is the emergency answers. No way of folding hides this; only not collecting production's chat numbers would. Who can do the subtraction: Yotam, and the agents on staging. Yotam accepted this on 21 Dec 2026 and kept the folding ([decision 0022](decisions/0022-people-counts-through-counting-functions.md)). A step that hasn't the shape of a label (§1) is counted as `other`, also inside the function. A day with no answer has no row.

Rules for all of them:

- **A day is the UTC day** of the row's `created_at` (§1): 23:59 UTC and 00:01 UTC are different days. Not the sleep day.
- **The demo is counted like everything else** (Yotam's answer on #402, 21 Dec 2026; [decision 0022](decisions/0022-people-counts-through-counting-functions.md)). This departs from issue #383's point 5, which left the demo out. People testing on staging do real things with the demo accounts, and Yotam wants those in the counts. So a demo baby's sleeps, comments, chat questions and chat answers count, and its two accounts count as new sign-ups and as active people. The functions read neither `babies` nor `baby_members`. Production has no demo baby, so production's numbers are not affected.
  - **What this means for reading staging's (`dev`) numbers:** the daily demo refresh (`demo-refresh.yml`, about 05:23 UTC) adds the last night's generated sleeps in the demo parent's name. So on staging, **every day shows at least 1 active person and a handful of sleeps logged even when nobody opened the app**, and the 7-day count never falls below 1. The day the demo is set up or refilled from scratch shows about 90 days of sleeps as one spike. That spike gets a little smaller every day while its day is still recomputed (35 days), because the refresh deletes the demo's oldest day. Comments, chat questions and chat answers on staging are always someone's real action (the refresh writes none), and so is a second active person.
  - **A sleep logged by hand on Demo Baby is not counted.** The same refresh first **deletes every sleep on Demo Baby that it didn't generate itself** (and a sleep left running), so each morning starts clean (`services/demo.py`, `refresh`); a comment written on such a sleep is deleted with it. It runs at 05:23 UTC; the collector counts yesterday at 06:10 UTC, from the rows that still exist. So a sleep a tester logged on Demo Baby yesterday is gone before it is counted, and Demo Baby's "sleeps logged" is the refresh's own sleeps only. (Only if the refresh didn't run that morning would such a sleep be counted.)
  - **What a tester on the demo does show as:** their chat questions and the chatbot's answers, and their comments on the baby or on a generated sleep. As a person: nothing new if they signed in as the demo parent, which the refresh already makes active every day; the demo consultant shows as a second active person on a day it commented or asked the chatbot.
  - **Testing on any other staging baby is counted in full**: sleeps, comments, chat and the person. Whether the demo's hand-logged sleeps should be counted too (the collector running before the refresh, or the refresh keeping what people logged) is a question to Yotam in #402 that doesn't hold the merge.
- **A row whose user link is empty** (the account was deleted; see the next point) counts as an interaction and not toward active people or people who asked.
- **Deleted accounts and babies.** The counts are recomputed from the rows that exist at each run.
  - **What deleting an account does today.** The user's row goes; every row that pointed to it stays with an empty link: their sleeps (`created_by_id`), their comments (`author_id`) and **their chat questions** (`chat_messages.user_id` is `ON DELETE SET NULL`, as the others). So in the recomputed 35 days that person is no longer a new sign-up, an active person or a person who asked, while their sleeps, comments **and chat questions are still counted** as interactions: a day can show "1 chat question, 0 people who asked". The chat answers (`llm_calls`) stay too.
  - **What would change with [PRD 0001](prd/0001-39-account-deletion.md)'s account deletion**, once it is built: it deletes the person's chat explicitly, so their chat questions would drop out of the recomputed 35 days as well (`chat_questions` goes down; whether `chat_answers` goes down depends on whether that deletion also removes their `llm_calls` rows). Sleeps and comments would stay counted as today.
  - **A deleted baby** takes its sleeps, comments and chat messages with it: they drop out of the recomputed days. Its chat answers stay (`llm_calls.baby_id` becomes empty) and are still counted.
  - **Days older than 35 days keep the numbers stored at the time**, which still include that person as "1 of the active people that day": daily usage counts, with no name or id. Yotam's answer (#402, 21 Dec 2026): the old counts are kept, with no time limit. What must be written down before account deletion ships ([PRD 0001](prd/0001-39-account-deletion.md)'s data table and the privacy policy) is in #404.
- **Not here:** per-person or per-family numbers; "families still logging after 2 weeks" as a number of its own (read it from the 7-day line); sleep numbers; tokens (dashboard 3).

On the dashboard (30 days): new sign-ups per day; active people that day and in 7 days; interactions by kind, each its own line; chat questions and people who asked; chat answers by step; and four totals for the period shown.

#### What the login can reach for these counts

**No new right on any table** ([decision 0022](decisions/0022-people-counts-through-counting-functions.md): Yotam chose counting functions over column grants). [Decision 0021](decisions/0021-production-login-reach-and-secrets.md) stays exactly true: on production the `metrics_reader` login still reads four columns of `llm_calls` and nothing else, with its one policy. For these counts it gets one more thing, on production and on staging alike: **the right to call three functions**.

- **Where they are:** a schema of their own, `metrics_counts`, in each app database. Not `public`, so Supabase's Data API (the one the phone app's key could reach) doesn't serve it. **Don't add `metrics_counts` to "Exposed schemas"** in Supabase's API settings.
- **What they are:** `interaction_daily(first day, last day)` returns one line per finished UTC day with seven numbers; `chat_answers(first day, last day)` returns a day, a step name and a number; `version()` returns a number. Nothing else can come out: no id, no text, and no time of day (only finished days are returned, at most 100 per call, and a date like `infinity` is refused). A step name is `chat`, `fallback`, another short label the chatbot's code wrote, or `other`.
- **How they can count without the login reading the tables:** the two that count are `SECURITY DEFINER` functions: each runs with the rights of whoever created it, not of whoever calls it. Yotam creates them in Supabase's SQL editor, as `postgres`, which owns the app's tables. `version()` reads nothing and runs with the caller's rights.
- **A mistake in these functions is a mistake made with `postgres`'s rights**, which can read and change everything. So **every change to `reader_counts.sql` is a flagged change with a security review, even a one-word one** (the file says so at its top). The first version shows why: its `search_path` was empty, which lets Postgres look in the *caller's* temporary schema first for type names, so the read-only login could have made a function run its own code as `postgres`. The review found it before any SQL was run anywhere. Now each function has `SET search_path = pg_catalog, pg_temp` (the temporary schema last), every type inside is written `pg_catalog.…` and every table `public.…`, there is no SQL built from text, and a test performs that attack as the login and checks it does nothing.
- **Who may call them:** `metrics_reader` only. The right is taken from `PUBLIC` (every login) and, by name, from Supabase's `anon`, `authenticated` and `service_role`.
- **What the login can learn by calling them, beyond what the collector asks:** it may choose the days. So: the same seven counts and the answers per step, for **any finished** day since the app began (100 days per call), not only the last 35; never today's. Still counts per day. With two or three families a daily count says a lot (on a day with one active person, that count is that person's day), which is why the numbers are kept off public places; it never says who, at what hour, or about which baby.
- **Who can use the login** is unchanged from [decision 0021](decisions/0021-production-login-reach-and-secrets.md): whoever can push a branch to the repository can reach what the login can reach. That is now the four `llm_calls` columns, the catalog sizes, and these daily counts.
- **If the tables were ever hidden from the functions' owner** (row level security is on with no policy; an owner reads its tables all the same, but not if the tables are owned by someone else or row security is forced on the owner), every count would be zero with no error. The functions check this first and **refuse to count**; the source fails with "the counting functions refused to count…" and the stored rows stay.
- **The collector checks before it counts** (`require_counting_functions`) and fails with its own words, keeping the earlier rows: "the counting functions are missing" (the schema or any of the three), "this login may not call the counting functions" (the schema or any of the three is closed to it), or "the counting functions are version N, the collector expects M". Each ends with what to run.
- **Changing a definition** now means changing SQL that Yotam runs: edit `reader_counts.sql` (with a security review, see above), raise the number in `version()` and `COUNTS_VERSION` (`app_interaction.py`) together, and after the merge run the `--add` SQL again in both projects. Until then the two sources of that project are red with the "version" message and nothing is overwritten with numbers of the old definition.
- **Agents on staging can read production's counts about people** (they sit in staging's `metrics` schema, like every production count: [decision 0020](decisions/0020-agents-see-production-counts.md)). These are the first production counts that are about people rather than tokens or megabytes.
- **The alternative that was not built** (column grants and policies on six tables, so the login could read which account wrote for which baby and when) is described in #402 and in decision 0022.

The SQL: `reader_production.sql` and `reader_staging.sql` hold everything for a database where the login doesn't exist yet (the login, #382's grant, and the counting functions). `uv run baby-sleep metrics-reader-sql prod --add` (or `dev --add`) prints only the counting functions and the right to call them, for a project where #382's SQL already made the login: it doesn't touch the password or any table right, stops with a clear message where the login doesn't exist, and may be run again at any time (it replaces the functions). Each ends with the same check query ("everything the login can reach beyond the list": expect no rows), which since #383 also lists any other function the login may call that runs with its owner's rights, anyone else who may call the counting functions, a counting function that is missing or not as created (another `search_path`, another owner than the app tables' owner, `version()` running as its owner), and any group the login belongs to. `--remove` takes the functions and their schema away with the login.

## 4. Changing a definition

1. Edit the entry above (Yotam, or a PR).
2. The collector's code and the dashboard file follow in the same PR, or in an issue that links the change.
3. The collector recomputes the last 35 days (agent tokens: 400) at its next run, so recent days follow the new definition; older days keep the old one (say so in the entry when it matters).
