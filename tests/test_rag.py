"""RAG building blocks: chunking, embedding, store, retrieval, evaluation metrics."""

import json
from pathlib import Path

import pytest

from baby_sleep.planning.rules import sources
from baby_sleep.rag.chunking import FixedSizeChunker, chunk_all
from baby_sleep.rag.documents import Chunk, Document, Section, load_card, load_cards, load_jsonl
from baby_sleep.rag.embedding import HashingEmbedder
from baby_sleep.rag.evaluation import EvalQuestion, evaluate_retrieval, load_eval_set
from baby_sleep.rag.retrieval import DenseRetriever
from baby_sleep.rag.store import InMemoryStore

REPO = Path(__file__).resolve().parents[1]


def doc(
    source_id: str, text: str, language: str = "en", age: tuple[int, int] | None = None
) -> Document:
    return Document(
        source_id=source_id,
        title=source_id,
        language=language,  # type: ignore[arg-type]
        age_min_months=age[0] if age else None,
        age_max_months=age[1] if age else None,
        sections=[Section(heading="h", text=text)],
    )


DOCS = [
    doc(
        "card:early-waking", "Early waking before 6am: keep the room dark and check bedtime timing."
    ),
    doc("card:naps", "Short naps of 30 minutes are common; lengthen wake windows gradually."),
    doc(
        "card:safe-sleep", "Always put the baby on the back to sleep in an empty cot.", age=(0, 12)
    ),
    doc(
        "card:early-waking-he",
        "התעוררות מוקדמת לפני שש בבוקר: חדר חשוך ושעת שינה מתאימה.",
        language="he",
    ),
]


def build() -> DenseRetriever:
    emb, ch = HashingEmbedder(dim=256), FixedSizeChunker(size=200, overlap=20)
    chunks = chunk_all(ch, DOCS)
    store = InMemoryStore(emb.name, ch.name)
    store.add(chunks, emb.embed_documents([c.text for c in chunks]))
    return DenseRetriever(emb, store)


# ---------- chunking ----------


def test_fixed_chunker_windows_overlap_and_keep_metadata() -> None:
    text = " ".join(f"word{i}" for i in range(400))
    chunks = list(FixedSizeChunker(size=200, overlap=50).chunk(doc("d", text, age=(4, 12))))
    assert len(chunks) > 5
    assert all(len(c.text) <= 200 for c in chunks)
    assert chunks[0].text.split()[-1] in chunks[1].text  # overlap carries the last word over
    assert [c.chunk_id for c in chunks[:2]] == ["d#0", "d#1"]
    assert all(c.age_min_months == 4 and c.source_id == "d" for c in chunks)
    joined = " ".join(c.text for c in chunks)
    assert all(f"word{i}" in joined for i in range(400))  # nothing lost


def test_fixed_chunker_rejects_bad_overlap() -> None:
    with pytest.raises(ValueError):
        FixedSizeChunker(size=100, overlap=100)


# ---------- embedding / store / retrieval ----------


def test_hashing_embedder_is_deterministic_and_normalised() -> None:
    emb = HashingEmbedder(dim=64)
    a, b = emb.embed_query("night waking"), emb.embed_documents(["night waking"])[0]
    assert a == b
    assert sum(x * x for x in a) == pytest.approx(1.0)


def test_retrieval_ranks_the_matching_card_first_and_filters() -> None:
    r = build()
    assert r.retrieve("why does she wake before 6am", k=1)[0].chunk.source_id == "card:early-waking"
    hebrew = r.retrieve("התעוררות מוקדמת בבוקר", k=1, language="he")
    assert hebrew[0].chunk.source_id == "card:early-waking-he"
    # The safe-sleep card only covers 0-12 months.
    assert all(
        h.chunk.source_id != "card:safe-sleep"
        for h in r.retrieve("back to sleep", k=4, age_months=24)
    )


def test_store_save_and_load_round_trip(tmp_path: Path) -> None:
    r = build()
    r.store.save(tmp_path / "idx")
    loaded = InMemoryStore.load(tmp_path / "idx")
    assert len(loaded) == len(r.store) and loaded.embedder_name == r.store.embedder_name
    again = DenseRetriever(r.embedder, loaded)
    assert again.retrieve("short naps", k=1)[0].chunk.source_id == "card:naps"


def test_retriever_refuses_an_index_built_with_another_embedder() -> None:
    r = build()
    with pytest.raises(ValueError):
        DenseRetriever(HashingEmbedder(dim=32), r.store)


# ---------- evaluation ----------


def test_metrics_on_a_known_case() -> None:
    questions = [
        EvalQuestion(
            id="q1",
            language="en",
            question="waking before 6am",
            expected_sources=["card:early-waking"],
        ),
        EvalQuestion(
            id="q2",
            language="en",
            question="tummy or back",
            expected_sources=["card:does-not-exist"],
        ),
    ]
    report = evaluate_retrieval(build(), questions, ks=(1, 3))
    assert report.overall[1]["hit_rate"] == 0.5  # q1 found at rank 1, q2 never
    assert report.overall[3]["mrr"] == 0.5
    assert report.results[1].first_relevant_rank is None
    assert "missed at k=3: q2" in report.table()


def test_example_eval_set_is_valid() -> None:
    questions = load_eval_set(REPO / "evaluation" / "questions.example.jsonl")
    assert {q.language for q in questions} == {"en"}  # decision 0023


def test_eval_set_rejects_duplicate_ids(tmp_path: Path) -> None:
    line = json.dumps({"id": "x", "language": "en", "question": "?", "expected_sources": ["a"]})
    path = tmp_path / "q.jsonl"
    path.write_text(f"{line}\n{line}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unique"):
        load_eval_set(path)


# ---------- loaders ----------


def test_load_card_template() -> None:
    card = load_card(REPO / "knowledge" / "cards" / "_TEMPLATE.md")
    assert card.source_id == "card:early-waking" and card.doc_type == "card"
    assert card.topics == ["early_waking", "circadian"]
    assert [s.heading for s in card.sections][-1] == "When to get help"
    assert card.cites == ["aasm_2016_consensus", "convention_consultant_practice"]
    assert card.trigger == "median_wake_time < 06:00"
    assert card.reviewed_by == ""


def test_chunks_keep_what_a_citation_needs() -> None:
    card = doc("card:x", "Some text.").model_copy(
        update={"cites": ["aasm_2016_consensus"], "reviewed_by": "A. Consultant"}
    )
    paper = doc("pmc:1", "Some text.").model_copy(update={"authors": "Smith J.", "year": 2019})
    card_chunk, paper_chunk = chunk_all(FixedSizeChunker(), [card, paper])
    assert (card_chunk.cites, card_chunk.reviewed_by) == (["aasm_2016_consensus"], "A. Consultant")
    assert (paper_chunk.authors, paper_chunk.year) == ("Smith J.", 2019)


def test_chunk_saved_before_the_citation_fields_still_loads() -> None:
    (chunk,) = chunk_all(FixedSizeChunker(), [doc("d", "Some text.")])
    old = chunk.model_dump(exclude={"authors", "year", "cites", "reviewed_by"})
    assert Chunk.model_validate(old) == chunk


def test_every_knowledge_card_is_complete_and_cites_known_sources() -> None:
    cards = list(load_cards(REPO / "knowledge" / "cards"))
    assert cards
    assert len({c.source_id for c in cards}) == len(cards)
    for card in cards:
        assert card.cites and set(card.cites) <= set(sources()), card.source_id
        assert card.trigger, card.source_id
        assert card.age_min_months is not None and card.age_max_months is not None
        assert [s.heading for s in card.sections] == [
            "The problem",
            "What to check",
            "What to try, in this order",
            "When to get help",
        ], card.source_id


def test_load_jsonl_uses_abstract_and_sections(tmp_path: Path) -> None:
    rec = {
        "source_id": "pmc:1",
        "title": "T",
        "doc_type": "rct",
        "abstract": "Abstract text.",
        "sections": [
            {"heading": "Methods", "text": "Method text."},
            {"heading": "Empty", "text": ""},
        ],
        "licence": "CC BY 4.0",
        "source_url": "https://example.org",
        "authors": "Smith J, Levi R.",
        "year": "2019",  # Europe PMC sends the year as text
    }
    path = tmp_path / "c.jsonl"
    path.write_text(json.dumps(rec) + "\n", encoding="utf-8")
    (d,) = list(load_jsonl(path))
    assert [s.heading for s in d.sections] == ["Abstract", "Methods"]
    assert d.url == "https://example.org"
    assert (d.authors, d.year) == ("Smith J, Levi R.", 2019)
