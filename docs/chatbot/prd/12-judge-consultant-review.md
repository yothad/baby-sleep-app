# Module 12: LLM-as-a-judge and consultant review

- **Phase:** 3 Plans · **Release:** Plans ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** partly (LLM raters and agreement statistics)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 12](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 3, 8, 11 · **Needed by:** 13 (the nightly run), 14 (the launch checklist)
- **Flagged areas** (DEVELOPMENT.md §2): database (review queue, labels), who can see what (consultant access to plans), outside services (the judge model), deploy/CI (the nightly run)

## Problem
A plan can pass every rule check and still be a bad plan: too harsh for the parents, or too vague to follow. Yotam can't read every plan, so a model must grade them (a **judge**: an LLM that answers yes/no questions about another LLM's output). A judge is only useful once its verdicts are shown to match human labels.

## What exists today
- `src/baby_sleep/labeling/`: LLM raters (`runner.py`), a rubric (`rubric.py`, version `rubric-v1`) and statistics including Cohen's kappa (`agreement.py`). **Kappa** measures agreement between two raters beyond chance: 0 is chance, 1 is full agreement.
- `evaluation/labels/gemini_chat_not_blind.jsonl`: 200 labels. They come from an LLM, not from a person, so they can't calibrate a judge (review R11).
- The current rubric gives multi-level labels on chat answers (for example Approve / Edit / Reject). It has no yes/no criteria for plans.
- The consultant role exists: read access and comments on a member baby until `access_until`. Asking the chat needs write access, which a consultant does not have.
- Not in the repo: the judge, a review queue, stored reviews, reference plans, a pairwise script. `tests/eval/judge/` in the plan doesn't exist; `evaluation/` is where eval data lives.
- The roadmap describes plans (Milestone 5) as "No consultant needed" and brings the consultant in at Milestone 7. This module says a consultant approves the first plans. The two disagree.

## User stories
- As a parent, I want to know a professional approved my plan, so that I trust it.
- As the builder, I want a number per criterion for how well the judge matches people, so that I know when to trust it.

## What the parent sees
Proposed wording.
- While waiting: "Your plan is ready and is waiting for a consultant's approval. We'll tell you when it's approved."
- After approval: the plan, with the line "Reviewed by a sleep consultant".
- The judge has no screen. The parent gains indirectly: prompt and model changes are graded before they ship.

## Acceptance criteria
- **Given** 100 outputs labelled by a person for one criterion, **when** the judge grades them, **then** it finds at least 90% of the failures and kappa is at least 0.7; precision is reported (review R11; the plan gives no number).
- **Given** labels made by an LLM, **when** calibration runs, **then** they are not counted as human labels (review R11).
- **Given** a calibrated judge, **when** its prompt or model changes, **then** its reports say "not calibrated" until calibration is run again.
- **Given** a new plan while the queue is on, **when** the parent opens the Plan page, **then** the API returns the waiting state and no plan text.
- **Given** the first 50 real plans are approved, **when** the next plans arrive, **then** a random 10% go to the queue (plan: 50 to 100, then 10%; the exact numbers are D11).
- **Given** a consultant's review, **when** it is saved, **then** it is stored as a label: approved, or changed with the reason.
- **Given** a consultant who is not a current reviewer of that baby's plan, **when** they request it, **then** the API refuses (review R12).
- **Given** a nightly judge run, **when** it selects its input, **then** it reads only synthetic cases or answers from families who consented; a test proves an unconsented row is skipped (review R12).

## Safety and privacy
- Until the queue is live, plans stay off for real families (D1).
- A consultant sees a waiting plan and the intake answers behind it, including health answers. The rule for who may see which baby's plan must be written before the queue is built (review R12).
- Real plans and chat answers become judge input, labels or few-shot examples only with consent. Files in the repo hold synthetic cases only (review R12).
- Stored: the queue, each review, each judge verdict. All are deleted with the baby or the account. Retention is D11.

## Not in this module
- Writing the plan and its rule checks: [Module 11](11-planner.md).
- The per-claim groundedness check on chat answers: [Module 8](08-context-writer-checks.md).

## Slices
1. Yes/no rubrics for plans and chat answers as versioned prompts, built on `labeling/`.
2. Calibration: 100 human labels per criterion on synthetic outputs, a report of precision, recall and kappa.
3. 20 to 30 synthetic cases with consultant-written reference plans.
4. The review queue: a table with a status column, the consultant's screen, stored reviews, the access rule.
5. The pairwise comparison script.
6. The nightly judge run on synthetic cases.
7. Optional: the queue as a LangGraph `interrupt` (a pause in a saved graph until a person acts), and judge runs as LangSmith experiments on synthetic cases. The plan presents `interrupt` as the queue; the review treats it as a proposal (D8).

## Open questions
- Who the consultant is, and whether they are paid. Recommended: name one now; plans stay off until then (D1, D3).
- Is the reviewer a member of each family, or one reviewer for all plans? This decides the access rule. No recommendation in the review.
- Roadmap Milestone 5 says "No consultant needed". Recommended: change the roadmap line or this module, by Yotam.
- Numbers: 90% and 0.7, 50 plans, 10%, retention days. Recommended: the values above as a start (D11).
- How long a plan may wait, and what the parent is told after that.
- The queue: plain table or `interrupt`. Recommended: plain table (D8).

## How we'll know it worked
A table with one row per criterion: failures found, precision and kappa against human labels. And the count of plans approved, changed and waiting.

## Change log
- 23 Dec 2026: draft
