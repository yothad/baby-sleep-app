"""Take the baby's name out of text before it goes to the LLM provider.

The prompt says how old the baby is in months (chat/sources.py), never the name or the
birth date. Parents still type the name themselves, and earlier answers may hold it, so
every message of the conversation goes through ``hide_name``.

This makes the data smaller, not anonymous: other people's names, places and health
details in a parent's own words still go out.
"""

import re

STAND_IN = "the baby"
# Names that are also everyday English words. Replaced only when written with a capital,
# so "may I wake her" and "I hope" stay as they are for a baby called May or Hope.
_WORD_NAMES = {
    *("angel", "art", "autumn", "bill", "bliss", "blue", "daisy", "dawn", "drew", "eve"),
    *("faith", "frank", "grace", "grant", "guy", "honor", "hope", "ivy", "jack", "jade", "joy"),
    *("june", "lily", "mark", "may", "melody", "mercy", "miles", "pat", "pearl", "penny"),
    *("poppy", "rain", "ray", "rich", "rob", "rose", "ruby", "sage", "sky", "star", "summer"),
    *("sunny", "violet", "will"),
}
# Parts of a name field that are not a name ("Baby Levi", "our little one").
_NOT_NAMES = {"a", "and", "baby", "boy", "girl", "little", "my", "one", "our", "the", "twin"}
_HEBREW = re.compile(r"[\u0590-\u05ff]")
# One-letter words Hebrew writes joined to the next word (and, the, in, to, from, that, as).
_HEBREW_PREFIX = "[\u05d5\u05d4\u05d1\u05dc\u05de\u05e9\u05db]{0,2}"


def _pattern(name: str) -> str:
    escaped = re.escape(name)
    if _HEBREW.search(name):
        return rf"(?<!\w){_HEBREW_PREFIX}{escaped}(?!\w)"
    if name.lower() in _WORD_NAMES:
        return rf"(?<!\w)(?:{re.escape(name.capitalize())}|{re.escape(name.upper())})(?!\w)"
    return rf"(?<!\w)(?i:{escaped})(?!\w)"


def hide_name(text: str, baby_name: str) -> str:
    """``text`` with the baby's name, or any part of it, replaced by "the baby"."""
    full = " ".join(baby_name.split())
    parts = [p for p in re.split(r"[\s\-]+", full) if len(p) > 1 and p.lower() not in _NOT_NAMES]
    if not parts:
        return text
    # The full name first, so "Mia Rose" becomes one "the baby", not two.
    names = sorted({full, *parts}, key=len, reverse=True)
    return re.sub("|".join(_pattern(n) for n in names), STAND_IN, text)
