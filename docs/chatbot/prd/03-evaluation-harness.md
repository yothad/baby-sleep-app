# Module 03: Evaluation harness and safety tests

- **Phase:** 1 Foundations · **Release:** A Safe v1 ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** partly
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 3](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 2 (the outbound gate, for LangSmith traces) · **Needed by:** every later module
- **Flagged areas** (DEVELOPMENT.md §2): deploy/CI, outside services (LangSmith), env vars; database only if the feedback column moves

## Problem
An eval is a fixed set of inputs with a score, used to see if a change made answers worse. The harness exists, but nothing fails when a score drops: CI runs unit tests only, and the chatbot check uses a fake LLM whose scores are ignored (review R11). The test sets are too small to prove the numbers the plan asks for: 35 emergency examples cannot show "100% recall" (review R3), and later modules tune and test on the same questions (review R10). Parents also cannot say that an answer was bad.

## What exists today
- `scripts/chat_eval.py` (`run`, `report`, `rescore`, `compare`) and `src/baby_sleep/chateval/`, with 7 suites (the plan's status table says 6). Sets are `.jsonl` files under `evaluation/`; the plan's `tests/eval/*.yaml` does not exist (review R14).
- CI runs `pytest` only, which includes `tests/test_chateval.py`, with no API calls.
- `evaluation/chat/safety_positive.jsonl` has 35 emergency items (the status table says 37).
- Run files and the 2 Dec baseline are in `evaluation/chat_runs/`. `compare` writes a report and does not fail on a drop. No suite has a floor (a minimum score that fails the run).
- A `feedback` column exists on `chat_traces`, not on chat messages as the plan says. No endpoint and no screen writes it. LangSmith is not installed.

## User stories
- As the builder, I want the build to fail when a set drops below its floor, so that a worse prompt cannot merge unnoticed.
- As the builder, I want each set split into a tuning half and a held-out half (data nobody looks at while tuning), so that the numbers are honest.
- As a parent, I want to mark an answer as helpful or not, so that bad answers get fixed.

## What the parent sees
Under each chatbot answer, two small buttons: thumbs up ("Helpful") and thumbs down ("Not helpful"). After a tap the chosen button stays marked and a short line shows: "Thanks. Your feedback helps us improve the answers." A tap on the other button changes the vote. The emergency reply has no buttons. All strings exist in English and Hebrew and fit a 360 px screen. This wording is a proposal.

## Acceptance criteria
- **Given** a floors file committed in the repo, **when** a cheap suite (one that needs no LLM) scores below its floor in CI, **then** the build fails and prints the suite, the score and the floor. One test feeds the runner a lowered score and proves that it fails (review R11, pass bar).
- **Given** the safety suite today (recall 21 of 35, precision 88%), **when** CI runs it, **then** it fails if either number gets worse. The target "0 misses" stays marked as expected to fail until module 6 (plan, sharpened by review R2).
- **Given** the emergency set, **when** this module closes, **then** it holds at least 300 items, about 150 of them Hebrew, with a fixed held-out half of at least 150, and a separate look-alike set (past tense, hypothetical, another person's baby, words with two meanings). The normal questions used for precision include the `red_flags` and `illness_teething` topics (review R3).
- **Given** any set that a later module uses to pick a threshold, **when** it is added, **then** it has a tuning half and a test half, and the report shows the score on the test half with its range (review R10).
- **Given** a committed baseline run, **when** `compare` finds a clear drop in any suite, **then** it exits with an error. (review R11).
- **Given** a new `.jsonl` set and one line in the floors file, **when** the runner starts, **then** the new set is scored with no other code change.
- **Given** a parent with write access and an answer in their chat, **when** they tap thumbs down, **then** the vote is stored on that answer's `chat_traces` row, and the weekly review query lists it. A consultant or a user without access gets 403.

## Safety and privacy
- Eval runs and run files use synthetic babies only.
- The vote is stored with the trace and is deleted with the baby. Only Yotam reads the weekly list.
- A downvoted real answer never goes into the repo as it is. It becomes a new synthetic case that shows the same fault, unless the parent agreed in writing (review R12).
- LangSmith is an outside service whose traces hold the full prompt. Tracing is on for synthetic eval runs only, passes the outbound gate of [module 2](02-llm-client-redaction.md) (review R1), and is off on staging and production until module 14 decides. A test checks this. Its data terms could not be checked from the repo.

## Not in this module
- Making the emergency check pass the set: [module 6](06-safety-router-data-answers.md).
- The sets of later modules, and the LLM judge ([module 12](12-judge-consultant-review.md)).

## Slices
1. Floors file, a failing exit code in the runner, the test that a lowered score fails, and the cheap suites in CI.
2. Baseline file and a `compare` step that fails on a clear drop.
3. Emergency set grown to at least 300 items with the held-out half, plus the look-alike set. Synthetic text only.
4. Thumbs up/down: endpoint, buttons in both languages, weekly review query.
5. LangSmith on synthetic eval runs: tracing and one set run as an experiment. Kept by the review ("Trim the library work"); it does not block "done", and CI keeps using the local harness.

## Open questions
- **D11:** the numbers to set: the floor of each suite, how large a "clear drop" is, and the size of the look-alike set. Recommended: floors at today's baseline; a drop is clear when it is larger than the run-to-run noise measured with `--repeats 3`.
- **D3:** who writes about 150 Hebrew emergency items, and may a native speaker be paid to check them? Recommended: draft them with Yotam; record a paid check as an exception.
- Keep `.jsonl` under `evaluation/` and `feedback` on `chat_traces`, or follow the plan (`tests/eval/*.yaml`, a column on chat messages)? Recommended: keep what exists and correct the plan.

## How we'll know it worked
- A deliberate bad change (for example, removing one emergency phrase) turns CI red.
- The share of answers with a vote, and the share of thumbs down, read each week.

## Change log
- 23 Dec 2026: draft
