# 0022: Production's counts of people come from counting functions that return daily counts only

- **Date:** 2026-12-21 · **Decided by:** Yotam
- **Track:** app
- **Status:** accepted
- **Came from:** PR #402 (issue #383), "Needs your OK" questions 1, 2, 3 and 6, after its security and privacy reviews

## Context
The "User interaction" dashboard needs, per day, how many people signed up and were active and how many sleeps, comments and chat questions were created, for production too. Counting that needs user ids and the times of each row. [Decision 0021](0021-production-login-reach-and-secrets.md) lets the collector's login (`metrics_reader`) read four columns of `llm_calls` that hold no user, baby or text, and says any wider grant is a new question. The login's connection string is a repository secret, usable by any workflow on any pushed branch.

## Options
1. **Column grants and policies** on six tables. Good: nothing new in production but grants; a definition changes in the repository only. Bad: the login could read, row by row, which account wrote for which baby and when: who is a consultant, who has a pending invitation, night wakings, when each parent is awake.
2. **Counting functions:** functions in production, in a schema of their own, that run with their owner's rights and return only counts per finished day; the login may call them and gets no right on any table. Good: the database itself enforces "only counts leave production". Bad: new objects in production; the counting rules live in SQL that Yotam runs; a mistake in such a function is a mistake made with `postgres`'s rights.
3. **Don't collect production's counts of people.** Nothing in production, and no dashboard about the first families.

## Decision
Option 2. For these columns the difference between "the code keeps to counts" and "the database keeps to counts" matters, and Yotam accepted the cost of running SQL again when a definition changes.

- The functions live in the schema `metrics_counts` of each app database (`src/baby_sleep/project_metrics/reader_counts.sql`). Only `metrics_reader` may call them. Its rights on tables stay exactly those of decision 0021.
- They return finished UTC days only (never today's), at most 100 days per call: a day, a step name and numbers. No id, no time of day, no text.
- **An `emergency` chat answer is counted under `chat`**, so the word is never returned or stored. Yotam accepted that the number can still be worked out for a day (chat answers minus LLM calls is "emergency answers, or answers given when every provider failed"): only he and the agents on staging see these tables.
- **The demo baby and its accounts are counted like any other** (this departs from issue #383's point 5): people testing on staging do real things with them. Production has no demo baby. What this delivers today is less than "everything a tester does": see the consequence about the refresh below.
- The stored days older than the 35 recomputed days keep their numbers after an account is deleted, with no time limit: daily usage counts, with no name or id. What must be written down before account deletion ships is in #404.

## Consequences
- **Every change to `reader_counts.sql` is a flagged change with a security review, even a one-word one.** The first version shows why: its `search_path` let the read-only login run its own code with the owner's rights; the review found it before any SQL was run anywhere. The rules that must hold are at the top of the file, and tests check them (one performs that attack).
- A change of definition means: change the file, raise `version()` and `COUNTS_VERSION` together, and after the merge Yotam runs the `--add` SQL again in both projects. Until then that project's two sources are red and their stored rows stay.
- Production's counts about people sit in staging's `metrics` schema, where agents can read them ([0020](0020-agents-see-production-counts.md)). They are the first production counts about people.
- On staging the daily demo refresh shows as 1 active person and a few sleeps every day ([PROJECT_METRICS.md](../PROJECT_METRICS.md#user-interaction-dashboard-4)).
- **A sleep logged by hand on the demo baby is not counted:** the refresh (05:23 UTC) deletes every demo sleep it didn't generate, with the comments on it, before the collector counts the day (06:10 UTC). A tester on the demo shows as chat questions and answers, and as comments on the baby or on a generated sleep. Testing on any other staging baby is counted in full. Changing this (the collector before the refresh, or the refresh keeping what people logged) would be a follow-up, asked of Yotam in #402.
- `metrics_counts` must never be added to the schemas Supabase's Data API serves.

## When to revisit
More than a handful of families use the app (a daily count then says less about one family, and the emergency subtraction matters less or more depending on who sees the dashboards); someone other than Yotam and the agents gets to see these tables; the functions need to read another table; or running SQL by hand for each change of definition becomes a burden.
