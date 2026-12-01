"""Emergency pre-check (no LLM) and age-filtered rules, from safety_rules.yaml.

Matching: lower-case + strip punctuation, then
* exact phrase found                    -> score 100
* one-word phrase: best rapidfuzz ratio against each word (catches typos)
* multi-word phrase: rapidfuzz partial_ratio against the message (plain ratio when the
  message is shorter than the phrase)
The best score decides: >= strong_score -> "strong" (fixed reply, no LLM),
>= weak_score -> "weak" (normal answer with an emergency notice on top).
It's a keyword floor with typo tolerance, not a classifier: paraphrases with different
words ("gone grey and floppy" is caught by "floppy"; "isn't moving" is not) will be
measured on a labelled set and handled later with embeddings.
"""

import re
from functools import cache
from pathlib import Path

import yaml
from rapidfuzz import fuzz

from baby_sleep.chat.contracts import EmergencyMatch, Rule, SafetyConfig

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


def check_emergency(message: str, cfg: SafetyConfig) -> EmergencyMatch | None:
    text = normalize(message)
    if not text:
        return None
    best_phrase, best = max(
        ((p, phrase_score(p, text)) for p in cfg.emergency_phrases), key=lambda x: x[1]
    )
    if best >= cfg.strong_score:
        return EmergencyMatch(level="strong", phrase=best_phrase, score=round(best, 1))
    if best >= cfg.weak_score:
        return EmergencyMatch(level="weak", phrase=best_phrase, score=round(best, 1))
    return None


def rules_for(age_months: float | None, cfg: SafetyConfig) -> list[Rule]:
    return [r for r in cfg.rules if r.applies(age_months)]
