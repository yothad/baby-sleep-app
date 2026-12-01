"""Numbers check: every clock time, duration and decimal in the answer must appear in
what the model was given (context blocks, the parent's messages).

Normalisation: "5:10", "05:10", "5:10am" -> "05:10"; "8h05", "8h 5m", "8 hours 5 minutes",
"485 minutes" -> 485 min. Tolerances (so honest rounding passes):
* clock times: +-5 min;
* durations: +-max(5 min, 5%) ("about 8 hours" for 8h15 passes, "6 hours" doesn't);
* durations up to 30 min are allowed as advice steps ("move bedtime 15 minutes earlier").
Plain integers (counts like "3 naps", "2 weeks") are not checked: too noisy for v1.
"""

import re

from baby_sleep.chat.contracts import CheckResult

CLOCK_TOL_MIN = 5
DUR_TOL_MIN = 5
DUR_TOL_FRAC = 0.05
ADVICE_STEP_MAX_MIN = 30

_CLOCK = re.compile(
    r"(?<![\d:.])([01]?\d|2[0-3])[:.]([0-5]\d)\s*(am|pm|a\.m\.|p\.m\.)?(?![\d:])", re.I
)
_CLOCK_AMPM = re.compile(r"(?<![\d:.])(1[0-2]|[1-9])\s*(am|pm|a\.m\.|p\.m\.)(?!\w)", re.I)
_DUR_HM = re.compile(
    r"(?<![\d.])(\d{1,2})\s*h(?:ours?|rs?)?\s*(?:and\s*)?(\d{1,2})\s*(?:m(?:in(?:ute)?s?)?)?(?![\w])",
    re.I,
)
_DUR_H = re.compile(r"(?<![\d.])(\d{1,2}(?:\.\d+)?)\s*(?:h|hours?|hrs?)(?![\w])", re.I)
_DUR_M = re.compile(r"(?<![\d.])(\d{1,4})\s*(?:m|min|mins|minutes?)(?![\w])", re.I)
_DECIMAL = re.compile(r"(?<![\d.:])(\d+\.\d+)(?![\d.:]|\s*(?:h|hours?|hrs?)\b)")


def _clock(h: int, m: int, ampm: str | None) -> int:
    if ampm:
        pm = ampm.lower().startswith("p")
        h = (h % 12) + (12 if pm else 0)
    return h * 60 + m


def extract(text: str) -> tuple[set[int], set[int], set[str]]:
    """(clock times in minutes after midnight, durations in minutes, decimals)."""
    clocks: set[int] = set()
    durs: set[int] = set()
    rest = text
    for m in _DUR_HM.finditer(rest):
        durs.add(int(m.group(1)) * 60 + int(m.group(2)))
    rest = _DUR_HM.sub(" ", rest)
    for m in _CLOCK.finditer(rest):
        clocks.add(_clock(int(m.group(1)), int(m.group(2)), m.group(3)))
    rest = _CLOCK.sub(" ", rest)
    for m in _CLOCK_AMPM.finditer(rest):
        clocks.add(_clock(int(m.group(1)), 0, m.group(2)))
    rest = _CLOCK_AMPM.sub(" ", rest)
    for m in _DUR_H.finditer(rest):
        durs.add(round(float(m.group(1)) * 60))
    rest = _DUR_H.sub(" ", rest)
    for m in _DUR_M.finditer(rest):
        durs.add(int(m.group(1)))
    rest = _DUR_M.sub(" ", rest)
    decimals = {m.group(1) for m in _DECIMAL.finditer(rest)}
    return clocks, durs, decimals


def _clock_ok(c: int, allowed: set[int]) -> bool:
    return any(min(abs(c - a), 1440 - abs(c - a)) <= CLOCK_TOL_MIN for a in allowed)


def _dur_ok(d: int, allowed: set[int]) -> bool:
    if d <= ADVICE_STEP_MAX_MIN:
        return True
    return any(abs(d - a) <= max(DUR_TOL_MIN, DUR_TOL_FRAC * a) for a in allowed)


def _fmt_clock(c: int) -> str:
    return f"{c // 60:02d}:{c % 60:02d}"


def check_numbers(answer: str, allowed_text: str) -> CheckResult:
    a_clocks, a_durs, a_dec = extract(answer)
    k_clocks, k_durs, k_dec = extract(allowed_text)
    # A duration written in the data may be quoted as a clock-like "8:05" and vice versa
    # is rare; we keep the kinds separate.
    unknown = [f"{_fmt_clock(c)}" for c in sorted(a_clocks) if not _clock_ok(c, k_clocks)]
    unknown += [f"{d}min" for d in sorted(a_durs) if not _dur_ok(d, k_durs)]
    unknown += [x for x in sorted(a_dec) if x not in k_dec]
    checked = [_fmt_clock(c) for c in sorted(a_clocks)]
    checked += [f"{d}min" for d in sorted(a_durs)] + sorted(a_dec)
    return CheckResult(passed=not unknown, checked=checked, unknown=unknown)
