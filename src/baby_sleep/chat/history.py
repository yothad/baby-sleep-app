"""Conversation memory: which earlier turns go into the prompt, and in what form.

* Only the current conversation: a gap of ``session_gap_hours`` starts a new one.
* At most the last ``turns`` exchanges (a parent message + the answer).
* The newest ``full_answers`` answers are sent in full; older answers are replaced by the
  hidden one-line summary the model wrote with them (or their first two sentences).
* Parents' messages are always sent in full (they're short).
"""

import re
from datetime import datetime, timedelta

from baby_sleep.llm.provider import Message
from baby_sleep.models import ChatMessage

_SUMMARY = re.compile(r"<summary>(.*?)(?:</summary>|$)", re.I | re.S)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def first_sentences(text: str, n: int = 2) -> str:
    return " ".join(_SENTENCE_END.split(text.strip())[:n]).strip()


def split_summary(raw: str) -> tuple[str, str, bool]:
    """Answer text without the hidden summary -> (answer, summary, summary_was_written)."""
    m = _SUMMARY.search(raw)
    if m is None:
        answer = raw.strip()
        return answer, first_sentences(answer), False
    answer = (raw[: m.start()] + raw[m.end() :]).strip()
    summary = " ".join(m.group(1).split())
    if not summary:
        return answer, first_sentences(answer), False
    return answer, summary, True


def current_conversation(
    rows: list[ChatMessage], now: datetime, session_gap: timedelta
) -> list[ChatMessage]:
    """Rows are oldest -> newest. Keep the tail with no gap longer than session_gap."""
    keep: list[ChatMessage] = []
    later = now
    for row in reversed(rows):
        if later - row.created_at > session_gap:
            break
        keep.append(row)
        later = row.created_at
    return list(reversed(keep))


def build_history(
    rows: list[ChatMessage],
    now: datetime,
    turns: int,
    full_answers: int,
    session_gap: timedelta,
) -> list[Message]:
    convo = current_conversation(rows, now, session_gap)
    if turns <= 0:
        return []
    convo = convo[-2 * turns :]
    answers = [r for r in convo if r.role == "assistant"]
    full = {r.id for r in answers[len(answers) - full_answers :]} if full_answers else set()
    out: list[Message] = []
    for r in convo:
        if r.role == "user":
            out.append(Message(role="user", content=r.content))
        else:
            text = r.content if r.id in full else (r.summary or first_sentences(r.content))
            out.append(Message(role="assistant", content=text))
    # The API expects the conversation to start with a user message.
    while out and out[0].role == "assistant":
        out.pop(0)
    return out
