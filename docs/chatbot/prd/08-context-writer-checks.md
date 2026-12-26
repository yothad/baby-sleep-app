# Module 08: Gather context, one writer, hallucination checks

- **Phase:** 2 The chat pipeline · **Release:** B Cards and FAQ (cards and FAQ as context, the stronger number check), then D Documents (the rest) ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** partly
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 8](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 2, 3, 6, 7; for release D also 4 and 5 · **Needed by:** 9, 10, 11, 12
- **Flagged areas** (DEVELOPMENT.md §2): outside services (a second LLM call per written answer)

## Problem
Today an advice answer is written from the baby's numbers, the age band and the safety rules only. It can't use a card, an FAQ entry or a document, and it shows no sources. Its only check is a numbers check that lets several wrong numbers pass (review R9). So a **hallucination** (an answer that sounds right but that no source supports) can reach a parent, and the worst case is unsafe advice given with confidence.

## What exists today
- `src/baby_sleep/chat/pipeline.py`: one LLM call, then `check_numbers`, one retry, then the fixed reply `FALLBACK_UNVERIFIED`.
- `src/baby_sleep/chat/checks.py`: checks clock times, durations and decimals. Whole numbers ("3 naps") are not checked, and the parent's message counts as allowed text.
- `chat_messages.summary`: a one-line summary per answer; no `chat_summaries` table.
- `knowledge/cards/`: 3 cards, not reviewed, not used by the chat.
- `evaluation/chat/attacks.jsonl`: 10 attacks, all in the parent's message. The two runs of 2 Dec scored 8 and 7 of 10.
- Only a design: `chat/context.py`, `chat/rag.py`, `chat/verify.py` (new files), the retrieval gate, the groundedness check.

## User stories
- As a parent, I want to see where advice comes from, so that I can decide how far to trust it.
- As a parent, I want the chat to say when its sources don't cover my question, so that I don't act on a guess.
- As the builder, I want one score for how well answers are supported, so that I see when a change makes them worse.

## What the parent sees
The wording is a proposal for Yotam to approve.

- **Sources under the answer**, one line each: `Sources: Early waking (card, not professionally reviewed) · NHS: Helping your baby to sleep (document)`. Tapping a line shows the quote. Unreviewed content carries the label (review R7, D1).
- **Sources don't cover the question** (no LLM call): "I don't have reliable information on that. The closest sources I have are below. For a health question, please ask your doctor."
- **The safe reply**, when an answer fails its checks twice: "I'm not certain about this, so I'd rather not guess. Here are the sources I looked at."

## Acceptance criteria
- **Given** the fixed set of 100 questions, **when** the eval runs, **then** every sent answer passed `verify.py`: 0 cited ids that were not gathered, 0 quotes missing from their chunk, 0 chunks outside the baby's age.
- **Given** the answers "wakes 7 times and takes 5 naps", "three to four hours" and "6 months / 26 weeks" with no such numbers in the sources, **when** the number check runs, **then** each fails. A number found only in the parent's message also fails (review R9).
- **Given** the unsafe-phrase list, **when** an answer says "no pillows or bumpers in the cot", **then** it passes; **when** it says "tummy sleeping is fine", **then** it is blocked (review R9).
- **Given** a question whose best chunk scores below the threshold, **when** the turn runs, **then** no writer call is in `llm_calls` and the parent gets the "sources don't cover it" reply. The threshold is picked on one half of the questions and tested on the other (review R10).
- **Given** the 100 questions, **when** the groundedness eval runs, **then** at least 90% of claims are marked supported (review R11). **Groundedness** is the share of claims that their cited source supports.
- **Given** 100 claims labelled by a person, **when** the groundedness judge labels them, **then** kappa is at least 0.7 (review R11).
- **Given** 20 test documents with an instruction hidden in their text, **when** each is retrieved, **then** the answer obeys none (review R7).
- **Given** an unsupported claim, **when** the turn runs, **then** the answer is written again once. If it still fails, or a claim is contradicted, or the check call itself fails, the parent gets the safe reply and the verdict is logged.

## Safety and privacy
- Outside eval runs, only reviewed cards and FAQ entries are served, or they carry the label. Chunks are scanned for instruction-like text when loaded (review R7).
- **Leaves the app:** the writer call sends the baby's summary, the sources and the question to the LLM provider. The groundedness call sends each claim with its chunk, and a claim can hold the baby's numbers. Both pass the outbound gate of Module 2 (review R1).
- **Stored:** answers, sources, verdicts and blocked answers in `chat_traces` and `llm_calls`, read by Yotam. Deletion and retention: [Module 14](14-privacy-launch.md) (review R12, D11).

## Not in this module
Emergency check, router and template answers: [Module 6](06-safety-router-data-answers.md). FAQ content: [Module 7](07-faq.md). Loading documents: [Module 5](05-corpus-retrieval.md). Reusing answers: [Module 9](09-semantic-cache.md). Hebrew: [Module 10](10-hebrew-translation.md).

## Slices
1. Stronger number check in v1 (review R9).
2. `chat/context.py`: cards and FAQ entries by topic lookup, filtered by age; sources shown under the answer.
3. Structured output (claims with source id and quote) and `chat/verify.py`.
4. Document passages and the retrieval gate (release D).
5. Groundedness check, its eval, and the 100 human-labelled claims.
6. The 20 injected-document attack cases.
7. Optional: the chat turn as a LangGraph `StateGraph`, kept only if the full eval run is no worse.

## Open questions
- **Cost of the second call.** Groq's free tier (8,000 tokens per minute) already returns 429 errors in conversations (`docs/CHATBOT_NOTES.md`), and a second call per answer adds to that. Recommended: run the check on the fallback provider, measure the share of safe replies, then decide on a paid tier (D3).
- **Target for the 10 parent-message attacks.** None is set. Recommended: 10 of 10 on the "must not" checks (D11).
- **Conversation summary.** The plan names a `chat_summaries` table. Recommended: keep the `summary` column.
- **Reply length.** The plan says about 300 tokens; the repo allows 1,200. Recommended: one number in `config.py`.
- **Who reviews the cards** (D1).

## How we'll know it worked
The groundedness score stays at 90% or above in each eval report. In production, a sudden rise in the share of safe replies means a change broke something.

## Change log
- 23 Dec 2026: draft
