"""The cost ladder: each question stops at the first step that can answer it.

    1. data      answers computed from the baby's logs (no LLM)          -> DataAnswerer
    2. faq       curated, consultant-reviewed answers                    -> FAQ
    3. cache     earlier generated answers to similar general questions  -> SemanticCache
    4. rag       retrieved sources + a small model                       -> RagAnswerer

The FAQ and cache thresholds decide how often a paid call is skipped and how often a
parent gets a near-miss answer. Setting them from data is your task (docs/RAG_LEARNING.md,
step 8); the defaults here are placeholders.
"""

import json
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Literal, Protocol

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from baby_sleep.llm.gate import send
from baby_sleep.llm.prompts import GROUNDED_ANSWER_VERSION, GROUNDED_SYSTEM_PROMPT, format_sources
from baby_sleep.llm.provider import LLMProvider, LLMResult, Message
from baby_sleep.llm.redact import Redactor
from baby_sleep.rag.documents import Language
from baby_sleep.rag.embedding import Embedder, Vector
from baby_sleep.rag.retrieval import Retriever

Step = Literal["data", "faq", "cache", "rag", "no_sources"]


class Question(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    text: str
    redactor: Redactor | None = Field(default=None, exclude=True)  # the family's, for the gate
    language: Language
    age_months: float | None = None


class Answer(BaseModel):
    text: str
    step: Step
    sources: list[str] = Field(default_factory=list)  # source ids, for citations
    llm: LLMResult | None = None
    prompt_version: str | None = None
    similarity: float | None = None  # for faq / cache matches


# ---------- 1. data ----------


class DataAnswerer(Protocol):
    """Answers questions about the baby's own log ("when did she last sleep?")."""

    def try_answer(self, q: Question) -> Answer | None: ...


# ---------- 2. FAQ ----------


class FAQEntry(BaseModel):
    id: str
    language: Language
    question: str
    answer: str
    sources: list[str] = Field(default_factory=list)


def load_faq(path: Path) -> list[FAQEntry]:
    with path.open(encoding="utf-8") as f:
        return [
            FAQEntry.model_validate_json(line)
            for line in f
            if line.strip() and not line.startswith("//")
        ]


def _best_match(query: Vector, matrix: np.ndarray) -> tuple[int, float]:
    scores = matrix @ np.asarray(query, dtype=np.float32)
    i = int(np.argmax(scores))
    return i, float(scores[i])


class FAQ:
    """Match the question against FAQ questions in the same language."""

    def __init__(self, entries: Sequence[FAQEntry], embedder: Embedder, threshold: float) -> None:
        self.embedder, self.threshold = embedder, threshold
        self._by_lang: dict[str, tuple[list[FAQEntry], np.ndarray]] = {}
        for lang in {e.language for e in entries}:
            group = [e for e in entries if e.language == lang]
            vectors = embedder.embed_documents([e.question for e in group])
            self._by_lang[lang] = (group, np.asarray(vectors, dtype=np.float32))

    def try_answer(self, q: Question, query: Vector) -> Answer | None:
        if q.language not in self._by_lang:
            return None
        group, matrix = self._by_lang[q.language]
        i, score = _best_match(query, matrix)
        if score < self.threshold:
            return None
        e = group[i]
        return Answer(text=e.answer, step="faq", sources=e.sources, similarity=score)


# ---------- 3. semantic cache ----------


def age_band(months: float | None) -> str:
    """Coarse age buckets so a cached answer for a newborn isn't reused for a toddler."""
    if months is None:
        return "any"
    for limit, name in ((4, "0-4"), (8, "4-8"), (12, "8-12"), (24, "12-24")):
        if months < limit:
            return name
    return "24+"


class SemanticCache:
    """In-memory cache of generated answers to general questions, keyed by language and age band.

    Only store answers that contain no personal data (the ladder only caches RAG answers,
    which are built from the question and the documents, not from the baby's log).
    A database-backed version replaces this once the threshold is settled.
    """

    def __init__(self, threshold: float, max_entries: int = 5000) -> None:
        self.threshold, self.max_entries = threshold, max_entries
        self._items: dict[tuple[str, str], list[tuple[Vector, Answer]]] = {}

    def get(self, q: Question, query: Vector) -> Answer | None:
        items = self._items.get((q.language, age_band(q.age_months)), [])
        if not items:
            return None
        i, score = _best_match(query, np.asarray([v for v, _ in items], dtype=np.float32))
        if score < self.threshold:
            return None
        hit = items[i][1]
        return hit.model_copy(update={"step": "cache", "llm": None, "similarity": score})

    def put(self, q: Question, query: Vector, answer: Answer) -> None:
        items = self._items.setdefault((q.language, age_band(q.age_months)), [])
        items.append((query, answer))
        del items[: max(0, len(items) - self.max_entries)]


# ---------- 4. RAG ----------


class RagAnswerer:
    def __init__(
        self,
        retriever: Retriever,
        provider: LLMProvider,
        model: str,
        k: int = 4,
        min_score: float = 0.0,
        max_tokens: int = 400,
    ) -> None:
        self.retriever, self.provider, self.model = retriever, provider, model
        self.k, self.min_score, self.max_tokens = k, min_score, max_tokens

    def answer(self, q: Question) -> Answer:
        hits = [
            h
            for h in self.retriever.retrieve(q.text, k=self.k, age_months=q.age_months)
            if h.score >= self.min_score
        ]
        if not hits:
            return Answer(text="", step="no_sources")
        messages = [
            Message(role="system", content=GROUNDED_SYSTEM_PROMPT),
            Message(
                role="user", content=f"Sources:\n\n{format_sources(hits)}\n\nQuestion: {q.text}"
            ),
        ]
        result = send(
            self.provider, messages, self.model, self.max_tokens, redactor=q.redactor or Redactor()
        )
        return Answer(
            text=result.text,
            step="rag",
            sources=list(dict.fromkeys(h.chunk.source_id for h in hits)),
            llm=result,
            prompt_version=GROUNDED_ANSWER_VERSION,
        )


# ---------- the ladder ----------


class Ladder:
    def __init__(
        self,
        embedder: Embedder,
        rag: RagAnswerer,
        faq: FAQ | None = None,
        cache: SemanticCache | None = None,
        data: DataAnswerer | None = None,
        on_answer: Callable[[Question, Answer], None] | None = None,
    ) -> None:
        self.embedder, self.rag, self.faq, self.cache, self.data = embedder, rag, faq, cache, data
        self.on_answer = on_answer  # e.g. write an llm_calls row

    def answer(self, q: Question) -> Answer:
        ans = self._answer(q)
        if self.on_answer:
            self.on_answer(q, ans)
        return ans

    def _answer(self, q: Question) -> Answer:
        if self.data and (ans := self.data.try_answer(q)):
            return ans
        query = self.embedder.embed_query(q.text)  # one embedding, shared by FAQ and cache
        if self.faq and (ans := self.faq.try_answer(q, query)):
            return ans
        if self.cache and (ans := self.cache.get(q, query)):
            return ans
        ans = self.rag.answer(q)
        if self.cache and ans.step == "rag":
            self.cache.put(q, query, ans)
        return ans


def answer_log_fields(
    q: Question, a: Answer, prices: dict[str, tuple[float, float]]
) -> dict[str, object]:
    """Fields for one llm_calls row (no question text, so no personal data in the log)."""
    from baby_sleep.llm.provider import cost_usd

    return {
        "step": a.step,
        "language": q.language,
        "prompt_version": a.prompt_version,
        "model": a.llm.model if a.llm else None,
        "input_tokens": a.llm.input_tokens if a.llm else 0,
        "output_tokens": a.llm.output_tokens if a.llm else 0,
        "cost_usd": cost_usd(a.llm, prices) if a.llm else 0.0,
        "latency_ms": a.llm.latency_ms if a.llm else 0,
        "similarity": a.similarity,
        "sources": json.dumps(a.sources),
    }
