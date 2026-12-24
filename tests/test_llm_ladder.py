"""The cost ladder answers from the cheapest step that can, and logs no question text."""

import pytest

from baby_sleep.llm.ladder import (
    FAQ,
    Answer,
    FAQEntry,
    Ladder,
    Question,
    RagAnswerer,
    SemanticCache,
    age_band,
    answer_log_fields,
)
from baby_sleep.llm.provider import FakeProvider, LLMResult, cost_usd
from baby_sleep.rag.chunking import FixedSizeChunker, chunk_all
from baby_sleep.rag.documents import Document, Section
from baby_sleep.rag.embedding import HashingEmbedder
from baby_sleep.rag.retrieval import DenseRetriever
from baby_sleep.rag.store import InMemoryStore

EMB = HashingEmbedder(dim=256)


def retriever() -> DenseRetriever:
    docs = [
        Document(
            source_id="card:naps",
            title="Naps",
            sections=[Section(text="Short naps of 30 minutes are common.")],
        ),
        Document(
            source_id="card:early",
            title="Early",
            sections=[Section(text="Early waking before 6am: keep it dark.")],
        ),
    ]
    ch = FixedSizeChunker(size=200, overlap=0)
    chunks = chunk_all(ch, docs)
    store = InMemoryStore(EMB.name, ch.name)
    store.add(chunks, EMB.embed_documents([c.text for c in chunks]))
    return DenseRetriever(EMB, store)


def ladder(
    provider: FakeProvider,
    faq_entries: list[FAQEntry] | None = None,
    log: list[Answer] | None = None,
) -> Ladder:
    rag = RagAnswerer(retriever(), provider, model="small", k=2, min_score=0.1)
    faq = FAQ(faq_entries or [], EMB, threshold=0.9) if faq_entries else None
    return Ladder(
        EMB,
        rag,
        faq=faq,
        cache=SemanticCache(threshold=0.95),
        on_answer=(lambda q, a: log.append(a)) if log is not None else None,
    )


def test_faq_match_skips_the_llm() -> None:
    provider = FakeProvider()
    entry = FAQEntry(
        id="f1", language="en", question="How long should naps be?", answer="Usually 1-2 hours."
    )
    a = ladder(provider, [entry]).answer(Question(text="How long should naps be?", language="en"))
    assert a.step == "faq" and a.text == "Usually 1-2 hours." and not provider.calls


def test_faq_in_another_language_does_not_match() -> None:
    provider = FakeProvider()
    entry = FAQEntry(id="f1", language="he", question="naps", answer="x")
    a = ladder(provider, [entry]).answer(Question(text="short naps 30 minutes", language="en"))
    assert a.step == "rag"


def test_rag_then_cache_on_the_same_question() -> None:
    provider = FakeProvider()
    log: list[Answer] = []
    lad = ladder(provider, log=log)
    q = Question(text="why are her naps only 30 minutes", language="en", age_months=6)
    first, second = lad.answer(q), lad.answer(q)
    assert (first.step, second.step) == ("rag", "cache")
    assert len(provider.calls) == 1  # the second answer cost nothing
    assert "card:naps" in first.sources and first.prompt_version
    assert [a.step for a in log] == ["rag", "cache"]
    # The system prompt carries the language instructions; sources go in the user message.
    messages = provider.calls[0][0]
    assert messages[0].role == "system" and "[1]" in messages[1].content


def test_cache_does_not_cross_age_bands() -> None:
    provider = FakeProvider()
    lad = ladder(provider)
    lad.answer(Question(text="naps 30 minutes", language="en", age_months=3))
    a = lad.answer(Question(text="naps 30 minutes", language="en", age_months=18))
    assert a.step == "rag" and len(provider.calls) == 2
    assert age_band(3) != age_band(18)


def test_no_sources_means_no_llm_call() -> None:
    provider = FakeProvider()
    a = ladder(provider).answer(Question(text="zzz qqq unrelated", language="en"))
    assert a.step == "no_sources" and not provider.calls


def test_cost_and_log_fields() -> None:
    result = LLMResult(
        text="x", model="small", input_tokens=1_000_000, output_tokens=500_000, latency_ms=5
    )
    assert cost_usd(result, {"small": (0.1, 0.4)}) == pytest.approx(0.3)
    fields = answer_log_fields(
        Question(text="private question", language="he"),
        Answer(text="x", step="rag", llm=result),
        {"small": (0.1, 0.4)},
    )
    assert fields["cost_usd"] == pytest.approx(0.3) and "private question" not in str(
        fields.values()
    )
