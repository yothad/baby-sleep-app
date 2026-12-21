# Project metrics: what each number on the project dashboards means

The project dashboards in Grafana show how the **project** is running (agent tokens, code changes, free-tier use, how the app is used), by day, for Yotam only. Parents and consultants never see them. This page is their **business definitions**, the way [SLEEP_METRICS.md](SLEEP_METRICS.md) is for sleep numbers: every number on every dashboard is defined here in plain words, with where it comes from and where it is stored.

**Yotam may change any definition here.** The collector and the dashboards follow this page: a PR that adds or changes a metric changes this page in the same PR (the reviewer checks it), and a change Yotam makes here becomes an issue for the collector to follow.

Feature: #376, [PRD 0004](prd/0004-376-project-dashboards.md). Built in six slices; this page grows with each one.

```
production DB ─┐  read-only, counts per day only (slices 4-5)
staging DB    ─┼─► daily collector (GitHub Actions, ~06:10 UTC, #380) ─► staging DB, schema `metrics`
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
- **Never stored:** ids of any row (user, baby, sleep, session), emails, names, phone numbers, access tokens, birth days or any other date than `day`, sleep times, chat or comment text, or any other free text. A test (`tests/test_project_metrics_schema.py`, "the privacy test") reads every column of every table, view and materialized view in `metrics` from Postgres's own catalog, and fails if:
  - a column is anything but the four kinds above (a `date` not named `day` included);
  - its name is `id` or ends in `_id`;
  - its name contains `user`, `baby`, `email`, `name`, `text`, `content`, `note`, `person`, `parent`, `consultant`, `member`, `family`, `account`, `phone` or `token`. The one exception is the whole word `tokens` (a count of LLM tokens, as in `input_tokens`).

  A count of people is named for what it counts (`active_people`, `new_signups`), never with one of the words above.
- **Labels hold only their fixed list** (#380): each label column has a database CHECK listing its values (`kind IN ('bug', 'feature', 'chore', 'analysis')`), and every `environment` column has `CHECK (environment IN ('prod', 'dev'))` (the test fails on a table without it). Two labels have no fixed list, because a new agent or model appears by itself: the agent **role** and the **model** of `agent_tokens` (#381). Their CHECK holds them to the shape of a label instead (letters, digits and `. _ : / + -`, at most 40 characters, never a space, `@`, a line break or 8 digits in a row), and anything else is written as `other`: by the script before a record is published, and again by the collector before a row is stored. The collector's tests also read the **values** stored in every label column and fail on one that looks like an email, a UUID, a long number or free text (`label_value_problems` in `project_metrics/schema.py`).
- **Small numbers:** with two or three families, "2 active" still says something about known people. So only Yotam's Grafana account sees the dashboards; none is shared by public link or snapshot.
- **A missing day** is a gap on a chart, not a zero, unless the definition says the source always answers (then a day with nothing is a real zero).
- **Recomputed, not added up:** each collector run replaces the last 35 days it can recompute, so running twice gives the same rows and a missed day is filled the next day (#380; `tuning.METRICS_RECOMPUTE_DAYS`).

## 2. Where the numbers live

- **Staging database, schema `metrics`** (never production, [decision 0020](decisions/0020-agents-see-production-counts.md)). Created by [`src/baby_sleep/project_metrics/schema.sql`](../src/baby_sleep/project_metrics/schema.sql), outside Alembic: no app model, no migration. The collector applies it at the start of each run ("create if missing").
- **Logins** (set up once by Yotam, [SETUP.md "Project dashboards"](SETUP.md#project-dashboards-grafana)):
  - `metrics_collector` owns `metrics`: creates its tables and writes them. No right on the app's tables.
  - `metrics_grafana` may only read `metrics`, nothing else, never write. It is the login of Grafana's data source `baby-sleep-metrics`, through Supabase's session pooler.
- **Dashboards:** JSON files in [`grafana/dashboards/`](../grafana/dashboards/), copied to Grafana's folder "Baby Sleep project" by `uv run baby-sleep grafana-dashboards` (the files win over hand edits). Grafana reads the numbers live from `metrics` each time a dashboard opens.

## 3. The metrics

Each entry: **name** · what it counts, in plain words · source · stored in (table.column) · added in.

### Connection check (dashboard "0. It works")

- **metrics schema version** · the highest version of `schema.sql` applied to staging; 1 since #379, 2 since #380 (`code_changes`), 3 since #381 (`agent_tokens`), raised by each slice that adds a table. If the dashboard shows it, Grafana's data source, its login and the schema all work · `schema.sql` itself · `metrics.schema_version.version` (with `day`, the UTC day it was first applied) · #379.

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

How many tokens Claude Code used on this repository per UTC day, per **agent role** and per **model**, and what they would cost at list price: to judge whether the model and effort chosen per agent are worth it. Source: the **usage records** posted as comments on issue [#344](https://github.com/yothad/baby-sleep-app/issues/344), read by the collector through GitHub's REST API. Stored in `metrics.agent_tokens`, one row per day, **session kind**, **role** and **model**. Added in #381. Code: `scripts/night_usage.py` (writes the records), `project_metrics/agent_tokens.py` (reads them).

**A usage record** is a block of JSON in a comment, written by `scripts/night_usage.py` from the session's own transcript files. It holds, per agent role and model: the number of API messages, the token counts, the list-price cost and the effort; and for the whole record its start and end time and a session label. It holds **counts and labels only**: never a prompt, an answer, a file's content or a transcript line. The role and the model are held to the label rule of §1 before the record is written (anything else becomes `other`), and the effort to its known values (`low`, `medium`, `high`, `xhigh`, `max`, `not recorded`, else `other`). Two kinds:

- **nightly** (`kind: night_usage`): one agent cycle, from the cycle's start to its last message. Posted by the cycle itself (`.claude/commands/agent-cycle.md` step 7), with a table and the comparison with the night before. This kind also lists the task label the orchestrator gave each agent ("Build #12"), for the nightly report; the collector doesn't read them.
- **interactive** (`kind: session_usage`): one other Claude Code session, whole, from its first message to its last. No task labels. **Not posted automatically yet** (see "Which sessions leave a record" below).

How a record is counted:

- **Day** (`day`): the UTC day the session or cycle **started** (the record's `since`). All of it is counted on that day: a cycle that starts at 23:42 UTC and runs until 03:00 is on the day of 23:42.
- **Session kind** (`session_kind`): `nightly` or `interactive`, from the record's kind.
- **Role** (`role`): the agent that sent the messages: `orchestrator` is the main session (in an interactive session, the Claude that Yotam talks to); the others are the subagents by their type (`developer`, `qa`, `reviewer`, `spec`, `general-purpose`, …).
- **Model** (`model`): the model id the API reported (`claude-opus-5-5`); a release date at the end of an id (`-20250929`) is dropped.
- **Counted once.** The same interactive session posted again (it was resumed and ended again) or the same cycle posted twice (same start time) is one: the record that ends last is used. A cycle is told by its start time; two nightly records with different start times that overlap in time and share a session (step 7 run twice with a different `--since`) are one cycle too, and the one that ends last is used. A session that ran a nightly cycle is already in the cycle's record (which lists its sessions' labels), so that session's own record is left out **whole**: whatever happened in that session outside the cycle's window is never counted.
- **Whose records count:** only comments by the repository's owner, members and collaborators, as for the review rounds above. The nightly script reads "last night" from #344 under the same rule, and copies nothing of an earlier record into tonight's comment as it is (times are parsed and written again, names go through the label rule).
- **What a record's comment looks like:** it starts with the record's marker (`<!-- night-usage v1 -->` or `<!-- session-usage v1 -->`) and holds exactly one fenced block, the `json` record, at its end. Any other comment is skipped, and so is a record that is malformed: broken JSON, a second block, a missing or negative count, a count above 10^12 or a cost above $100,000 for one role and model, a time without a zone or outside 2026 to 2100, a session label that isn't 16 hex characters. The run doesn't fail.
- **Session label:** the first 16 characters of the SHA-256 of Claude Code's session id. It tells two records of one session from two sessions without publishing the id. It is in the record on GitHub only; it is never stored in `metrics`.
- **A day with no record has no row**, and the charts show a gap, not zero: no record means "not recorded", not "no tokens". On a day that has a record, a role or model that isn't in it is a real zero.

The numbers (per day, session kind, role and model; each a sum over that day's records):

- **Messages** · API messages (one per answer of the model; a message Claude Code logs twice is counted once) · `agent_tokens.messages`.
- **Input tokens** · tokens sent that were not read from or written to the cache · `agent_tokens.input_tokens`.
- **Cache read tokens** · tokens of the prompt read from the cache (the largest count by far, and the cheapest) · `agent_tokens.cache_read_tokens`.
- **Cache write tokens** · tokens written to the cache, 5-minute and 1-hour writes together · `agent_tokens.cache_write_tokens`.
- **Output tokens** · tokens the model wrote, **thinking included** · `agent_tokens.output_tokens`.
- **Thinking tokens** · the part of the output that was thinking. Already inside output tokens: never added to it again · `agent_tokens.thinking_tokens`.
- **Total tokens** · input + cache read + cache write + output · `agent_tokens.total_tokens`. This is the number on the token charts.
- **List-price cost** · what those tokens would cost in US dollars at the public price per million tokens of each model (the table `PRICES` in `scripts/night_usage.py`, from the pricing page on 17 Dec 2026; a 1-hour cache write costs more than a 5-minute one). **Not what is paid**: a subscription pays a flat fee. It is the way to compare roles and models on one scale. Messages on a model with no known price count in tokens and add 0 to the cost · `agent_tokens.list_cost_usd`.

On the dashboard: total tokens per day by role and by model, the same pair for list-price cost, and nightly against interactive; the **Sessions** switch at the top limits the first two pairs to nightly, interactive or both.

**Which sessions leave a record** (#381):

- **Nightly cycles: yes**, from the first cycle that runs after #381's merge and posts on #344 (it has no comment yet, so the dashboard starts empty).
- **Interactive sessions: not by themselves yet.** The record can be made and posted by hand at the end of a session: `python3 scripts/night_usage.py --session-transcript ~/.claude/projects/<project>/<session>.jsonl --comment comment.md`, then `gh api repos/yothad/baby-sleep-app/issues/344/comments -F body=@comment.md`. Posting it automatically when a session ends (a session-end hook in `.claude/settings.json`) is the second half of #381, issue #394, in its own PR because it changes the agents' rules.
- **Never:** a cloud session that ended before its record was posted (its files are wiped); the claude.ai chat and any Claude outside Claude Code; sessions on other repositories; everything from before the records started; a session or cycle that started more than 35 days before its record was posted.
- A session that runs over several days is counted whole on its first day.

### Usage by service (dashboard 3)
_Slice 4 (#382)._

### User interaction (dashboard 4)
_Slice 5 (#383)._

## 4. Changing a definition

1. Edit the entry above (Yotam, or a PR).
2. The collector's code and the dashboard file follow in the same PR, or in an issue that links the change.
3. The collector recomputes the last 35 days at its next run, so recent days follow the new definition; older days keep the old one (say so in the entry when it matters).
