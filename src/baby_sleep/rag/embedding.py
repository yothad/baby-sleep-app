"""Turn text into vectors.

Two embedders to start with:

* ``HashingEmbedder`` - no model, no download: hashes words into a fixed-size vector.
  It is a lexical baseline (close to keyword search) and keeps tests fast. Any real
  embedding model should beat it clearly on the evaluation set.
* ``SentenceTransformerEmbedder`` - any open model from Hugging Face, run locally.
  Install with ``uv sync --group rag``. Which model to use for Hebrew + English is your
  experiment (docs/RAG_LEARNING.md, step 5).

Queries and passages are embedded by separate methods because some models (the E5
family, for example) expect different prefixes for each.
"""

import hashlib
import math
import re
from collections.abc import Callable, Sequence
from typing import Protocol

Vector = list[float]


class Embedder(Protocol):
    name: str
    dim: int

    def embed_documents(self, texts: Sequence[str]) -> list[Vector]: ...

    def embed_query(self, text: str) -> Vector: ...


_WORD = re.compile(r"\w+", re.UNICODE)


def _normalise(v: Vector) -> Vector:
    norm = math.sqrt(sum(x * x for x in v))
    return [x / norm for x in v] if norm else v


class HashingEmbedder:
    """Bag of words hashed into ``dim`` buckets, L2-normalised. Works for Hebrew too."""

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim
        self.name = f"hashing-{dim}"

    def _embed(self, text: str) -> Vector:
        v = [0.0] * self.dim
        for word in _WORD.findall(text.lower()):
            h = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=8).digest(), "big")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        return _normalise(v)

    def embed_documents(self, texts: Sequence[str]) -> list[Vector]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> Vector:
        return self._embed(text)


class SentenceTransformerEmbedder:
    """A local Hugging Face model through the sentence-transformers library.

    ``query_prefix`` / ``passage_prefix``: set them when the model card asks for them,
    e.g. "query: " and "passage: " for E5 models.
    """

    def __init__(
        self,
        model: str,
        query_prefix: str = "",
        passage_prefix: str = "",
        batch_size: int = 32,
    ) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as e:  # pragma: no cover - depends on the optional group
            raise RuntimeError("Install the RAG extras first: uv sync --group rag") from e
        self._model = SentenceTransformer(model)
        self.dim = int(self._model.get_sentence_embedding_dimension() or 0)
        self.name = model
        self.query_prefix, self.passage_prefix, self.batch_size = (
            query_prefix,
            passage_prefix,
            batch_size,
        )

    def embed_documents(self, texts: Sequence[str]) -> list[Vector]:
        out = self._model.encode(
            [self.passage_prefix + t for t in texts],
            batch_size=self.batch_size,
            normalize_embeddings=True,
            show_progress_bar=len(texts) > 200,
        )
        return [list(map(float, row)) for row in out]

    def embed_query(self, text: str) -> Vector:
        out = self._model.encode([self.query_prefix + text], normalize_embeddings=True)
        return list(map(float, out[0]))


# Name -> factory. "st:<model>" loads any sentence-transformers model.
EMBEDDERS: dict[str, Callable[..., Embedder]] = {
    "hashing": HashingEmbedder,
}


def make_embedder(spec: str, **kwargs: object) -> Embedder:
    """``hashing`` or ``st:<huggingface-model-id>``."""
    if spec.startswith("st:"):
        return SentenceTransformerEmbedder(spec.removeprefix("st:"), **kwargs)  # type: ignore[arg-type]
    if spec not in EMBEDDERS:
        raise ValueError(f"Unknown embedder {spec!r}; use one of {sorted(EMBEDDERS)} or st:<model>")
    return EMBEDDERS[spec](**kwargs)
