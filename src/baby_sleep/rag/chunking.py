"""Split documents into chunks.

Only the naive baseline lives here for now: fixed-size windows over each section.
Chunking is your experiment (docs/RAG_LEARNING.md, step 4). Add new chunkers as
classes with the same ``chunk()`` method and register them in ``CHUNKERS`` so the
command line and the evaluation can compare them.
"""

from collections.abc import Callable, Iterable, Iterator
from typing import Protocol

from baby_sleep.rag.documents import Chunk, Document


class Chunker(Protocol):
    name: str

    def chunk(self, doc: Document) -> Iterator[Chunk]: ...


def make_chunk(doc: Document, n: int, heading: str, text: str) -> Chunk:
    """Build a chunk that inherits the document's metadata."""
    return Chunk(
        chunk_id=f"{doc.source_id}#{n}",
        source_id=doc.source_id,
        title=doc.title,
        heading=heading,
        text=text,
        doc_type=doc.doc_type,
        language=doc.language,
        topics=doc.topics,
        age_min_months=doc.age_min_months,
        age_max_months=doc.age_max_months,
        licence=doc.licence,
        url=doc.url,
        authors=doc.authors,
        year=doc.year,
        cites=doc.cites,
        reviewed_by=doc.reviewed_by,
    )


class FixedSizeChunker:
    """Baseline: windows of ``size`` characters with ``overlap`` characters shared.

    Windows never cross a section boundary, and each cut moves back to the nearest
    whitespace so words are not split. Deliberately simple: it is the bar every
    smarter chunker has to beat.
    """

    def __init__(self, size: int = 800, overlap: int = 100) -> None:
        if not 0 <= overlap < size:
            raise ValueError("overlap must be >= 0 and smaller than size")
        self.size, self.overlap = size, overlap
        self.name = f"fixed-{size}-{overlap}"

    def _windows(self, text: str) -> Iterator[str]:
        text = " ".join(text.split())
        start = 0
        while start < len(text):
            end = min(start + self.size, len(text))
            if end < len(text):
                space = text.rfind(" ", start + self.overlap + 1, end)
                end = space if space > start else end
            yield text[start:end].strip()
            if end >= len(text):
                break
            start = max(end - self.overlap, start + 1)

    def chunk(self, doc: Document) -> Iterator[Chunk]:
        n = 0
        for section in doc.sections:
            for window in self._windows(section.text):
                if window:
                    yield make_chunk(doc, n, section.heading, window)
                    n += 1


# Name -> factory taking keyword settings. Add your chunkers here.
CHUNKERS: dict[str, Callable[..., Chunker]] = {
    "fixed": FixedSizeChunker,
}


def chunk_all(chunker: Chunker, docs: Iterable[Document]) -> list[Chunk]:
    return [c for doc in docs for c in chunker.chunk(doc)]
