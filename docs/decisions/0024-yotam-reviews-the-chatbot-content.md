# 0024: Yotam reviews the chatbot's cards, FAQ entries and plans

- **Date:** 2026-12-26 · **Decided by:** Yotam
- **Track:** chatbot
- **Status:** accepted
- **Came from:** decision D1 in [the plan review](../chatbot/REVIEW.md#decisions-for-yotam)

## Context
Knowledge cards, FAQ entries and sleep plans need a reviewer before parents read them. The review recommended a sleep consultant.

## Options
1. **A sleep consultant:** Good: professional knowledge. Bad: has to be found, and maybe paid (D3).
2. **Yotam:** Good: starts now, and costs nothing. Bad: not a clinician or a sleep consultant, so mistakes in the content are easier to miss.

## Decision
Option 2.

## Consequences
- `reviewed_by` holds "Yotam" and the date. That unblocks the card review in Module 1.
- It is not a professional review: content shown to parents keeps the label "not professionally reviewed".
- The awake-time ranges are separate: a qualified consultant signs those off (#215, answer 3A in [PRD 0005](../prd/0005-493-next-sleep.md)).

## When to revisit
Before sleep plans reach other families, or when a consultant joins (Milestone 7).
