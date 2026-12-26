"""Every knowledge card is complete (Module 1): a card with a gap fails here, by name."""

import json
import re
from pathlib import Path

import pytest

from baby_sleep.rag.documents import Document, load_card, load_cards

ROOT = Path(__file__).parents[1]
CARDS = ROOT / "knowledge" / "cards"
SOURCES = ROOT / "src" / "baby_sleep" / "planning" / "data" / "sources.json"
HEADINGS = [
    "The problem",
    "What to check",
    "What to try, in this order",
    "When to get help",
]


def problems(card: Document) -> list[str]:
    """What is missing or wrong in the card; empty when it is complete."""
    known = {s["id"] for s in json.loads(SOURCES.read_text(encoding="utf-8"))}
    found = []
    if [s.heading for s in card.sections] != HEADINGS:
        found.append(f"sections must be {HEADINGS}")
    lo, hi = card.age_min_months, card.age_max_months
    if lo is None or hi is None or lo >= hi:
        found.append("age range")
    if not card.topics:
        found.append("topics")
    if not card.trigger:
        found.append("trigger")
    if not card.cites:
        found.append("cites")
    found += [f"unknown source {c}" for c in card.cites if c not in known]
    if card.reviewed_by and not re.fullmatch(r".+, \d{4}-\d{2}-\d{2}", card.reviewed_by):
        found.append('reviewed_by must be "name, YYYY-MM-DD" or empty')
    return found


def test_all_cards_are_complete() -> None:
    cards = list(load_cards(CARDS))
    assert len(cards) >= 3
    assert {c.source_id: p for c in cards if (p := problems(c))} == {}
    assert len({c.source_id for c in cards}) == len(cards)


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("# When to get help", "# Other", "sections"),
        ("age_max_months: 36", "age_max_months:", "age range"),
        ("topics: early_waking, circadian", "topics:", "topics"),
        ("trigger: median_wake_time < 06:00", "trigger:", "trigger"),
        ("cites: aasm_2016_consensus", "cites: no_such_source", "unknown source no_such_source"),
        ("reviewed_by: Yotam, 2026-12-26", "reviewed_by: yes", "reviewed_by"),
    ],
)
def test_a_card_with_a_gap_is_caught(tmp_path: Path, old: str, new: str, problem: str) -> None:
    text = (CARDS / "early-waking.en.md").read_text(encoding="utf-8")
    assert old in text
    path = tmp_path / "broken.md"
    path.write_text(text.replace(old, new), encoding="utf-8")
    assert any(p.startswith(problem) for p in problems(load_card(path)))


def test_an_unsigned_card_is_not_reviewed(tmp_path: Path) -> None:
    text = (CARDS / "early-waking.en.md").read_text(encoding="utf-8")
    path = tmp_path / "unsigned.md"
    path.write_text(re.sub(r"(?m)^reviewed_by:.*$", "reviewed_by:", text), encoding="utf-8")
    assert load_card(path).reviewed_by == ""
