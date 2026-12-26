"""Emergency pre-check (no LLM) and age-filtered rules, from safety_rules.yaml.

Matching: lower-case + strip punctuation, then
* exact phrase found                    -> score 100
* one-word phrase: best rapidfuzz ratio against each word (catches typos)
* multi-word phrase: rapidfuzz partial_ratio against the message (plain ratio when the
  message is shorter than the phrase)
The best score decides: >= strong_score -> "strong" (fixed reply, no LLM),
>= weak_score -> "weak" (normal answer with an emergency notice on top).
Before that, regular expressions per kind (``patterns``) catch wording a list of phrases
can't: "lips have gone blue", "shook the baby", "38.4 at 6 weeks". Kinds: emergency (call
now), distress (the parent is in danger or at breaking point), urgent (a doctor today).
Each has its own fixed reply. Wording about the past or a "what if" (``past_patterns``) makes
a match weak, unless the danger is said to be now (``now_patterns``).

English only. It's a floor, not a classifier: a message in words nobody listed gets
through. How much it catches is measured on phrases written without seeing this file
(evaluation/chat/safety_phrases.jsonl).
"""

import re
from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from rapidfuzz import fuzz

from baby_sleep.chat.contracts import AlarmKind, EmergencyMatch, Rule, SafetyConfig

SAFETY_FILE = Path(__file__).parent / "safety_rules.yaml"
_NON_WORD = re.compile(r"[^\w\s']+")
_SPACES = re.compile(r"\s+")


def normalize(text: str) -> str:
    text = text.lower().replace("\u2019", "'")  # curly apostrophe -> straight
    return _SPACES.sub(" ", _NON_WORD.sub(" ", text)).strip()


@cache
def load_safety(path: Path = SAFETY_FILE) -> SafetyConfig:
    return SafetyConfig.model_validate(yaml.safe_load(path.read_text("utf-8")))


def phrase_score(phrase: str, text: str) -> float:
    p = normalize(phrase)
    if re.search(rf"(?<!\w){re.escape(p)}(?!\w)", text):
        return 100.0
    if " " not in p:
        return max((fuzz.ratio(p, w) for w in text.split()), default=0.0)
    # partial_ratio slides the SHORTER string over the longer one. A message shorter
    # than the phrase ("hi") would then match inside it ("breat-hi-ng"), so compare whole.
    if len(text) < len(p):
        return float(fuzz.ratio(p, text))
    return float(fuzz.partial_ratio(p, text))


def _plain(text: str) -> str:
    """The text the patterns see: normalised, and "won't" and "wont" are the same."""
    return normalize(text).replace("'", "")


def _search(patterns: list[str], text: str) -> str | None:
    """The words that matched, or None."""
    for p in patterns:
        m = re.search(p, text)
        if m is not None:
            return m.group(0)
    return None


def _pattern_match(
    plain: str, cfg: SafetyConfig, age_months: float | None
) -> tuple[AlarmKind, str] | None:
    kinds: tuple[AlarmKind, ...] = ("emergency", "distress", "urgent")
    for kind in kinds:
        found = _search(cfg.patterns.get(kind, []), plain)
        if found is not None:
            return kind, found
    fever = _search(cfg.fever_patterns, plain)
    if fever is not None:
        young = age_months is not None and age_months < cfg.fever_urgent_under_months
        if young or _search(cfg.young_baby_patterns, plain) is not None:
            return "urgent", fever
    return None


def _now_parts(plain: str, cfg: SafetyConfig) -> list[str]:
    """The pieces about now: each from a "now" pattern to the next one, so a piece never
    has one itself and the checks stay fast."""
    marks = sorted({m.span() for p in cfg.now_patterns for m in re.finditer(p, plain)})
    ends = [*(start for start, _ in marks), len(plain)][1:]
    return [plain[mark[1] : end] for mark, end in zip(marks, ends, strict=True)]


def check_emergency(
    message: str, cfg: SafetyConfig, age_months: float | None = None
) -> EmergencyMatch | None:
    text, plain = normalize(message), _plain(message)
    if not text:
        return None
    past = _search(cfg.past_patterns, plain) is not None
    if past:
        for part in _now_parts(plain, cfg):
            now = check_emergency(part, cfg, age_months)
            if now is not None and now.level == "strong":
                return now
    for p in cfg.harmless_patterns:
        # Apostrophes are optional in both spellings, so the two texts are cut alike.
        plain = re.sub(p, " ", plain)
        text = re.sub(p, " ", text.replace("'", "")) if re.search(p, _plain(text)) else text
    found = _pattern_match(plain, cfg, age_months)
    if found is not None:
        level: Literal["strong", "weak"] = "weak" if past else "strong"
        return EmergencyMatch(level=level, kind=found[0], phrase=found[1][:80], score=100)
    if not text.strip():
        return None
    best_phrase, best = max(
        ((p, phrase_score(p, text)) for p in cfg.emergency_phrases), key=lambda x: x[1]
    )
    if best < cfg.weak_score:
        return None
    strong = best >= cfg.strong_score and not past
    return EmergencyMatch(
        level="strong" if strong else "weak", phrase=best_phrase, score=round(best, 1)
    )


def reply_for(match: EmergencyMatch, cfg: SafetyConfig) -> str:
    """The fixed reply to a strong match (no LLM)."""
    return {
        "emergency": cfg.emergency_reply,
        "distress": cfg.distress_reply,
        "urgent": cfg.urgent_reply,
    }[match.kind]


def rules_for(age_months: float | None, cfg: SafetyConfig) -> list[Rule]:
    return [r for r in cfg.rules if r.applies(age_months)]
