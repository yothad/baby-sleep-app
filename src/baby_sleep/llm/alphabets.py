"""Is this the same name in the other alphabet? "Noa" and "נועה", "Yossi" and "יוסי".

Hebrew mostly leaves vowels out, so there is no single right spelling. Each Hebrew letter is
turned into the ways people write it in English, and the English name must fit that pattern
from start to end. Usual names that follow no rule are in a short list.
"""

import re
from functools import lru_cache

_VOWEL = "[aeiou]"
_LETTERS = {
    "ב": "(?:bb?|v|w)",
    "ג": "(?:gg?|j)",
    "ד": "dd?h?",
    "ז": "(?:zz?|s)",
    "ח": "(?:ch|kh|h)",
    "ט": "(?:tt?h?)",
    "כ": "(?:kk?|ck?|ch|kh)",
    "ל": "ll?",
    "מ": "mm?",
    "נ": "nn?",
    "ס": "(?:ss?|c)",
    "פ": "(?:pp?|ph|ff?)",
    "צ": "(?:t?zz?|ts|c)",
    "ק": "(?:kk?|ck?|ch|q)",
    "ר": "rr?",
    "ש": "(?:sh|ss?|ch)",
    "ת": "(?:tt?h?)",
}
# Usual spellings that no rule gives.
_USUAL = {
    *(("דוד", "david"), ("הלל", "hillel"), ("רבקה", "rivka"), ("רבקה", "rebecca")),
    *(("יצחק", "yitzhak"), ("יצחק", "isaac"), ("בנימין", "benjamin"), ("בנימין", "binyamin")),
    *(("מייקל", "michael"), ("חוה", "eva"), ("יונתן", "jonathan"), ("רועי", "roy")),
    *(("גיא", "guy"), ("אליה", "eliya"), ("נעמי", "noemi")),
}
_FINALS = str.maketrans("ךםןףץ", "כמנפצ")
_NOT_LETTERS = re.compile(r"[^א-ת]")


@lru_cache(maxsize=4096)
def _english_spellings(hebrew: str, strict: bool) -> re.Pattern[str]:
    letters = _NOT_LETTERS.sub("", hebrew.translate(_FINALS))
    # Strict: "i" and "u" are always written in Hebrew, so "Shira" is שירה and never שרה.
    gap_between = "[aeo]?" if strict else f"{_VOWEL}{{0,2}}"
    out = []
    last = len(letters) - 1
    for i, x in enumerate(letters):
        gap = gap_between if i else ""
        before, after = letters[i - 1 : i], letters[i + 1 : i + 2]
        if x in "אע" and i == 0:
            # At the start it only carries a vowel; that of איתי and עומר comes with the next.
            out.append("" if after and after in "וי" else _VOWEL)
        elif x in "אע":
            # Silent next to a written vowel: ליאור = Lior, נועה = Noa.
            silent = before in "וי" or after in ("ו", "י", "ה")
            out.append(f"{_VOWEL}?" if not strict else "[ae]?" if silent else "[ae]")
        elif x == "ה" and i == last and i:
            out.append("[aeo]h?")
        elif x == "ה":
            out.append(f"{gap}h")
        elif x == "ו" and i == 1 and before in "אע":
            out.append("(?:oo?|u|ou|a[uvw])")
        elif x == "ו":
            out.append(f"(?:oo?|u|ou|{gap}(?:vv?|w))" if i else "(?:v|w)")
        elif x == "י" and i == 1 and before in "אע":
            out.append("(?:i|e|ei|ai|ey|ay|y)")
        elif x == "י" and i == 0:
            out.append("(?:y|j|i|e)")
        elif x == "י":
            sound = f"{gap}(?:y|i|e|ie|ee|ey|ei)"
            out.append(f"(?:{sound})?" if before in "יא" else sound)
        else:
            out.append(gap + _LETTERS[x])
    return re.compile("".join(out) + ("" if strict else "e?"))


def same_name(hebrew: str, english: str, *, strict: bool = False) -> bool:
    """Could ``english`` be how ``hebrew`` is written in English letters? ``strict``: only the
    usual spelling, for searching ordinary Hebrew text, where many short words are close."""
    if len(hebrew) < 2 or len(english) < 2 or max(len(hebrew), len(english)) > 20:
        return False
    if (hebrew, english.lower()) in _USUAL:
        return True
    return _english_spellings(hebrew, strict).fullmatch(english.lower()) is not None
