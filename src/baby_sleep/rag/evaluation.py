"""Measure retrieval against a hand-written evaluation set.

Each question names the sources that hold its answer (``expected_sources``). For every
question we look at the top-k retrieved chunks and ask: did any of them come from an
expected source, and how high was the first one?

Metrics, per k and per language:

* hit rate@k  - share of questions with at least one expected source in the top k
* recall@k    - average share of a question's expected sources found in the top k
* MRR         - mean of 1 / rank of the first relevant chunk (0 if none in the top k)

Answer quality (faithfulness, key points covered) is step 7 in docs/RAG_LEARNING.md;
``key_points`` are stored here so that step can reuse the same file.
"""

import json
from collections import defaultdict
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from baby_sleep.rag.documents import Language
from baby_sleep.rag.retrieval import Hit, Retriever


class EvalQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    language: Language
    question: str
    age_months: float | None = None
    expected_sources: list[str] = Field(min_length=1)
    key_points: list[str] = Field(default_factory=list)
    notes: str = ""


def load_eval_set(path: Path) -> list[EvalQuestion]:
    out = []
    with path.open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if line.strip() and not line.lstrip().startswith("//"):
                try:
                    out.append(EvalQuestion.model_validate_json(line))
                except ValueError as e:
                    raise ValueError(f"{path}:{n}: {e}") from e
    ids = [q.id for q in out]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: question ids must be unique")
    return out


class QuestionResult(BaseModel):
    id: str
    language: Language
    first_relevant_rank: int | None  # 1-based, within the retrieved list
    found_sources: list[str]
    retrieved: list[str]  # chunk ids, best first


def score_question(q: EvalQuestion, hits: list[Hit]) -> QuestionResult:
    expected = set(q.expected_sources)
    rank = next((i for i, h in enumerate(hits, 1) if h.chunk.source_id in expected), None)
    found = sorted({h.chunk.source_id for h in hits} & expected)
    return QuestionResult(
        id=q.id,
        language=q.language,
        first_relevant_rank=rank,
        found_sources=found,
        retrieved=[h.chunk.chunk_id for h in hits],
    )


def _metrics(
    results: list[QuestionResult], questions: dict[str, EvalQuestion], k: int
) -> dict[str, float]:
    if not results:
        return {"n": 0, "hit_rate": 0.0, "recall": 0.0, "mrr": 0.0}
    hit = recall = rr = 0.0
    for r in results:
        rank = (
            r.first_relevant_rank if r.first_relevant_rank and r.first_relevant_rank <= k else None
        )
        hit += rank is not None
        rr += 1 / rank if rank else 0.0
        # Recompute "found" within the first k retrieved chunks.
        top_sources = {cid.rsplit("#", 1)[0] for cid in r.retrieved[:k]}
        expected = set(questions[r.id].expected_sources)
        recall += len(top_sources & expected) / len(expected)
    n = len(results)
    return {"n": n, "hit_rate": hit / n, "recall": recall / n, "mrr": rr / n}


class RetrievalReport(BaseModel):
    retriever: str
    ks: list[int]
    overall: dict[int, dict[str, float]]
    by_language: dict[str, dict[int, dict[str, float]]]
    results: list[QuestionResult]

    def table(self) -> str:
        """Plain-text summary: one row per language (and overall), one column group per k."""
        cols = "".join(f" | hit@{k}  rec@{k}  mrr@{k}" for k in self.ks)
        lines = [f"{self.retriever}", f"{'slice':<8} {'n':>3}{cols}"]
        rows = [("all", self.overall), *sorted(self.by_language.items())]
        for name, by_k in rows:
            n = int(next(iter(by_k.values()))["n"])
            cells = "".join(
                f" | {m['hit_rate']:.2f}   {m['recall']:.2f}   {m['mrr']:.2f} "
                for m in (by_k[k] for k in self.ks)
            )
            lines.append(f"{name:<8} {n:>3}{cells}")
        misses = [r.id for r in self.results if r.first_relevant_rank is None]
        if misses:
            lines.append(f"missed at k={max(self.ks)}: {', '.join(misses)}")
        return "\n".join(lines)


def evaluate_retrieval(
    retriever: Retriever,
    questions: list[EvalQuestion],
    ks: tuple[int, ...] = (1, 3, 5, 10),
    filter_language: bool = False,
) -> RetrievalReport:
    """Run every question once at max(k) and compute metrics for each k.

    ``filter_language=True`` only searches chunks in the question's language. Leave it
    off to measure cross-language retrieval (a Hebrew question finding English sources).
    """
    by_id = {q.id: q for q in questions}
    results = []
    for q in questions:
        hits = retriever.retrieve(
            q.question,
            k=max(ks),
            age_months=q.age_months,
            language=q.language if filter_language else None,
        )
        results.append(score_question(q, hits))
    groups: dict[str, list[QuestionResult]] = defaultdict(list)
    for r in results:
        groups[r.language].append(r)
    return RetrievalReport(
        retriever=retriever.name,
        ks=list(ks),
        overall={k: _metrics(results, by_id, k) for k in ks},
        by_language={lang: {k: _metrics(rs, by_id, k) for k in ks} for lang, rs in groups.items()},
        results=results,
    )


def save_report(report: RetrievalReport, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report.model_dump(), indent=2, ensure_ascii=False), encoding="utf-8")
