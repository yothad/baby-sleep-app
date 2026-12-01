"""Keep chunk vectors and search them by cosine similarity.

``InMemoryStore`` is for experiments: it saves to a folder (chunks.jsonl + vectors.npy +
index.json) so you can build an index once and evaluate it many times. Vectors are
normalised by the embedders, so cosine similarity is a dot product.

The production store will be pgvector in Supabase. It waits for your embedding choice
because the vector column's size depends on the model.
"""

import json
from collections.abc import Callable, Sequence
from pathlib import Path

import numpy as np

from baby_sleep.rag.documents import Chunk
from baby_sleep.rag.embedding import Vector


class InMemoryStore:
    def __init__(self, embedder_name: str, chunker_name: str) -> None:
        self.embedder_name, self.chunker_name = embedder_name, chunker_name
        self.chunks: list[Chunk] = []
        self._matrix = np.zeros((0, 0), dtype=np.float32)

    def __len__(self) -> int:
        return len(self.chunks)

    def add(self, chunks: Sequence[Chunk], vectors: Sequence[Vector]) -> None:
        if len(chunks) != len(vectors):
            raise ValueError("chunks and vectors must have the same length")
        if not chunks:
            return
        new = np.asarray(vectors, dtype=np.float32)
        self._matrix = new if not self.chunks else np.vstack([self._matrix, new])
        self.chunks.extend(chunks)

    def search(
        self,
        query: Vector,
        k: int = 5,
        where: Callable[[Chunk], bool] | None = None,
    ) -> list[tuple[Chunk, float]]:
        """Top-k chunks by similarity; ``where`` filters chunks before ranking."""
        if not self.chunks:
            return []
        scores = self._matrix @ np.asarray(query, dtype=np.float32)
        order = np.argsort(-scores)
        out: list[tuple[Chunk, float]] = []
        for i in order:
            chunk = self.chunks[int(i)]
            if where is None or where(chunk):
                out.append((chunk, float(scores[i])))
                if len(out) == k:
                    break
        return out

    # ---------- persistence ----------

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "chunks.jsonl").open("w", encoding="utf-8") as f:
            for c in self.chunks:
                f.write(c.model_dump_json() + "\n")
        np.save(folder / "vectors.npy", self._matrix)
        meta = {"embedder": self.embedder_name, "chunker": self.chunker_name, "chunks": len(self)}
        (folder / "index.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, folder: Path) -> "InMemoryStore":
        meta = json.loads((folder / "index.json").read_text(encoding="utf-8"))
        store = cls(meta["embedder"], meta["chunker"])
        with (folder / "chunks.jsonl").open(encoding="utf-8") as f:
            store.chunks = [Chunk.model_validate_json(line) for line in f if line.strip()]
        store._matrix = np.load(folder / "vectors.npy")
        return store
