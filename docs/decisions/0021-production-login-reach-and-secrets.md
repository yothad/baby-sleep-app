# 0021: The production metrics login may read four columns of `llm_calls`, row by row; its secret is a repository secret

- **Date:** 2026-12-21 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted
- **Came from:** PR #397 (issue #382), "Needs your OK" questions 8 to 11, raised by its security and privacy review

## Context
The daily collector reads production with a read-only login, `metrics_reader`, to count LLM use per day ([0020](0020-agents-see-production-counts.md)). The review found two gaps between the rule "only daily totals leave production, and no agent reads production" and what the setup enforces: the database lets the login read rows, not only totals, and GitHub gives the login's connection string to any workflow on any pushed branch.

## Options
1. **Accept as built:** the login reads four columns of every `llm_calls` row, and the connection strings are repository secrets. Good: no further object in production, nothing more to set up. Bad: "daily totals only" and "no agent reads production" are rules the code and the agents follow; nothing enforces them.
2. **Enforce both:** a view in production holding only daily totals, and a GitHub environment limited to `dev` for the secrets. Good: the database and GitHub enforce the rules. Bad: one more object in production that must stay closed to Supabase's Data API; environments may not be free if the repository turns private.

## Decision
Option 1. What the login can reach holds no user, baby or text, and Yotam accepted it knowing the list below.

- The login may read `created_at`, `model`, `input_tokens` and `output_tokens` of every `llm_calls` row. Like any Postgres login it can also read every table's approximate row count and size. The collector asks for totals per day and model only.
- The five secrets of the collector are repository secrets. So "production is never read by an agent directly" is a rule the agents follow: a workflow on any pushed branch could use the login.
- Render's running hours and bandwidth of the production service, per day, are among the totals agents may see in staging's `metrics`.
- Sharing is turned off in Grafana before the production secret is added; nothing in the code checks it.

## Consequences
- [PROJECT_METRICS.md](../PROJECT_METRICS.md#usage-by-service-dashboard-3) and `src/baby_sleep/project_metrics/reader_production.sql` carry the exact grant; any wider grant is a new question for Yotam. (Asked for the counts of people in #402: the answer was no wider grant, counting functions instead, [decision 0022](0022-people-counts-through-counting-functions.md).)
- Agents never write a workflow that uses the production secret for anything but the collector.

## When to revisit
More than a handful of families use the app (call times then say more about people), the repository gets outside contributors with push rights, or the login needs another table.
