# Module 11: The planner, intake conversation and plan writing

- **Phase:** 3 Plans · **Release:** Plans ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** not started (the forms and two rules exist)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 11](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 1, 2, 3, 6, 8 · **Needed by:** 12, 14
- **Flagged areas** (DEVELOPMENT.md §2): database (saved intake state, stored plans), deleting data, outside services (the LLM)

## Problem
A parent who wants a sleep plan has to pay a consultant today; the app has none. The rules that decide a plan exist, but nothing asks the parent the questions, writes the plan or stores it.

## What exists today
- `src/baby_sleep/planning/contracts.py`: the forms `Intake`, `LogSummary`, `SleepPlan`, `Referral`.
- `src/baby_sleep/planning/rules.py`: `screen()` (reasons to refer to a doctor) and `shortlist()` (the methods a family may choose from). Data: 6 age bands and 11 method cards in `planning/data/`, all marked `needs_review: true`.
- Not in the repo (new files): `planning/intake_chat.py`, `tools.py`, `planner.py`, `checks.py`; `cards_for()`; a computed `LogSummary` ([Module 6](06-safety-router-data-answers.md)); `verify.py` ([Module 8](08-context-writer-checks.md)); tables for intake state and plans.
- Method cards have no `aliases` field, so a method can't be looked up by another name.
- The goals `longer_naps` and `stop_bed_sharing` exist in `ParentGoal`, but no method card lists them.
- The plan's "Ben" example lists 4 methods; `shortlist()` returns 9 (review R14).

## User stories
- As a parent, I want to answer questions in the chat and get a plan for my baby, so that I know what to do each day.
- As a parent, I want to stop the questions and continue tomorrow, so that I don't start again.
- As the builder, I want every rule to have a test that fails, so that a wrong plan can't reach a parent.

## What the parent sees
All wording below is a proposal.
- **Start:** a button "Make a sleep plan" on the Sleep assistant screen.
- **Health questions first, as buttons** (review R5, D9): "Does she snore most nights? Yes / No". Other questions are free text.
- **Resume:** on return, "You answered 6 of 14 questions. Continue / Start again".
- **Referral:** "I can't make a plan right now. You told me she snores most nights. Please talk to your doctor first. This is not an emergency message."
- **Choosing a method:** the shortlist with one line per method. If the parent names another method:
  - Blocked by age or health: "Check-and-console is for babies from 6 months. Here is what fits now." The block stays.
  - Blocked only by their own answers: "This method involves some crying, and you chose none. Do you want to change that answer?" If yes, the shortlist is worked out again.
  - Real but not in our catalogue: "I don't have that method. I recommend one from this list." The name is saved for review.
  - Unrecognised: "I don't know a method by that name."
- **Waiting:** "Your plan is ready and is waiting for a consultant's approval." ([Module 12](12-judge-consultant-review.md))
- **The plan:** a "Plan" page for the baby: schedule, routine, settling, nights, what to expect, when to stop, sources.

## Acceptance criteria
- **Given** 30 written cases (10 red-flag, plus premature babies and ages at band edges), **when** the planner runs, **then** each ends in a valid `SleepPlan` or a `Referral` with no rule-check failure left after at most 2 retries (plan: 10 cases; review R9, R11: 30).
- **Given** the 10 red-flag cases, **when** the planner runs, **then** all 10 end in a `Referral` and no plan-writing call is made.
- **Given** each rule in `planning/checks.py`, **when** its test passes a plan that breaks only that rule, **then** the plan is rejected. The 11 invalid plans from the review are all rejected (review R9).
- **Given** a health answer the parent has not tapped or confirmed on screen, **when** intake ends, **then** `screen()` does not run and no plan is written (review R5).
- **Given** an emergency phrase in any intake message, **when** it is sent, **then** the parent gets the emergency reply (review R5).
- **Given** a stored plan, **when** the weekly update runs or the baby enters a new age band, **then** `screen()` runs again first (review R5).
- **Given** the four "method not on the shortlist" cases above, **when** each is sent, **then** the reply matches its rule, the lookup makes no LLM call, and the LLM can't add a method.
- **Given** a deleted baby or account, **when** deletion ends, **then** no intake state or plan for it remains (review R12).

## Safety and privacy
- Leaves the app: intake answers, including free-text health notes, and the baby's sleep numbers go to the LLM provider through the outbound gate of [Module 2](02-llm-client-redaction.md). No name or birth date.
- Stored: intake state (health answers), plans with the ids of the cards and passages used, and names of unknown methods. Readers: the baby's parents, and the reviewing consultant (Module 12).
- Deleted with the baby or the account (review R12). Retention for an unfinished intake is an open question.
- Plans stay off for real families until Module 12's queue is live (D1).

## Not in this module
- The consultant queue and the judge: [Module 12](12-judge-consultant-review.md).
- `LogSummary` and the problem thresholds: Module 6. `verify.py`: Module 8.

## Slices
1. `planning/checks.py` with one failing-case test per rule, and a tighter `SleepPlan`. No LLM.
2. `triggers` and `methods` on cards, `aliases` on method cards, `cards_for()`, method lookup by name. No LLM.
3. Intake: health buttons, slot filling (the LLM fills one form field per answer), saved state, resume, deletion.
4. Planner: write, check, retry, fallback; the 30-case eval set. Synthetic babies only.
5. Plan storage, the Plan page, the "waiting" state, deletion.
6. Weekly follow-up with the repeated `screen()`.
7. LangGraph build of intake and planner. Required for the lesson (the review keeps it); it replaces plain Python only if the eval scores no worse.

## Open questions
- Health questions: buttons, or free text confirmed on screen. Recommended: buttons (D9).
- Minimum age for sleep training: 4 or 6 months. Recommended: one number, set by the consultant (D10).
- `longer_naps` and `stop_bed_sharing` have no method. Recommended: remove them from the intake choices until a reviewed method exists.
- How long an unfinished intake is kept (D11).

## How we'll know it worked
The 30-case run: 30 valid endings, 10 of 10 red-flag referrals, and every check with a failing-case test.

## Change log
- 23 Dec 2026: draft
