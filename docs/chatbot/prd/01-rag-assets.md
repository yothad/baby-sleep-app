# Module 01: RAG assets

- **Phase:** 1 Foundations · **Release:** B Cards and FAQ ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** built, Yotam's check left (cards, template and `PLAN_FLOW.md` are in open PR 453, not merged)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 1](../../LLM_LEARNING_PLAN.md)
- **Depends on:** none · **Needed by:** 5, 7, 8, 11
- **Flagged areas** (DEVELOPMENT.md §2): none (documents and knowledge files only)

## Problem
Yotam, as the builder, must know every piece the chatbot will be built on before adding to it. RAG (retrieval-augmented generation) means the app finds the relevant text first and the LLM writes only from it. The knowledge has three layers: rules read by code, knowledge cards (short practical notes, one problem each), and documents. Today the plan's "done when" for this module is "understood", which no test can check (review, pass bar table). The three cards that exist are drafts: Yotam has not yet made them his own, and no sleep consultant has read them.

## What exists today
- `src/baby_sleep/planning/contracts.py` and `rules.py`, with tests in `tests/test_planning_contracts.py`; `docs/CORPUS.md` (the corpus design); `scripts/harvest_europepmc.py`; the card loader in `src/baby_sleep/rag/documents.py`.
- `src/baby_sleep/planning/data/age_bands.json` (6 bands), `methods.json` (11 methods) and `sources.json`. All 6 bands and all 11 methods are marked `needs_review`.
- On the branch of PR 453, not yet on `dev`: `docs/PLAN_FLOW.md`, `knowledge/cards/_TEMPLATE.md`, and three cards: `early-waking.en.md`, `short-naps.en.md`, `feed-sleep-separation.en.md`. Each has an empty `reviewed_by` field, and its `trigger` field is a note that no code reads yet.
- Not in the repo: `sleep_sources.csv`, which the plan names as the source catalog (review R14).

## User stories
- As the builder, I want one checkable exercise per asset, so that "understood" becomes something I can show.
- As the builder, I want a test that rejects an incomplete card, so that the next 200 cards keep the same shape.

## What the parent sees
Nothing in this module: no card reaches the chat yet. Cards reach parents in modules 7 and 8. When they do, a card with an empty `reviewed_by` is either not served or shown with the label "Not professionally reviewed" (review R7, decision D1).

## Acceptance criteria
- **Given** 10 synthetic parent questions and an answer key in a new file, **when** Yotam assigns each to a layer (rules, cards or documents), **then** all 10 match the key, or each difference is written down with its reason (review, pass bar).
- **Given** the 3 card files, **when** a new completeness test runs, **then** each card has the four sections of the template, an age range, at least one topic, a `trigger`, and at least one id in `cites` (review, pass bar).
- **Given** any card, **when** the same test runs, **then** every id in `cites` exists in `planning/data/sources.json`, and a card with a fault makes the test fail and name the card.
- **Given** a card with an empty `reviewed_by`, **when** the loader reads it, **then** the loaded card is marked as not reviewed, and a test checks this (review R7).
- **Given** PR 453, **when** Yotam has read `PLAN_FLOW.md` and the 3 cards and edited them into his own words, **then** the PR is merged by him and the M1 line in the plan's build order is ticked.
- **Given** the plan and the card template, **when** this module closes, **then** both use the same field names (`reviewed_by`, `trigger`), and the plan no longer points to a file that does not exist (review R14).
- **Given** a consultant has read the 3 cards, **when** the review is recorded, **then** `reviewed_by` holds the reviewer and the date (review, pass bar; needs decision D1).

## Safety and privacy
- Cards hold no personal data, and examples use invented babies. Nothing leaves the app in this module.
- The plan suggests collecting real parent questions from forums and, later, from chat logs. Only synthetic questions, or questions from parents who agreed in writing, become cards or test material (review R12).
- No card is shown to a parent as checked advice before a consultant signs it (review R7, R13).

## Not in this module
- Showing cards in chat answers: modules 7 and 8.
- Running the harvester and loading documents: module 5.
- Code that reads the `trigger` field: a later module (the plan picks cards from the log when it gathers context, Module 8).

## Slices
1. Yotam reads and edits `PLAN_FLOW.md` and the 3 cards, then merges PR 453.
2. Card completeness test, including the check of `cites` against `sources.json`.
3. The layer exercise: 10 synthetic questions with an answer key, and Yotam's answers.
4. Align names between the plan and the template, and settle `sleep_sources.csv` (see open questions).
5. Consultant review of the 3 cards recorded in `reviewed_by` (waits for decision D1).

This module has no LangChain, LangGraph or LangSmith step.

## Open questions
- **D1:** who reviews the cards, and is that person paid? Recommended: name one consultant now, and record a paid review as an exception to the "no paid services" rule (D3). Until then, label cards "Not professionally reviewed".
- `sleep_sources.csv` is not in the repo. Recommended: make `planning/data/sources.json` the only catalog and remove the file name from the plan.

## How we'll know it worked
- The card test runs in CI and passes for 3 cards.
- 3 of 3 cards have a filled `reviewed_by`.
- The M1 line in the plan's build order is ticked by Yotam.

## Change log
- 23 Dec 2026: draft
