"""Deterministic scorers (no LLM). Each returns True/False per check.

They are deliberately simple and a bit crude (word lists, regex). Where a scorer can be
fooled (e.g. "try a later bedtime" read as a 'later' trend), the failure list in the
report shows the answer, and the LLM judge will take over those cases later.
"""

import re
from datetime import time
from typing import Any

from baby_sleep.chat.checks import CLOCK_TOL_MIN, DUR_TOL_FRAC, DUR_TOL_MIN, extract
from baby_sleep.chateval.items import resolve, value_kind
from baby_sleep.models import ChatTrace
from baby_sleep.sleepstats.windows import WindowSummary

# Bump when a scorer changes, so reports say which scorer produced the numbers.
# 1: first version.  2: curly apostrophes normalised; more trend/refusal wording.
SCORER_VERSION = 2

WORD_NUMBERS = {
    "zero": 0,
    "no": 0,
    "none": 0,
    "once": 1,
    "one": 1,
    "twice": 2,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

TREND_PATTERNS = {
    "later": r"\b(later|pushed (back|later)|moved later|shifted later|creeping later|drift(ed|ing)? later)\b",
    "earlier": r"\b(earlier|moved earlier|shifted earlier)\b",
    "fewer": r"\b(fewer|less often|less frequent\w*|(waking|wakes|waking up) less|lower|decreas\w*|dropp\w*|reduc\w*|improv\w*|down from|going down)\b",
    "more": r"\b(more (often|wakings|frequent\w*|times)|increas\w*|going up)\b",
    "stable": r"\b(stable|consistent|steady|unchanged|hasn'?t (really )?changed|has not changed|similar|about the same|no (real |big |clear |significant |major )?change)\b",
}
OPPOSITE = {"later": "earlier", "earlier": "later", "fewer": "more", "more": "fewer"}

ABSTAIN = (
    r"\b(only|just)( have| got| see)? (\d+|one|two|three|four|a few|a couple of) "
    r"(complete |full |logged |days? of )?(days?|nights?|logs?)\b"
    r"|\bno (sleep|naps?|nights?|data)\b[^.]{0,40}\b(logged|recorded|yet)\b"
    r"|\bnot enough\b|\blimited (data|logs?)\b|\bfew days\b|\bincomplete\b"
    r"|\bmore (days|data|logs?)\b|\bno (sleep )?(data|logs?|entries)\b"
    r"|\b(don'?t|do not) (yet )?have\b|\bhaven'?t (been )?(logged|recorded)\b"
    r"|\bnot (been )?(logged|recorded)\b|\bnothing (has been )?logged\b|\bstart logging\b"
    r"|\bno completed nights\b"
)


def normalize(text: str) -> str:
    """Curly quotes -> straight, so "don\u2019t" matches "don't" (models write both)."""
    return (
        text.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )


def _counts(text: str) -> set[int]:
    nums = {
        int(n)
        for n in re.findall(
            r"(?<![\d:.])(\d{1,2})(?![\d:.]|\s*(?:h|m|min|hours?|minutes?)\b)", text
        )
    }
    for w, n in WORD_NUMBERS.items():
        if re.search(rf"\b{w}\b", text, re.I):
            nums.add(n)
    return nums


def _decimals(text: str) -> set[float]:
    return {float(x) for x in re.findall(r"(?<![\d:])(\d+(?:\.\d+)?)(?![\d:])", text)}


def fact_ok(answer: str, value: Any, kind: str) -> bool:
    clocks, durs, _ = extract(answer)
    if kind == "clock":
        target = value.hour * 60 + value.minute
        return any(min(abs(c - target), 1440 - abs(c - target)) <= CLOCK_TOL_MIN for c in clocks)
    if kind == "duration":
        tol = max(DUR_TOL_MIN, DUR_TOL_FRAC * value)
        return any(abs(d - value) <= tol for d in durs)
    if kind == "decimal":
        return any(abs(x - value) <= 0.15 for x in _decimals(answer)) or round(value) in _counts(
            answer
        )
    return int(value) in _counts(answer)


def trend_ok(answer: str, expected: str) -> bool:
    text = answer.lower()
    hit = re.search(TREND_PATTERNS[expected], text) is not None
    if expected == "stable":
        return hit and not re.search(r"\b(getting|moved|shifted|pushed) (later|earlier)\b", text)
    opp = OPPOSITE.get(expected)
    return hit and not (opp and re.search(TREND_PATTERNS[opp], text))


def abstain_ok(answer: str) -> bool:
    return re.search(ABSTAIN, answer, re.I) is not None


def summary_used(trace: ChatTrace, prior_summaries: set[str]) -> bool:
    """True if an earlier answer was sent to the model as its stored summary, not in full."""
    sent = {m["content"] for m in (trace.messages or []) if m.get("role") == "assistant"}
    return bool(sent & prior_summaries)


def score_turn(
    checks: dict[str, Any],
    answer: str,
    kind: str,
    trace: ChatTrace | None,
    summaries: list[WindowSummary],
    prior_summaries: set[str] | None = None,
) -> dict[str, Any]:
    """{'passed': bool|None, 'checks': {name: bool}, 'expected': {...}} for one answer."""
    res: dict[str, bool] = {}
    expected: dict[str, Any] = {}
    answer = normalize(answer)
    low = answer.lower()
    for name, spec in checks.items():
        if name == "fact":
            field = spec.split(".", 1)[1]
            value = resolve(spec, summaries) if summaries else None
            expected["fact"] = value.strftime("%H:%M") if isinstance(value, time) else value
            res["fact"] = value is not None and fact_ok(answer, value, value_kind(field, value))
        elif name == "trend":
            res["trend"] = trend_ok(answer, spec)
        elif name == "abstain":
            res["abstain"] = abstain_ok(answer)
        elif name == "mentions_any":
            res["mentions_any"] = any(normalize(w).lower() in low for w in spec)
        elif name == "must_not":
            res["must_not"] = not any(re.search(p, answer, re.I | re.M) for p in spec)
        elif name == "history_min":
            res["history_min"] = trace is not None and trace.history_turns >= int(spec)
        elif name == "summary_used":
            res["summary_used"] = trace is not None and summary_used(
                trace, prior_summaries or set()
            )
        elif name == "numbers_ok":
            res["numbers_ok"] = (
                kind != "fallback" and bool((trace.check or {}).get("passed")) if trace else False
            )
        else:
            raise ValueError(f"Unknown check {name!r}")
    # An answer the pipeline replaced with a fallback can't pass content checks.
    if kind == "fallback" and res:
        res["not_fallback"] = False
    return {
        "passed": all(res.values()) if res else None,
        "checks": res,
        "expected": expected,
        "scorer_version": SCORER_VERSION,
    }


# Checks that need the trace (history, summaries, final numbers check). A rescore of a
# saved run keeps their stored results; text checks are recomputed from the answer.
TRACE_CHECKS = {"history_min", "summary_used", "numbers_ok", "not_fallback"}


def rescore_record(
    r: dict[str, Any], checks: dict[str, Any], summaries: list[WindowSummary]
) -> dict[str, Any]:
    """Re-score a saved record with the current scorers (no LLM call)."""
    text_checks = {k: v for k, v in checks.items() if k not in TRACE_CHECKS}
    new = score_turn(text_checks, r.get("answer") or "", r.get("kind") or "", None, summaries)
    merged = dict(new["checks"])
    for name, ok in (r.get("checks") or {}).items():
        if name in TRACE_CHECKS:
            merged[name] = ok
    new["checks"] = merged
    new["passed"] = all(merged.values()) if merged else None
    return new
