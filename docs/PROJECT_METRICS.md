# Project metrics: what each number on the project dashboards means

The project dashboards in Grafana show how the **project** is running (agent tokens, code changes, free-tier use, how the app is used), by day, for Yotam only. Parents and consultants never see them. This page is their **business definitions**, the way [SLEEP_METRICS.md](SLEEP_METRICS.md) is for sleep numbers: every number on every dashboard is defined here in plain words, with where it comes from and where it is stored.

**Yotam may change any definition here.** The collector and the dashboards follow this page: a PR that adds or changes a metric changes this page in the same PR (the reviewer checks it), and a change Yotam makes here becomes an issue for the collector to follow.

Feature: #376, [PRD 0004](prd/0004-376-project-dashboards.md). Built in six slices; this page grows with each one.

```
production DB ─┐  read-only, counts per day only (slices 4-5)
staging DB    ─┼─► daily collector (GitHub Actions, ~06:10 UTC, slice 2) ─► staging DB, schema `metrics`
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
- **Small numbers:** with two or three families, "2 active" still says something about known people. So only Yotam's Grafana account sees the dashboards; none is shared by public link or snapshot.
- **A missing day** is a gap on a chart, not a zero, unless the definition says the source always answers (then a day with nothing is a real zero).
- **Recomputed, not added up:** each collector run replaces the last 35 days it can recompute, so running twice gives the same rows and a missed day is filled the next day (slice 2).

## 2. Where the numbers live

- **Staging database, schema `metrics`** (never production, [decision 0020](decisions/0020-agents-see-production-counts.md)). Created by [`src/baby_sleep/project_metrics/schema.sql`](../src/baby_sleep/project_metrics/schema.sql), outside Alembic: no app model, no migration. The collector applies it at the start of each run ("create if missing").
- **Logins** (set up once by Yotam, [SETUP.md "Project dashboards"](SETUP.md#project-dashboards-grafana)):
  - `metrics_collector` owns `metrics`: creates its tables and writes them. No right on the app's tables.
  - `metrics_grafana` may only read `metrics`, nothing else, never write. It is the login of Grafana's data source `baby-sleep-metrics`, through Supabase's session pooler.
- **Dashboards:** JSON files in [`grafana/dashboards/`](../grafana/dashboards/), copied to Grafana's folder "Baby Sleep project" by `uv run baby-sleep grafana-dashboards` (the files win over hand edits). Grafana reads the numbers live from `metrics` each time a dashboard opens.

## 3. The metrics

Each entry: **name** · what it counts, in plain words · source · stored in (table.column) · added in.

### Connection check (dashboard "0. It works")

- **metrics schema version** · the highest version of `schema.sql` applied to staging; 1 since #379, raised by each slice that adds a table. If the dashboard shows it, Grafana's data source, its login and the schema all work · `schema.sql` itself · `metrics.schema_version.version` (with `day`, the UTC day it was first applied) · #379.

### Code changes (dashboard 2)
_Slice 2 (#380)._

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
