# Stage 1: your RAG learning path

Everything around the experiments is built. Each step below is yours: you run it,
read the numbers, and make the call. Record each call in `docs/decisions/` (template
at the bottom) so the reasoning survives, and so this doubles as your learning log.

## What's already in place

| Piece | Where | Status |
|---|---|---|
| Hebrew/English app with right-to-left layout | `src/baby_sleep/static/` | Done |
| Document + knowledge-card loaders | `src/baby_sleep/rag/documents.py` | Done |
| Baseline chunker (fixed size) | `rag/chunking.py` | Baseline only, yours to beat |
| Embedders: hashing baseline + any Hugging Face model | `rag/embedding.py` | Ready, model choice is yours |
| Vector store (in memory, saved to disk) | `rag/store.py` | Ready; pgvector after your model choice |
| Dense retrieval with age/language filters | `rag/retrieval.py` | Baseline only, hybrid is yours |
| Retrieval evaluation (hit rate, recall, MRR per language) | `rag/evaluation.py` | Ready |
| LLM provider, grounded prompt v0, cost ladder | `src/baby_sleep/llm/` | Ready, thresholds are yours. The live chat uses only `provider.py`; the ladder and `grounded-v0` are not wired into it yet |
| Cost log table (`llm_calls`) | `models.py` + migration | Ready; the chat writes one text-free row per answer |

Commands (PowerShell, from the repo folder):

```powershell
uv sync                                   # base install
uv sync --group rag                       # adds sentence-transformers (step 5)
uv run python -m baby_sleep.rag --help
uv run python -m baby_sleep.rag build-index --cards knowledge/cards --out data/rag/index/baseline
uv run python -m baby_sleep.rag evaluate --index data/rag/index/baseline
uv run python -m baby_sleep.rag ask --index data/rag/index/baseline "she wakes at 5am"
```

`data/` is git-ignored: corpus downloads and indexes live there. The evaluation set and
knowledge cards are committed.

## Your steps, in order

### 1. Write the evaluation set first

Why first: without it, every later choice is a guess. Copy
`evaluation/questions.example.jsonl` to `evaluation/questions.jsonl`.

*Status now:* `evaluation/questions.jsonl` exists (v2: 25 English questions; Hebrew
questions are tested separately in `evaluation/translation_he.jsonl`). The chatbot eval
uses it as its `advice` suite.

- About 50 questions in English, written the way tired parents type.
- Cover: common problems (early waking, short naps, night waking, feeding to sleep),
  safety, red flags that must lead to "see a doctor", age-specific questions, disruptions.
- No Hebrew questions: Hebrew is translated to English before retrieval
  ([decision 0023](decisions/0023-chatbot-hebrew-through-translation.md)). The translation
  itself is tested with `evaluation/translation_he.jsonl` (learning plan, Module 10).
- `expected_sources` can wait until step 2 tells you which sources exist.
- `key_points` are used in step 7, not for retrieval.

**Decision to record:** what the set covers and what it deliberately leaves out.

### 2. Choose the corpus

- Research: `uv run --with requests python scripts/harvest_europepmc.py --dry-run`,
  then `--out data/rag/europepmc.jsonl`. Licences are filtered for commercial reuse.
- Government pages: see `docs/CORPUS.md` for what may be stored word for word.
- Knowledge cards: write the first 15–20 in `knowledge/cards/` from the template, in
  English. These carry most of the practical answers.
- Then fill `expected_sources` in your evaluation set.

**Decision to record:** which sources are in, which are out, and why.

### 3. Measure the naive baseline

Fixed 800-character chunks, hashing embedder, top-k dense retrieval. Save the report:

```powershell
uv run python -m baby_sleep.rag build-index --corpus data/rag/europepmc.jsonl --cards knowledge/cards --out data/rag/index/baseline
uv run python -m baby_sleep.rag evaluate --index data/rag/index/baseline --report data/rag/reports/baseline.json
```

Look at the misses with `ask`. Expect a question that uses other words than the source to
fail: hashing only matches shared words.

### 4. Chunking experiments

Write a heading-aware chunker in `rag/chunking.py` (cards and papers both have
sections), register it in `CHUNKERS`, and compare against the baseline:

- split by heading vs fixed windows
- chunk size 400 / 800 / 1200 characters, overlap 0 / 100
- does putting the title and heading into the chunk text help?

Change one thing at a time. Keep the embedder fixed while comparing chunkers.

**Decision to record:** chunker and size, with the numbers.

### 5. Embedding comparison (English)

`uv sync --group rag`, then build one index per model with `--embedder st:<model>`.
Questions and sources are all English, so English-only models can compete too; they are
often smaller. Candidates to check (read each model card for required prefixes):

- `intfloat/multilingual-e5-small` and `-base` (need `--query-prefix "query: " --passage-prefix "passage: "`)
- `BAAI/bge-m3`
- `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`

Compare: recall@5 and MRR, embedding time, vector
size (it sets the pgvector column), and memory. Render's free plan has little memory,
so query-time embedding may need a small model or a free embedding API.

**Decision to record:** model, and where query embedding runs.

### 6. Hybrid search and reranking

- Add a keyword retriever (BM25 in memory for experiments; Postgres full-text search in
  production, using the `english` configuration).
- Combine it with dense retrieval in a `HybridRetriever` (reciprocal rank fusion is a good
  first method). Does it help exact terms like "4 month regression"?
- Then try a cross-encoder reranker on the top 20. Keep it only if the gain is worth
  the latency.

**Decision to record:** dense only, hybrid, or hybrid + reranker.

### 7. Grounded answers

Needs an LLM key (set `LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_SMALL` in `.env`).

- Start from `llm/prompts.py` (`grounded-v0`). Bump the version for every change.
- For each evaluation question: does the answer cover the `key_points`? Is every claim
  backed by a cited source (faithfulness)? Does it say "I don't know" when it should?
  Do red-flag questions refer to a doctor?
- Score with an LLM judge on a sample, and check a subset by hand to see whether the judge
  can be trusted.

**Decision to record:** prompt version, k, minimum retrieval score.

### 8. Cost-ladder thresholds

- Write `knowledge/faq.jsonl` (about 100 common questions, both languages, consultant
  reviewed). Format: `{"id", "language", "question", "answer", "sources"}`.
- Build a labelled set of question pairs: same meaning vs different meaning.
- Plot wrong-match rate and LLM calls saved against the threshold, for the FAQ and for
  the cache. Pick the point where a wrong answer is rare enough.
- Set `FAQ_MATCH_THRESHOLD` and `CACHE_MATCH_THRESHOLD`.

**Decision to record:** both thresholds and the trade-off you accepted.

## What I build after your decisions

Already built without RAG (chatbot v1, [CHATBOT_V1.md](CHATBOT_V1.md)): a chat endpoint
(`/api/babies/{id}/chat`) with a daily quota, an emergency pre-check and `llm_calls`
logging, and an English-only chat screen with a disclaimer. Not built yet: everything
below that needs your decisions (the ladder, documents, Hebrew by translation, the report button).


- pgvector table in Supabase, sized for your embedding model, plus an ingestion job
- `/api/chat` endpoint: the ladder, daily quota, red-flag rules, `llm_calls` logging
- the chat screen, in English until the translation exists (learning plan, Module 10), with a disclaimer and a "report this answer" button
- CI runs the evaluation set and fails the build if recall drops

## Decision record template

Save as `docs/decisions/NNNN-short-title.md`:

```markdown
# NNNN: <decision>

Date: YYYY-MM-DD
Step: <1-8>

## Options compared
| Option | hit@5 | recall@5 | MRR | notes |
|---|---|---|---|---|

## Decision
<what and why, in two or three sentences>

## What would make me revisit it
```
