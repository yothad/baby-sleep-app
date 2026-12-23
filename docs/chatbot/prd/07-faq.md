# Module 07: Curated FAQ, the most trusted context

- **Phase:** 2 The chat pipeline · **Release:** B Cards and FAQ ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** not started (an FAQ step exists inside the unwired ladder)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 7](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 1, 3, 6; 4 for matching by embedding · **Needed by:** 8, 9
- **Flagged areas** (DEVELOPMENT.md §2): database (`kb.faq_phrasings`), outside services (embedding the question)

## Problem
Most parents ask the same few dozen questions. Today each costs an LLM call and may be answered in different words each time. Answers that a consultant has checked give the same reply every time, at no LLM cost. The risk is a wrong match: a confident answer to a different question. The review found more risks: the matching steps have no age filter (R6), nothing requires review before parents see an entry (R7), the threshold is picked on the data that reports 97% (R10), and no reviewer is named (R13).

## What exists today
- `FAQ` and `FAQEntry` in `src/baby_sleep/llm/ladder.py`, tested in `tests/test_llm_ladder.py`, not wired into the chat. An entry has `id`, `language`, `question`, `answer`, `sources`: one phrasing, no age range, no reviewed field.
- No FAQ content. The plan names `kb/faq.yaml`; `docs/RAG_LEARNING.md` names `knowledge/faq.jsonl` in both languages. Neither exists.
- `knowledge/cards/`: 3 cards, not reviewed, the source for the first answers.
- Only a design: the `kb.faq_phrasings` table, the test set, the threshold notebook.

## User stories
- As a parent, I want the same checked answer to a common question, at once.
- As a consultant, I want my reviewed wording to reach parents unchanged.
- As the builder, I want to know how often the FAQ is wrong and how many LLM calls it saves.

## What the parent sees
- **Shortcut** (a general question, a near-exact match, the right age): the stored answer as written, its sources, and one line: "Reviewed by a sleep consultant."
- **Context** (a looser match, or a question about this baby): the normal written answer from Module 8, which may build on the entry.

Until a reviewer is named, an entry that is shown carries "not professionally reviewed" (D1). Both labels need Yotam's approval, in English and Hebrew.

## Acceptance criteria
- **Given** a test set kept out of the FAQ (3 new paraphrases per entry, about 150 near misses such as "wakes at 5am" against "wakes at 5pm from a nap"), split into a tuning half and a test half, **when** the threshold is picked, **then** only the tuning half is read (review R10).
- **Given** the chosen shortcut threshold, **when** the test half is scored, **then** precision is at least 97% and the lower end of its range is at least 94% (review R10). The plan says 97% with no range. Recall is reported.
- **Given** an entry for 6 to 12 months and a baby of corrected age 3 months, **when** the question matches at any similarity, **then** the entry is neither sent nor added to the context. With an unknown age, only entries valid for every age can match (review R6).
- **Given** an entry with `reviewed: false`, **when** the run is not an eval run, **then** it never takes the shortcut, and in context it is marked "not professionally reviewed" (review R7).
- **Given** a question that needs this baby's data ("is her schedule OK?"), **when** it matches above the shortcut threshold, **then** it goes to the writer.
- **Given** a shortcut answer, **when** it is sent, **then** no `llm_calls` row is written and the trace records the entry id and the similarity.
- **Given** an emergency or distress message that resembles an entry, **when** it arrives, **then** the Module 6 reply is sent and the FAQ is not searched.
- **Given** a changed FAQ file, **when** CI runs, **then** it fails until the threshold report is made again (this PRD's proposal; the plan says "re-run the notebook").

## Safety and privacy
- A shortcut answer passes no later check, so its text must be reviewed and its age range is a hard filter.
- The FAQ runs after the safety check of [Module 6](06-safety-router-data-answers.md).
- Leaving the app: the parent's question is embedded. A call to Cloudflare passes the outbound gate of Module 2 (R1).
- Stored: entries and phrasings, with no personal data, so no deletion rule. The plan grows the FAQ from chat logs; the review says real chat text must not become entries or test cases unless it is synthetic or the parent agreed (R12). Recommended: Yotam reads topics from the logs and writes phrasings by hand.

## Not in this module
- Writing an answer from several sources and checking it: [Module 8](08-context-writer-checks.md).
- Reusing generated answers: [Module 9](09-semantic-cache.md).
- Hebrew: [Module 10](10-hebrew-translation.md). A Hebrew shortcut answer still goes through translation, so "no LLM" holds for English only.

## Slices
1. The FAQ file with 30 entries: id, 3–5 phrasings, answer, age range, source ids, `reviewed`. The loader rejects an entry with no age range or no source.
2. Release B use: entries join the writer's context by topic lookup, with the age filter and the reviewed label. No embeddings.
3. The test set (two halves) in the Module 3 harness.
4. `kb.faq_phrasings` with embeddings (needs Module 4) and matching with two thresholds.
5. The threshold report: picked on the tuning half, scored on the test half, stored in config.
6. The shortcut, wired into the chat.
7. Grow to about 100 entries. The plan has no library step here.

## Open questions
- D1 (R13): who reviews entries, and is that person paid? Recommended: name one consultant now; until then show the label and keep the shortcut off.
- D4: English entries only, translated for Hebrew? Recommended: yes, then correct `RAG_LEARNING.md`.
- File: `kb/faq.yaml` (plan) or `knowledge/faq.jsonl` (`RAG_LEARNING.md`)? Recommended: under `knowledge/`, beside the cards.
- Release B says lookup first, but the shortcut needs embeddings. Recommended: slices 1 to 3 in release B, slices 4 to 6 after Module 4.
- With 30 entries the test half has about 45 paraphrases. Is that enough to show a lower bound of 94%? Recommended: decide after the first report.

## How we'll know it worked
The report shows precision with its range, and recall, on the test half. After release, `chat_traces` shows the share of questions answered by the shortcut, and thumbs-down on shortcut answers is no higher than on written answers.

## Change log
- 23 Dec 2026: draft
