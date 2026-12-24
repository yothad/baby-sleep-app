# Module 13: Cost controls

- **Phase:** 4 Launch · **Release:** Launch ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** partly (a daily question limit and a cost log)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 13](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 2, 3 (and every module that makes an outside call) · **Needed by:** 14
- **Flagged areas** (DEVELOPMENT.md §2): database (prices, new log columns), env vars, deploy/CI (a scheduled job), deleting data (the job deletes expired rows), outside services

## Problem
Yotam doesn't know what an active parent costs per day, and nothing stops spending if a bug calls the LLM in a loop. The plan's "done when" is one query; it sets no budget and no cap (review R11). The existing limit also has a safety fault, described below.

## What exists today
- `chat_messages_per_day` (default 30) in `src/baby_sleep/config.py`. The check is `_check_daily_limit` in `src/baby_sleep/routers/chat.py`, not in `services/rate_limit.py` as the plan says.
- The limit counts every saved question in the last 24 hours, and it runs before the chatbot. So a parent who is over the limit and sends an emergency message gets "Daily chat limit reached" (HTTP 429) and not the emergency reply. This was read in the code, not run.
- `llm_calls` already has `cost_usd`, `input_tokens`, `output_tokens` and `latency_ms`. Prices come from the `LLM_PRICES` setting; there is no `model_prices` table.
- `llm_calls` holds one row per answer. A retry's tokens are added into that row. Cached tokens (input tokens the provider served from its prompt cache) are kept only inside `chat_traces.check`.
- `jobs/nightly.py` doesn't exist (new file). The scheduled workflows that exist use staging secrets, except `project-metrics.yml`, which reads four columns of production `llm_calls` under decision records 0020 and 0021.

## User stories
- As a parent, I want a kind message when I reach the limit, and I want emergencies and questions about my log to still work.
- As the builder, I want one query for yesterday's cost per active user and the route that drove it.

## What the parent sees
- At the limit (the current text is "You've reached today's question limit. Please try again tomorrow."), proposed: "You've asked 30 questions today. You can ask again tomorrow. Questions about your log still work, and so do emergencies."
- At the daily spending cap (review), proposed: "The assistant is resting for today. Questions about your log still work."

## Acceptance criteria
- **Given** a parent who asked 30 questions that reached the writer today, **when** they ask the 31st, **then** it is refused with the limit message and no outside call is made (review, pass bar 13).
- **Given** that parent, **when** they send an emergency message or a pure data question, **then** they get the normal reply (plan: only writer and planner messages count).
- **Given** an eval run with a fake provider that counts calls, **when** the run ends, **then** every outside call (writer, retry, fallback, translation, groundedness check, intake, plan write, judge, query embedding) has one row in the call log with its route (review R1).
- **Given** the eval run, **when** median cost per answer or 95th-percentile response time is above its budget in `tuning.py`, **then** the run fails (review, pass bar 13). The budget values are an open question.
- **Given** today's logged cost has reached the daily cap, **when** any parent asks a question that needs the writer or planner, **then** no outside call is made and the cap message is shown (review, pass bar 13).
- **Given** yesterday's `llm_calls`, **when** the cost query runs, **then** it returns cost per active user and cost by route (the plan's "done when").
- **Given** a price change, **when** one row in `model_prices` is edited, **then** new calls use the new price and old rows keep their cost.

## Safety and privacy
- No quota, cap or budget may block the emergency reply or a referral. The emergency check runs before every limit.
- `llm_calls` holds no message text. Its rows stay after a user is deleted, unlinked from the user (PRD 0001 in `docs/prd/`).
- "Top 10 users by cost" reads user ids. Only Yotam runs it, on production, by hand, unless a decision record says otherwise.
- No production secret (database URL or LLM key) goes into GitHub Actions without a decision record. The existing production login may read four columns only (decision 0021).

## Not in this module
- Moving to a paid tier: [Module 14](14-privacy-launch.md).
- The judge that the nightly job runs: [Module 12](12-judge-consultant-review.md).
- Retention periods: Module 14. This module only runs the deletes.

## Slices
1. Quota fix: the safety check runs before the limit; only writer and planner messages count; the 31st-question test; the new message in English and Hebrew.
2. One log row per outside call, with route and cached tokens; the call-count test.
3. A `model_prices` table that replaces the `LLM_PRICES` setting.
4. Budgets on the eval run, and the daily spending cap.
5. The dashboard queries in a notebook: cost per active user, cost by route, context tokens per call, shortcut share, cached-token share, blocked answers.
6. `jobs/nightly.py` and its scheduled workflow, on staging first.
No LangChain, LangGraph or LangSmith step in this module.

## Open questions
- Budget values: cost per answer, response time, daily cap in dollars. Recommended: set them from the 2 Dec baseline run plus a margin, and record them in `tuning.py` (no decision id in the review).
- May the nightly job hold production secrets in GitHub Actions? Recommended: no, until a decision record names what it may read and write (no decision id in the review).
- Should "day" in the quota be the last 24 hours (as built) or a calendar day in the parent's timezone? No recommendation in the review.
- Could not be verified: how an answer served by the fallback provider is priced in `llm_calls`.

## How we'll know it worked
Each morning one query answers: what an active user cost yesterday, which route drove it, and how many questions were refused by the quota or the cap.

## Change log
- 23 Dec 2026: draft
