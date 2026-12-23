# Chatbot PRDs

One PRD per module of the [chatbot plan](../README.md). A PRD says what the module delivers, what the parent sees and what "done" means. The lesson and the build list for each module stay in [LLM_LEARNING_PLAN.md](../../LLM_LEARNING_PLAN.md).

All 14 are drafts from 23 Dec 2026. None is approved. Lines marked "(review R…)" come from the [review](../REVIEW.md) and are proposals that the learning plan does not contain.

These PRDs belong to Track B (Yotam and Claude). They are separate from the Track A PRDs in [docs/prd/](../../prd/), and agents don't build from them.

| PRD | Release | Built so far |
| --- | --- | --- |
| [Module 01: RAG assets](01-rag-assets.md) | B Cards and FAQ | built, Yotam's check left (cards, template and `PLAN_FLOW.md` are in open PR 453, not merged) |
| [Module 02: LLM client, call log and redaction](02-llm-client-redaction.md) | A Safe v1 | partly |
| [Module 03: Evaluation harness and safety tests](03-evaluation-harness.md) | A Safe v1 | partly |
| [Module 04: Embeddings and vector store](04-embeddings-vector-store.md) | D Documents | partly (a baseline only) |
| [Module 05: Corpus ingestion and retrieval quality](05-corpus-retrieval.md) | D Documents | not started (harvester, chunker, metrics and a question set exist; no corpus is loaded) |
| [Module 06: Safety check, router and answers from data](06-safety-router-data-answers.md) | A Safe v1 for part 1; the review names no release for part 2 | partly (an emergency pre-check is live; nothing else) |
| [Module 07: Curated FAQ, the most trusted context](07-faq.md) | B Cards and FAQ | not started (an FAQ step exists inside the unwired ladder) |
| [Module 08: Gather context, one writer, hallucination checks](08-context-writer-checks.md) | B Cards and FAQ (cards and FAQ as context, the stronger number check), then D Documents (the rest) | partly |
| [Module 09: Semantic cache (optional)](09-semantic-cache.md) | none, optional | not started |
| [Module 10: Hebrew through translation](10-hebrew-translation.md) | C Hebrew | not started |
| [Module 11: The planner, intake conversation and plan writing](11-planner.md) | Plans | not started (the forms and two rules exist) |
| [Module 12: LLM-as-a-judge and consultant review](12-judge-consultant-review.md) | Plans | partly (LLM raters and agreement statistics) |
| [Module 13: Cost controls](13-cost-controls.md) | Launch | partly (a daily question limit and a cost log) |
| [Module 14: Privacy and launch readiness](14-privacy-launch.md) | A Safe v1 (the privacy minimum) and Launch (the final review) | not started |

New PRDs start from [_TEMPLATE.md](_TEMPLATE.md).
