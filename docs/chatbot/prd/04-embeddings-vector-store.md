# Module 04: Embeddings and vector store

- **Phase:** 1 Foundations · **Release:** D Documents ([general plan](../README.md))
- **Status:** draft, not approved · **Built so far:** partly (a baseline only)
- **Lesson:** [LLM_LEARNING_PLAN.md, Module 4](../../LLM_LEARNING_PLAN.md)
- **Depends on:** 2 (outbound gate), 3 (harness) · **Needed by:** 5, 7, 8, 9
- **Flagged areas** (DEVELOPMENT.md §2): database (new extension, schema and table), outside services (Cloudflare Workers AI), env vars, deploy/CI

## Problem
A parent writes "she's up at 5 every morning" and the matching text is titled "Early morning waking". Word search finds nothing in common. An embedding is a list of numbers that stands for a text's meaning, so texts with the same meaning get close lists. The app needs to make embeddings and to store and search them. Today this works only in memory on a laptop, with a baseline that hashes words.

## What exists today
- `src/baby_sleep/rag/embedding.py`: an `Embedder` protocol, `HashingEmbedder` (no model) and `SentenceTransformerEmbedder` (any Hugging Face model, run locally). The plan's `src/baby_sleep/embeddings.py` does not exist.
- `src/baby_sleep/rag/store.py`: `InMemoryStore`, saved to a folder. `rag/retrieval.py` has `DenseRetriever` with tests in `tests/test_rag.py`.
- No migration enables `vector`, there is no `kb.corpus_chunks` table, and there is no Cloudflare client or setting.
- CI tests run on SQLite and on the plain `postgres:17` image. Whether that image has the pgvector extension was not checked.
- `docs/RAG_LEARNING.md` still lists multilingual candidate models and asks for an embedding comparison in Hebrew and English. The plan says BGE-M3 and English only (review R14).

## User stories
- As the builder, I want the corpus embedded on my laptop and the question embedded by a hosted copy of the same model, so that it costs nothing and fits the server.

## What the parent sees
Nothing: this module has no screen. The parent gains later, in modules 5 to 8, when answers draw on the right passage. One thing must already hold here: if the embedding service is down or its free allowance is used up, the chat still answers from the baby's data and the rules, as v1 does today.

## Acceptance criteria
- **Given** 20 English sentences, **when** each is embedded locally and through Cloudflare, **then** every pair has a cosine similarity (1 means the same direction) of at least 0.98 (review, pass bar; the plan says "about 0.99").
- **Given** 50 pairs of paraphrased questions and a small table of synthetic chunks, **when** each question is searched, **then** at least 45 pairs return the same top row (review, pass bar; the plan checks one pair).
- **Given** the new migration, **when** `alembic upgrade head` and `alembic check` run on Postgres, **then** `kb.corpus_chunks` exists with the columns in the plan and an HNSW index (an index for fast approximate nearest-neighbour search) on cosine distance, and there is one migration head. On SQLite the full test suite passes with the vector parts skipped.
- **Given** a stored chunk embedded by model A, **when** a search arrives with a query vector from model B, **then** the search refuses with a clear error. Each row stores its model name.
- **Given** a question that holds a synthetic baby's name, **when** it is embedded through Cloudflare, **then** the call passes the outbound gate and the payload holds no name and no exact date (review R1).
- **Given** Cloudflare returns an error or a quota refusal, **when** a parent asks a question, **then** the chat returns an answer without document passages and no 500 error (proposed here; not in the plan or the review).
- **Given** the model choice, **when** this module closes, **then** a decision record in `docs/decisions/` (`Track: chatbot`) names the model, where queries are embedded, and the experiment behind the choice (decision D4).

## Safety and privacy
- **Leaves the app:** each question's text, after redaction, goes to Cloudflare Workers AI for embedding. This is a new outside service for `DATA_FLOW.md` (module 14). Free text can still hold health details (review R1).
- **Stored:** `kb.corpus_chunks` holds corpus text, vectors and labels, embedded on the laptop. It never holds parent questions or baby data. Query vectors are not stored.
- Cloudflare's terms on training, retention and region could not be checked from the repo. The plan's free allowance figures (10,000 Neurons a day) come from the plan and were not checked either.

## Not in this module
- Harvesting, chunking and loading the corpus, and hit rate: [module 5](05-corpus-retrieval.md).
- Age as a hard filter on retrieval (review R6): module 5, using the age columns created here.
- FAQ matching (module 7) and Hebrew questions (module 10).
- A LangChain, LangGraph or LangSmith step: the plan has none for this module.

## Slices
1. Embedding experiment in a notebook (30 English sentences, nearest neighbours printed) and the decision record for the model.
2. A Cloudflare embedder beside the local one, behind one config switch, calling through the outbound gate.
3. The same-model test on 20 sentences. It needs a free Cloudflare key, so it runs by hand and is skipped in CI when no key is set.
4. Migration: enable `vector`, create `kb.corpus_chunks` and the HNSW index. Flagged: database, CI.
5. A Postgres-backed store with the same interface as `InMemoryStore`, the model-mismatch check, and the 50-pair paraphrase test.
6. The failure path: chat still answers when embedding fails.

## Open questions
- **D7:** does roadmap Milestone 2 need document search at all? Recommended: no. Cards by topic lookup first, so this module waits for release D.
- **D4:** Hebrew by translation, or Hebrew content too? Decided on 23 Dec 2026: translate (decision 0023). Still open: choose the embedding model by experiment (BGE-M3 against smaller English-only models).
- New file `src/baby_sleep/embeddings.py` as the plan says, or extend `rag/embedding.py`? Recommended: extend the existing file, to avoid two embedding modules.
- Does CI's Postgres need a pgvector image, and is pgvector on in the Supabase staging and production projects? To check before slice 4.
- May the same-model test call Cloudflare from CI with a stored secret? Recommended: no, by hand only, until module 14 lists the service.

## How we'll know it worked
- The same-model test and the paraphrase test pass and stay in the repo.
- After module 5 loads the corpus: the table size in Supabase against the free 500 MB, and no chat errors caused by the embedding service.

## Change log
- 23 Dec 2026: draft
