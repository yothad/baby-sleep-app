"""Documents and chunks: the units that flow through the RAG pipeline.

A ``Document`` is one source (a paper, a government page, a knowledge card) split into
sections. A ``Chunk`` is a piece of a document small enough to embed, carrying the
metadata from docs/CORPUS.md so retrieval can filter by language and age and the
chatbot can cite the source.
"""

import json
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

DocType = Literal[
    "card", "guideline", "systematic_review", "review", "rct", "observational", "gov_page", "other"
]
Language = Literal["he", "en"]


class Section(BaseModel):
    heading: str = ""
    text: str


class Document(BaseModel):
    model_config = ConfigDict(extra="ignore")

    source_id: str
    title: str
    doc_type: DocType = "other"
    language: Language = "en"
    topics: list[str] = Field(default_factory=list)
    age_min_months: int | None = None
    age_max_months: int | None = None
    licence: str = ""
    verbatim_required: bool = False
    url: str = ""
    authors: str = ""  # papers: CC BY text may only be shown with credit to the authors
    year: int | None = None
    cites: list[str] = Field(default_factory=list)  # cards: ids from planning/data/sources.json
    reviewed_by: str = ""  # cards: empty = not checked by a consultant yet
    trigger: str = ""  # cards: when code should pick the card; a note, nothing evaluates it yet
    sections: list[Section]


class Chunk(BaseModel):
    chunk_id: str  # "<source_id>#<n>", stable for the same chunking settings
    source_id: str
    title: str
    heading: str
    text: str
    doc_type: DocType
    language: Language
    topics: list[str]
    age_min_months: int | None
    age_max_months: int | None
    licence: str
    url: str
    # Defaults, so an index saved before these fields existed still loads.
    authors: str = ""
    year: int | None = None
    cites: list[str] = Field(default_factory=list)
    reviewed_by: str = ""

    def covers_age(self, months: float | None) -> bool:
        """True if the chunk applies to a baby of this age (unknown ages always match)."""
        if months is None:
            return True
        lo = self.age_min_months if self.age_min_months is not None else 0
        hi = self.age_max_months if self.age_max_months is not None else 10_000
        return lo <= months <= hi


# ---------- loaders ----------


def load_jsonl(path: Path) -> Iterator[Document]:
    """Read harvester output (scripts/harvest_europepmc.py): one document per line.

    The abstract becomes the first section so short records still have text.
    """
    with path.open(encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            rec = json.loads(line)
            sections = (
                [Section(heading="Abstract", text=rec["abstract"])] if rec.get("abstract") else []
            )
            sections += [Section(**s) for s in rec.get("sections", []) if s.get("text")]
            if not sections:
                continue
            yield Document(
                source_id=rec["source_id"],
                title=rec.get("title", ""),
                doc_type=rec.get("doc_type", "other"),
                language=rec.get("language", "en"),
                topics=rec.get("topics", []),
                age_min_months=rec.get("age_min_months"),
                age_max_months=rec.get("age_max_months"),
                licence=rec.get("licence", ""),
                url=rec.get("source_url", ""),
                authors=rec.get("authors") or "",
                year=rec.get("year") or None,
                sections=sections,
            )


def _parse_front_matter(raw: str) -> tuple[dict[str, str], str]:
    """Split ``key: value`` lines between two ``---`` lines from the body."""
    if not raw.startswith("---"):
        return {}, raw
    head, _, body = raw[3:].partition("\n---")
    meta = {}
    for line in head.strip().splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip()] = value.strip()
    return meta, body.lstrip("\n")


def _split_markdown(body: str) -> list[Section]:
    """One section per ``#``/``##``/``###`` heading; text before the first heading is kept."""
    sections: list[Section] = []
    heading, lines = "", list[str]()
    body = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)  # authoring notes are not content
    for line in body.splitlines():
        if line.startswith("#"):
            if "".join(lines).strip():
                sections.append(Section(heading=heading, text="\n".join(lines).strip()))
            heading, lines = line.lstrip("#").strip(), []
        else:
            lines.append(line)
    if "".join(lines).strip():
        sections.append(Section(heading=heading, text="\n".join(lines).strip()))
    return sections


def _comma_list(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def load_card(path: Path) -> Document:
    """Read one knowledge card (Markdown with front matter, see knowledge/cards/_TEMPLATE.md)."""
    meta, body = _parse_front_matter(path.read_text(encoding="utf-8"))

    def as_int(key: str) -> int | None:
        return int(meta[key]) if meta.get(key) else None

    return Document(
        source_id=meta.get("source_id") or f"card:{path.stem}",
        title=meta.get("title", path.stem),
        doc_type="card",
        language=meta.get("language", "en"),
        topics=_comma_list(meta.get("topics", "")),
        age_min_months=as_int("age_min_months"),
        age_max_months=as_int("age_max_months"),
        licence=meta.get("licence", "own content"),
        url=meta.get("url", ""),
        cites=_comma_list(meta.get("cites", "")),
        reviewed_by=meta.get("reviewed_by", ""),
        trigger=meta.get("trigger", ""),
        sections=_split_markdown(body),
    )


def load_cards(folder: Path) -> Iterator[Document]:
    """All cards in a folder; files starting with ``_`` (templates) are skipped."""
    for path in sorted(folder.glob("**/*.md")):
        if not path.name.startswith("_"):
            yield load_card(path)
