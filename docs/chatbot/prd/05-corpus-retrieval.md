# Module 05: Corpus ingestion and retrieval quality

- **Phase:** 1 Foundations · **Release:** D Documents ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** not started (harvester, chunker, metrics and a question set exist; no corpus is loaded)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 5](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 1, 3, 4 · **Needed by:** 8 (document passages), 9
- **Flagged areas** (DEVELOPMENT.md §2): database (rows in `kb.corpus_chunks`), outside services (Europe PMC, government sites)

## Problem
The chat answers from the baby's log, an age table and rules. It can't cite research. Yotam needs a corpus (the stored documents the bot may use) and a measured `retrieve()` (the search that picks passages for a question) before any LLM writes from it. The review adds that the planned test is small and tuned on its own test data (R10), and that unreviewed or hostile text could reach parents (R7).

## What exists today
- `scripts/harvest_europepmc.py` with `tests/test_harvest_europepmc.py`. It keeps only CC BY, CC0, CC BY-SA and CC BY-ND papers, retries, skips dead papers and resumes with `--resume` (current branch, PR 453). It has no preprint filter and no duplicate removal by DOI.
- A dry run on Yotam's computer: 1,414 open-access hits, 935 kept by licence, up to 155 with the planned `--types` filter.
- `src/baby_sleep/rag/`: `chunking.py`, `retrieval.py` (the plan says `chat/retrieve.py`), `evaluation.py` (hit rate), `store.py` (in memory), `documents.py` (cards carry `reviewed_by`; a chunk has `covers_age`).
- `evaluation/questions.jsonl`: 25 questions (the plan says 30). Its header says to create cards with the ids the test expects.
- `knowledge/cards/`: 3 cards, none reviewed. `docs/CORPUS.md`: the design.
- Only a design: `scripts/ingest.py` (new file), government pages, `kb.corpus_chunks` (Module 4), a corrected-age field on the baby's profile.

## User stories
- As a parent, I want answers backed by sources I can open, so that I can trust them.
- As the builder, I want one retrieval number with an honest range, so that I know whether a change helped.

## What the parent sees
Nothing: this module has no screen. The parent gains in Module 8, when answers cite documents. This module fixes what may be shown. Text under CC BY, CC0, BY-SA or BY-ND may be stored and quoted with author credit. Text under an NC licence or with no licence is only restated in our own words with a citation. Draft credit line for approval: "Source: Author et al., 2016, journal name, CC BY 4.0", with a link.

## Acceptance criteria
- **Given** the harvester output, **when** ingestion ends, **then** every stored chunk has an allowed licence, a source link and a content hash, and a second run writes 0 new rows.
- **Given** a preprint (a paper not yet peer reviewed), or a second record with the same DOI, **when** ingested, **then** it is not stored (review R7).
- **Given** a chunk with instruction-like text ("ignore previous instructions"), **when** ingested, **then** it is held back and listed in a report (review R7).
- **Given** a baby of corrected age 3 months, **when** `retrieve()` runs, **then** no returned chunk has an age range that excludes 3 months, whatever its similarity. With an unknown age, only chunks valid for every age are returned (review R6).
- **Given** a run that is not an eval run, **when** `retrieve()` returns a card with an empty `reviewed_by`, **then** it is left out or labelled "not professionally reviewed" (review R7).
- **Given** 100 held-out questions, each with the chunk ids that should come back, **when** the eval runs in CI, **then** the lower end of the 95% range of hit rate at 5 is at least 80%, scored per chunk (review R10). The plan says 80% on 30 questions.
- **Given** query rewriting or reranking, **when** compared on the tuning half only, **then** it is kept only if hit rate rises; the test half runs once at the end (review R10).

## Safety and privacy
- Age is a hard filter, using corrected age (counted from the due date for a premature baby). The review proposes collecting weeks of pregnancy at birth on the baby's profile before this module (R6).
- Retrieved text is data, never instructions. The ingestion scan is the first guard; Module 8 owns the injected-document attack cases.
- Leaving the app: harvesting sends search terms to Europe PMC from Yotam's computer, with no family data. Ingestion embeds locally. At question time, an embedding call to Cloudflare must pass the outbound gate of Module 2 (R1).
- Stored: public documents with licence and fetch date. No personal data, so no deletion rule. Eval questions are synthetic (R12).

## Not in this module
- The embedding model and the table migration: [Module 4](04-embeddings-vector-store.md).
- Writing answers, showing sources, the retrieval-confidence gate: [Module 8](08-context-writer-checks.md).
- Hebrew questions: [Module 10](10-hebrew-translation.md).
- Cards reaching parents by topic lookup: release B ([Module 7](07-faq.md)).

## Slices
1. Harvester fixes (preprints, duplicates by DOI, boilerplate sections), then the real run with `--types`.
2. Government pages (NICHD, CDC, NHS, MedlinePlus summaries) in the same `.jsonl` shape.
3. Eval set: 100 held-out questions plus a tuning set, labelled per chunk, with a floor in the Module 3 harness.
4. `scripts/ingest.py`: chunk, scan, embed locally, upsert, skip unchanged chunks.
5. `retrieve()` over the database with the age filter, the reviewed rule and card-first ranking.
6. Optional: query rewriting, reranking, hybrid search.
7. Optional (LangChain): `RecursiveCharacterTextSplitter` and a retriever wrapper, compared on hit rate, with a decision record.

## Open questions
- D7: does roadmap Milestone 2 need document search? Recommended: no, cards by lookup first.
- Do BY-ND and BY-SA allow chunk headers, restating and Hebrew translation? How is CC BY credit shown? Not checkable in the repo. Recommended: restate ND and SA text with a citation until checked.
- The review's bar says 100 held-out questions and also a tuning half. Recommended: 100 test plus 50 tuning.
- Is the corrected-age field built on Track A first? Recommended: yes (R6).
- D1, decided 26 Dec 2026: Yotam (decision 0024). The label above stays.

## How we'll know it worked
The CI report shows hit rate at 5 with its range on the test half, and chunk counts by source type, licence and reviewed state. A manual check of 20 random chunks finds no boilerplate, no preprint and no missing licence.

## Change log
- 23 Dec 2026: draft
