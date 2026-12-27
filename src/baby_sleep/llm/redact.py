"""Take names and exact dates out of text before it leaves the app.

A ``Redactor`` is made for one family and one moment. It is used only by the outbound gate
(llm/gate.py), which every outside call goes through:

* ``hide``: "Noa slept badly at Dana's on 12/12" -> "BABY_NAME slept badly at PERSON_1's
  about 2 weeks ago". Dates become "how long ago", so the question still makes sense.
* ``restore``: puts the names back in the answer, so parents read "Noa", not "BABY_NAME".

It knows the names the app knows (the baby, the family's other babies, parents,
consultants), also with a common typing slip ("Nao", "Noaa", "Noas"). It makes the data
smaller, not anonymous: other people's names, places,
dates in words ("the twelfth") and health details in a parent's own words still go out.
"""

import re
from collections.abc import Iterable
from datetime import date
from functools import cache
from pathlib import Path

from rapidfuzz.distance import OSA

BABY = "BABY_NAME"
PERSON = "PERSON_"
# ---------------- names ----------------
# Names that are also everyday English words. Replaced only when written with a capital,
# so "may I wake her" and "I hope" stay as they are for a baby called May or Hope.
_WORD_NAMES = {
    *("angel", "april", "art", "august", "autumn", "baker", "bell", "bill", "bliss", "blue"),
    *("brown", "cook", "daisy", "dawn", "day", "drew", "early", "eve", "faith", "frank"),
    *("grace", "grant", "gray", "green", "guy", "honor", "hope", "ivy", "jack", "jade", "joy"),
    *("june", "king", "light", "lily", "little", "long", "love", "mark", "may", "melody"),
    *("mercy", "miles", "moon", "pat", "pearl", "penny", "poppy", "rain", "ray", "rest"),
    *("rich", "rob", "rose", "ruby", "sage", "short", "sky", "snow", "star", "stern", "summer"),
    *("sun", "sunny", "sweet", "violet", "walker", "white", "will", "winter", "young"),
}
# "Will she nap?" and "May I wake her?" are questions, even for a parent called Will.
_ASKING = r"(?!\s+(?:i|we|you|he|she|it|they|this|that|the|my|our|her|his)\b)"
# Parts of a name field that are not a name ("Baby Levi", "our little one", "mom").
_NOT_NAMES = {
    *("a", "and", "baby", "boy", "daughter", "girl", "little", "my", "one", "our", "son"),
    *("the", "twin", "dad", "daddy", "dr", "father", "grandma", "grandpa", "ima", "abba"),
    *("mama", "mom", "mommy", "mother", "mr", "mrs", "ms", "mum", "mummy", "nana", "papa"),
    *("parent", "parents", "consultant", "sleep", "family", "home", "info", "admin", "user"),
    *("mail", "email", "me", "of", "test"),
    *("אמא", "אבא", "סבא", "סבתא", "תינוק", "תינוקת"),
}
_HEBREW = re.compile(r"[\u0590-\u05ff]")
# One-letter words Hebrew writes joined to the next word (and, the, in, to, from, that, as).
_HEBREW_PREFIX = "[\u05d5\u05d4\u05d1\u05dc\u05de\u05e9\u05db]{0,2}"
# The model may write the placeholder a little differently.
_BABY_BACK = re.compile(r"\[?(?:(?i:baby\\?_name)|BABY NAME)(?![A-Za-z0-9])\]?")
_PERSON_BACK = re.compile(r"\[?(?:(?i:person\\?_)|PERSON )(\d+)(?!\d)\]?")


def _name_pattern(name: str) -> str:
    escaped = re.escape(name)
    if _HEBREW.search(name):
        return rf"(?<!\w){_HEBREW_PREFIX}{escaped}(?!\w)"
    # Two letters ("Al", "Jo") are too easily a word or a slip to replace in lower case.
    if name.lower() in _WORD_NAMES or len(name) == 2:
        asking = _ASKING if name.lower() in {"will", "may"} else ""
        first, loud = re.escape(name.capitalize()), re.escape(name.upper())
        return rf"(?<!\w)(?:{first}|{loud})(?!\w){asking}"
    return rf"(?<!\w)(?i:{escaped})(?!\w)"


def _name_and_parts(name: str) -> list[str]:
    """The full name first, then its parts: "Mia Rose" -> ["Mia Rose", "Mia", "Rose"]. A
    name can also be the start of an email address: "dana.levi85". Empty = not a name."""
    full = " ".join(name.split())
    parts = [p for p in re.split(r"[\s\-._@\d]+", full) if len(p) > 1]
    parts = [p for p in parts if p.lower() not in _NOT_NAMES]
    return list(dict.fromkeys([full, *parts])) if parts else []


# ---------------- misspelled names ----------------
_WORD = re.compile(r"(?<!\w)[^\W\d_]{3,}(?!\w)")


@cache
def _english_words() -> frozenset[str]:
    lines = (Path(__file__).parent / "english_words.txt").read_text("utf-8").splitlines()
    return frozenset(x for x in lines if not x.startswith("#"))


def is_everyday_word(word: str) -> bool:
    """A common English word, or a name that is also one ("May", "Will")."""
    return word.lower() in _WORD_NAMES or word.lower() in _english_words()


def _squeeze(word: str) -> str:
    return re.sub(r"(.)\1+", r"\1", word)


def _is_slip_of(word: str, name: str) -> bool:
    """Is ``word`` a likely typing slip of ``name`` (both lower case)? Two letters swapped, a
    letter doubled (or not), an "s" without its apostrophe; one other wrong, extra or missing
    letter only in names of five letters or more: "Noa" is one letter from "not" and "now"."""
    if word == name + "s" or _squeeze(word) == _squeeze(name):
        return True
    if len(word) == len(name) and sorted(word) == sorted(name):
        return OSA.distance(word, name) == 1
    return len(name) >= 5 and word[0] == name[0] and OSA.distance(word, name) == 1


# ---------------- dates ----------------
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_HEBREW_MONTHS = (
    *("ינואר", "פברואר", "מרץ", "אפריל", "מאי", "יוני"),
    *("יולי", "אוגוסט", "ספטמבר", "אוקטובר", "נובמבר", "דצמבר"),
)
# "may" only with a capital: "she may 2 or 3 times a night" is not a date.
_MONTH = (
    r"(?:(?i:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)|May|MAY)\b\.?"
)
_DAY = r"(?:0?[1-9]|[12]\d|3[01])"
_YEAR = r"(?:19|20)\d\d"
# What makes a number something else: "1/2 hour", "3 Mar ml".
_NO_UNIT = (
    r"(?!\s*(?:°|%|h\b|hrs?\b|hours?\b|min|am\b|pm\b|ml\b|oz\b|kg\b|of\b|naps?\b|bottles?\b"
    r"|nights?\b|days?\b|weeks?\b|times\b|full\b))"
)
_LEAD = r"(?:\b[Oo]n\s+(?:the\s+)?)?"
_DATES = [
    # 2026-12-12
    re.compile(rf"{_LEAD}(?<!\d)(?P<y>{_YEAR})-(?P<m>\d\d?)-(?P<d>\d\d?)(?!\d)"),
    # 12/12/2026, 12.12.26, 12-12-2026
    re.compile(
        rf"{_LEAD}(?<![\d./:])(?<!\d-)(?P<d>\d\d?)(?P<sep>[./-])(?P<m>\d\d?)(?P=sep)"
        rf"(?P<y>{_YEAR}|\d\d)(?!\d)"
    ),
    # 12 December 2026, 12th of Dec
    re.compile(
        rf"{_LEAD}(?<![\d./:])(?<!\d-)(?P<d>{_DAY})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<mon>{_MONTH})"
        rf"(?:,?\s*(?P<y>{_YEAR}))?(?!\w)"
    ),
    # December 12, 2026
    re.compile(
        rf"{_LEAD}\b(?P<mon>{_MONTH})\s*(?:the\s+)?(?P<d>{_DAY})(?:st|nd|rd|th)?"
        rf"(?:,?\s*(?P<y>{_YEAR}))?(?![\w/]|[.:-]\d){_NO_UNIT}"
    ),
    # 12 בדצמבר 2026
    re.compile(
        rf"(?<![\d./:])(?<!\d-)(?:ב-?)?(?P<d>{_DAY})\s+(?:ב|ל)?(?P<heb>{'|'.join(_HEBREW_MONTHS)})"
        rf"(?:\s*,?\s*(?P<y>{_YEAR}))?(?!\w)"
    ),
    # on 5/12, born 5.12: a short date after a word that says it is one
    re.compile(
        r"(?P<keep>\b(?:[Oo]n|[Bb]orn|[Bb]irthday(?:\s+is)?|[Dd]ated?)\s+|(?<!\w)ב-?)"
        rf"(?<![\d./:])(?P<d>\d\d?)[./](?P<m>\d\d?)(?![\d/]|[.:]\d){_NO_UNIT}"
    ),
    # 12/12, 05/12: a slash and two digits on a side; not 24/7 or "10/10 sleeper"
    re.compile(
        r"(?<![\d./:])(?<!\d-)(?!24/7(?!\d))(?!\d\d?/10(?!\d))(?P<d>\d\d?)/(?P<m>\d\d?)"
        rf"(?<=\d\d/\d|\d/\d\d)(?![\d/]|[.:]\d){_NO_UNIT}"
    ),
]


def _how_long_ago(day: date, today: date, birth: date | None) -> str:
    days = (today - day).days
    n = abs(days)
    if day == birth and n <= 14:
        return "in the last two weeks"  # never the exact day a newborn was born
    if n <= 1:
        return {0: "today", 1: "yesterday", -1: "tomorrow"}[days]
    if n <= 14:
        size = f"{n} days"
    elif n < 60:
        size = f"about {round(n / 7)} weeks"
    elif n < 700:
        size = f"about {round(n / 30.4375)} months"
    else:
        size = f"about {round(n / 365.25)} years"
    return f"{size} ago" if days > 0 else f"in {size}"


def _day_of(m: re.Match[str], today: date) -> date | None:
    g = m.groupdict()
    d = int(g["d"])
    if g.get("mon"):
        month = _MONTHS.index(g["mon"][:3].lower()) + 1
    elif g.get("heb"):
        month = _HEBREW_MONTHS.index(g["heb"]) + 1
    else:
        month = int(g["m"])
        if month > 12 >= d:  # 12/25: month first
            d, month = month, d
    try:
        if g.get("y"):
            y = int(g["y"])
            return date(y + 2000 if y < 100 else y, month, d)
        # No year: the nearest one, but only up to two months ahead ("we fly on 3 January").
        near = [date(y, month, d) for y in (today.year + 1, today.year, today.year - 1)]
        return next(x for x in near if (x - today).days <= 60)
    except (ValueError, StopIteration):
        return None


class Redactor:
    """Names and dates of one family. ``people``: everyone else the app knows."""

    def __init__(
        self,
        baby: str = "",
        people: Iterable[str] = (),
        *,
        today: date | None = None,
        birth: date | None = None,
    ) -> None:
        self._today, self._birth = today, birth
        self._tokens: dict[str, str] = {}  # name or part of one, lower case -> placeholder
        self._names: dict[str, str] = {}  # placeholder -> the name to put back
        parts = _name_and_parts(baby)
        self.knows_baby = bool(parts)
        owners = [(BABY, baby, parts)]
        # Numbered in the order given, so the caller keeps it stable.
        owners += [(f"{PERSON}{i}", p, _name_and_parts(p)) for i, p in enumerate(people, 1)]
        for token, name, known in owners:
            if known:
                self._names[token] = " ".join(name.split())
            for part in known:
                self._tokens.setdefault(part.lower(), token)  # a shared surname: the baby's
        # Names to look for with a slip: not everyday words, and English letters only (the chat
        # answers in English, and Hebrew has no word list here).
        self._slips = [
            (n, token)
            for n, token in self._tokens.items()
            if n.isascii() and n.isalpha() and len(n) >= 3 and n not in _WORD_NAMES
        ]
        # Longest first, so "Mia Rose" becomes one placeholder, not two.
        ordered = sorted(self._tokens, key=len, reverse=True)
        self._order = [self._tokens[n] for n in ordered]
        self._pattern = re.compile("|".join(f"({_name_pattern(n)})" for n in ordered))

    def hide(self, text: str) -> str:
        """``text`` without the known names and without exact dates."""
        return self._hide_slips(self.hide_names(self._hide_dates(text)))

    def hide_names(self, text: str) -> str:
        if not self._order:
            return text
        return self._pattern.sub(lambda m: self._order[(m.lastindex or 1) - 1], text)

    def _hide_slips(self, text: str) -> str:
        def swap(m: re.Match[str]) -> str:
            word = m.group(0).lower()
            if word in _english_words():
                return m.group(0)
            return next((t for n, t in self._slips if _is_slip_of(word, n)), m.group(0))

        return _WORD.sub(swap, text) if self._slips else text

    def _hide_dates(self, text: str) -> str:
        def swap(m: re.Match[str]) -> str:
            keep = m.groupdict().get("keep") or ""
            if self._today is None:
                return f"{keep}a date"
            day = _day_of(m, self._today)
            if day is None:  # 45/13: not a date
                return m.group(0)
            keep = "" if keep.strip().lower() == "on" else keep
            return keep + _how_long_ago(day, self._today, self._birth)

        for pattern in _DATES:
            text = pattern.sub(swap, text)
        return text

    def restore(self, text: str) -> str:
        """The names back in place of the placeholders; an unknown one becomes a plain word."""
        text = _BABY_BACK.sub(lambda _: self._names.get(BABY, "the baby"), text)
        return _PERSON_BACK.sub(
            lambda m: self._names.get(f"{PERSON}{int(m.group(1))}", "someone"), text
        )
