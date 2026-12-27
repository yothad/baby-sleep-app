"""The daily leak check: did a name or an exact date leave the app after all?

Reads what the chat really sent to the LLM (``chat_traces.messages``) and searches it for
the family's names and for dates. The search is written separately from the gate's
(llm/redact.py), and simpler, so it doesn't share the gate's blind spots. The result holds
counts and trace ids only, never a text or a name: the job's log is public.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from rapidfuzz.distance import OSA
from sqlalchemy import select
from sqlalchemy.orm import Session

from baby_sleep.llm.redact import is_everyday_word
from baby_sleep.models import Baby, BabyMember, ChatTrace, User

_LETTERS = re.compile(r"[^\W\d_]+")
_MONTH = "jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec"
_DATE = re.compile(
    r"\d{4}-\d\d?-\d\d?"
    r"|(?<!\d)\d{1,2}([/.-])\d{1,2}\1(?:\d{4}|\d\d)(?!\d)"
    rf"|(?<!\d)\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_MONTH})[a-z]*\s+\d{{4}}"
    rf"|\b(?:{_MONTH})[a-z]*\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}}",
    re.I,
)
_TITLES = {"baby", "mom", "mum", "dad", "the", "our", "little", "one", "consultant", "family"}


@dataclass
class LeakReport:
    checked: int = 0
    names: list[str] = field(default_factory=list)  # trace ids
    dates: list[str] = field(default_factory=list)
    maybe: list[str] = field(default_factory=list)  # close to a name, or a name that is a word

    @property
    def leaked(self) -> bool:
        return bool(self.names or self.dates)

    def lines(self) -> list[str]:
        out = [f"Checked {self.checked} chat answers that used the LLM."]
        for what, ids in (
            ("A name went out", self.names),
            ("An exact date went out", self.dates),
            ("Look at these: a word close to a name", self.maybe),
        ):
            out.append(f"{what}: {len(ids)}")
            out += [f"  chat_traces.id = {i}" for i in ids]
        return out


def _names_by_baby(db: Session) -> dict[Any, set[str]]:
    """Every word of every name around each baby: the baby, the members, and the members'
    other babies."""
    members = db.execute(
        select(BabyMember.baby_id, BabyMember.user_id, User.display_name, Baby.name)
        .join(User, User.id == BabyMember.user_id)
        .join(Baby, Baby.id == BabyMember.baby_id)
    ).all()
    babies_of: dict[Any, set[str]] = defaultdict(set)
    for _, user_id, _, baby_name in members:
        babies_of[user_id].add(baby_name)
    names: dict[Any, set[str]] = defaultdict(set)
    for baby_id, user_id, person, _ in members:
        for name in (person, *babies_of[user_id]):
            words = {w.casefold() for w in _LETTERS.findall(name) if len(w) > 2}
            names[baby_id] |= words - _TITLES
    return names


def _behind_a_prefix(word: str, name: str) -> bool:
    """Hebrew joins "to", "and", "from" to the name: "לנועה"."""
    extra = len(word) - len(name)
    return "א" <= name[0] <= "ת" and 0 < extra <= 2 and word.endswith(name)


def _search(text: str, names: set[str]) -> tuple[bool, bool]:
    """(a name is in the text, a word close to a name is in the text)."""
    sure = maybe = False
    for word in {w.casefold() for w in _LETTERS.findall(text)}:
        if word in names:
            if is_everyday_word(word):  # "may", "will": probably not the name
                maybe = True
            else:
                sure = True
        elif any(_behind_a_prefix(word, n) for n in names):
            sure = True
        elif len(word) > 2 and not is_everyday_word(word):
            maybe = maybe or any(OSA.distance(word, n, score_cutoff=1) <= 1 for n in names)
    return sure, maybe


def check_leaks(db: Session, since: datetime) -> LeakReport:
    names = _names_by_baby(db)
    report = LeakReport()
    rows = db.execute(
        select(ChatTrace.id, ChatTrace.baby_id, ChatTrace.messages)
        .where(ChatTrace.created_at >= since)
        .order_by(ChatTrace.created_at)
    )
    for trace_id, baby_id, messages in rows:
        if not messages:
            continue  # a fixed reply: nothing was sent
        report.checked += 1
        # Our own system prompt holds the sleep table's dates, so it is searched for names only.
        typed = "\n".join(m["content"] for m in messages if m["role"] != "system")
        ours = "\n".join(m["content"] for m in messages if m["role"] == "system")
        sure, maybe = _search(typed, names[baby_id])
        if sure or _search(ours, names[baby_id])[0]:
            report.names.append(str(trace_id))
        elif maybe:
            report.maybe.append(str(trace_id))
        if _DATE.search(typed):
            report.dates.append(str(trace_id))
    return report
