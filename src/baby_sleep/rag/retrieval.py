"""Question -> the most relevant chunks.

The baseline is dense retrieval only, with two filters: the baby's age and,
optionally, the language. Hybrid search (adding Postgres full-text search) and
reranking are your experiments (docs/RAG_LEARNING.md, step 6): add them as new
retriever classes with the same ``retrieve()`` method.
"""

from typing import Protocol

from pydantic import BaseModel

from baby_sleep.rag.documents import Chunk, Language
from baby_sleep.rag.embedding import Embedder
from baby_sleep.rag.store import InMemoryStore


class Hit(BaseModel):
    chunk: Chunk
    score: float


class Retriever(Protocol):
    name: str

    def retrieve(
        self,
        question: str,
        k: int = 5,
        age_months: float | None = None,
        language: Language | None = None,
    ) -> list[Hit]: ...


class DenseRetriever:
    """Embed the question, return the top-k chunks that pass the filters."""

    def __init__(self, embedder: Embedder, store: InMemoryStore) -> None:
        if embedder.name != store.embedder_name:
            raise ValueError(f"Index was built with {store.embedder_name!r}, not {embedder.name!r}")
        self.embedder, self.store = embedder, store
        self.name = f"dense[{embedder.name}|{store.chunker_name}]"

    def retrieve(
        self,
        question: str,
        k: int = 5,
        age_months: float | None = None,
        language: Language | None = None,
    ) -> list[Hit]:
        def keep(c: Chunk) -> bool:
            return c.covers_age(age_months) and (language is None or c.language == language)

        hits = self.store.search(self.embedder.embed_query(question), k=k, where=keep)
        return [Hit(chunk=c, score=s) for c, s in hits]
