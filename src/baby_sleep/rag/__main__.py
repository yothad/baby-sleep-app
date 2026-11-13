"""RAG command line.

    uv run python -m baby_sleep.rag build-index --cards knowledge/cards \
        --out data/rag/index/baseline
    uv run python -m baby_sleep.rag evaluate --index data/rag/index/baseline
    uv run python -m baby_sleep.rag ask --index data/rag/index/baseline "she wakes at 5am"

Indexes and corpus downloads go under data/ (git-ignored). The evaluation set and
knowledge cards are committed.
"""

from pathlib import Path
from typing import Annotated

import typer

from baby_sleep.rag.chunking import CHUNKERS, chunk_all
from baby_sleep.rag.documents import Document, load_cards, load_jsonl
from baby_sleep.rag.embedding import make_embedder
from baby_sleep.rag.evaluation import evaluate_retrieval, load_eval_set, save_report
from baby_sleep.rag.retrieval import DenseRetriever
from baby_sleep.rag.store import InMemoryStore

app = typer.Typer(
    help="Build, query and evaluate the sleep-chatbot retrieval index.", no_args_is_help=True
)

DEFAULT_EVAL = Path("evaluation/questions.jsonl")


@app.command("build-index")
def build_index(
    out: Annotated[Path, typer.Option(help="Folder to write the index to")],
    corpus: Annotated[list[Path] | None, typer.Option(help="Harvester JSONL file(s)")] = None,
    cards: Annotated[Path | None, typer.Option(help="Folder of knowledge cards")] = None,
    chunker: Annotated[str, typer.Option(help=f"One of {sorted(CHUNKERS)}")] = "fixed",
    size: Annotated[int, typer.Option(help="Chunk size in characters")] = 800,
    overlap: Annotated[int, typer.Option(help="Overlap in characters")] = 100,
    embedder: Annotated[str, typer.Option(help="hashing, or st:<huggingface-model>")] = "hashing",
    query_prefix: str = "",
    passage_prefix: str = "",
) -> None:
    """Load documents, chunk, embed and save an index."""
    docs: list[Document] = []
    for path in corpus or []:
        docs.extend(load_jsonl(path))
    if cards:
        docs.extend(load_cards(cards))
    if not docs:
        raise typer.BadParameter("No documents: pass --corpus and/or --cards")
    ch = CHUNKERS[chunker](size=size, overlap=overlap)
    chunks = chunk_all(ch, docs)
    kwargs = (
        {"query_prefix": query_prefix, "passage_prefix": passage_prefix}
        if embedder.startswith("st:")
        else {}
    )
    emb = make_embedder(embedder, **kwargs)
    typer.echo(
        f"{len(docs)} documents -> {len(chunks)} chunks ({ch.name}); embedding with {emb.name}…"
    )
    store = InMemoryStore(emb.name, ch.name)
    store.add(chunks, emb.embed_documents([c.text for c in chunks]))
    store.save(out)
    typer.echo(f"Saved to {out}")


def _retriever(index: Path, query_prefix: str = "", passage_prefix: str = "") -> DenseRetriever:
    store = InMemoryStore.load(index)
    spec = (
        store.embedder_name
        if store.embedder_name.startswith("hashing")
        else f"st:{store.embedder_name}"
    )
    if spec.startswith("hashing"):
        emb = make_embedder("hashing", dim=int(spec.split("-")[1]))
    else:
        emb = make_embedder(spec, query_prefix=query_prefix, passage_prefix=passage_prefix)
    return DenseRetriever(emb, store)


@app.command()
def evaluate(
    index: Annotated[Path, typer.Option(help="Index folder from build-index")],
    eval_set: Annotated[
        Path, typer.Option("--eval", help="Evaluation questions (JSONL)")
    ] = DEFAULT_EVAL,
    same_language: Annotated[
        bool, typer.Option(help="Only search chunks in the question's language")
    ] = False,
    report: Annotated[Path | None, typer.Option(help="Also save the full report as JSON")] = None,
    query_prefix: str = "",
) -> None:
    """Score an index against the evaluation set."""
    questions = load_eval_set(eval_set)
    result = evaluate_retrieval(
        _retriever(index, query_prefix), questions, filter_language=same_language
    )
    typer.echo(result.table())
    if report:
        save_report(result, report)
        typer.echo(f"Report saved to {report}")


@app.command()
def ask(
    question: str,
    index: Annotated[Path, typer.Option(help="Index folder from build-index")],
    k: int = 5,
    age_months: float | None = None,
    query_prefix: str = "",
) -> None:
    """Show the top-k chunks for one question (for eyeballing results)."""
    for n, hit in enumerate(
        _retriever(index, query_prefix).retrieve(question, k=k, age_months=age_months), 1
    ):
        c = hit.chunk
        where = f"{c.title} > {c.heading}"
        typer.echo(f"\n{n}. [{hit.score:.3f}] {c.chunk_id} ({c.language}, {c.doc_type}) {where}")
        typer.echo(f"   {c.text[:300]}{'…' if len(c.text) > 300 else ''}")


if __name__ == "__main__":
    app()
