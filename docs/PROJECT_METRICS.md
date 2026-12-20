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
- **Labels hold only their fixed list** (#380): each label column has a database CHECK listing its values (`kind IN ('bug', 'feature', 'chore', 'analysis')`), and every `environment` column has `CHECK (environment IN ('prod', 'dev'))` (the test fails on a table without it). The collector's tests also read the **values** stored in every label column and fail on one that looks like an email, a UUID, a long number or free text (`label_value_problems` in `project_metrics/schema.py`).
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

- **metrics schema version** · the highest version of `schema.sql` applied to staging; 1 since #379, 2 since #380 (`code_changes`), raised by each slice that adds a table. If the dashboard shows it, Grafana's data source, its login and the schema all work · `schema.sql` itself · `metrics.schema_version.version` (with `day`, the UTC day it was first applied) · #379.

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
_Slice 3 (#381)._

### Usage by service (dashboard 3)
_Slice 4 (#382)._

### User interaction (dashboard 4)
_Slice 5 (#383)._

## 4. Changing a definition

1. Edit the entry above (Yotam, or a PR).
2. The collector's code and the dashboard file follow in the same PR, or in an issue that links the change.
3. The collector recomputes the last 35 days at its next run, so recent days follow the new definition; older days keep the old one (say so in the entry when it matters).
