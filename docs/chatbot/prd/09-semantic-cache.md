# Module 09: Semantic cache (optional)

- **Phase:** 2 The chat pipeline · **Release:** none, optional ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** not started
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 9](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 2, 4, 6, 8, 13 · **Needed by:** none
- **Flagged areas** (DEVELOPMENT.md §2): database (a new table), deleting data (expiry)

## Problem
Many parents ask the same general question in different words, and each one costs an LLM call. A **semantic cache** stores a checked answer and returns it for a new question with the same meaning. Most answers use the baby's data and can't be reused. Build this only when the dashboard of [Module 13](13-cost-controls.md) shows many repeated general questions.

## What exists today
- `src/baby_sleep/llm/ladder.py`: an in-memory `SemanticCache` that no code path uses. Its `age_band()` groups ages as 0–4, 4–8 and 8–12 months, and 4–8 crosses the planner's 6-month line (review R6).
- Only a design: the `kb.answer_cache` table and `chat/cache.py` (new file).

## User stories
- As the builder, I want repeated general questions to cost one LLM call, so that the free tier lasts longer.

## What the parent sees
Nothing new. A cached answer looks like a written one; the parent gains a faster reply.

## Acceptance criteria
- **Given** a general answer that passed every check of [Module 8](08-context-writer-checks.md), **when** the question is asked again in other words for the same age band, **then** `llm_calls` shows 1 writer call for the 2 questions.
- **Given** a question that used the baby's data, or an answer that failed a check, **when** the turn ends, **then** nothing is stored.
- **Given** a stored answer for one age band, **when** a baby in another band, or with no known age, asks it, **then** there is no hit (review R6).
- **Given** a set of near-miss question pairs, **when** lookup runs, **then** at least 99% of hits are correct matches (review pass bar).
- **Given** 50 synthetic questions with a name, a date or a baby's number, **when** each is stored, **then** none of those details is in the table (review R12).

## Safety and privacy
- Age bands come from the one function shared with the planner, and age is a hard filter (review R6).
- The cache holds no family details: the redacted question, the answer and source ids, with no user id or baby id (review R12).
- No new data leaves the app. Entries expire when the corpus or model changes, and after a time limit (the plan suggests 90 days).

## Not in this module
The checks: Module 8. Hebrew versions: [Module 10](10-hebrew-translation.md). The nightly job that deletes expired entries: Module 13.

## Slices
1. The table, `chat/cache.py`, and the refusal tests.
2. The near-miss set and the threshold, picked on one half and reported on the other (review R10).
3. Lookup after the router, for general questions only, and expiry.

No LangChain, LangGraph or LangSmith step.

## Open questions
- How many repeated general questions make this worth building. Recommended: decide from the Module 13 dashboard (D11).
- The cache in `llm/ladder.py`. Recommended: mark the ladder as replaced and don't build on it (D8).

## How we'll know it worked
The cache hit rate and the LLM cost per active parent on the Module 13 dashboard, before and after.

## Change log
- 23 Dec 2026: draft
