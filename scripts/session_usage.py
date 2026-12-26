"""Token use of one Claude Code session, posted by hand (#381), and the counting both use.

A dev tool, not app code. Sessions in the cloud are recorded by ``period_usage.py`` after each
nightly cycle, from their event logs. A session on Yotam's own computer has no such log: this
script counts it from the transcripts Claude Code writes there,

- the main session (the orchestrator): ``<projects-dir>/<project>/<session>.jsonl``;
- each subagent: ``<projects-dir>/<project>/<session>/subagents/agent-<id>.jsonl``, with
  ``agent-<id>.meta.json`` next to it (``agentType``, ``model``):

    python3 scripts/session_usage.py --comment comment.md \\
        --session-transcript ~/.claude/projects/<project>/<session>.jsonl

Only counts and labels are copied (role, model, effort, token counts), per UTC day the
messages were sent (#496). Prompts, transcript text and file contents are never read into the
output. The daily collector of the project dashboards reads the record
(``src/baby_sleep/project_metrics/agent_tokens.py``, docs/PROJECT_METRICS.md "Agent tokens").

Definitions follow docs/analysis/2026-12-17-token-usage-new-vs-old-rules.md: one row per API
message (Claude Code logs a message once per content block with the same counts, so repeats are
dropped by message id), "orchestrator" for the main session, thinking tokens are part of output.
Uses the standard library only, so it runs before ``uv sync``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

MAX_COMMENT = 65_536  # characters GitHub accepts in one comment
SESSION_MARKER = "<!-- session-usage v1 -->"
SESSION_RECORD_KIND = "session_usage"
# Version 2 (#496): each row has its UTC ``day``. A version 1 row has none.
RECORD_VERSION = 2
# Whose comments on the records issue may be read back as an earlier record: people with a role
# in the repository (GitHub's ``author_association``). The issue is public, so anyone else
# could post a made-up record. The collector has the same rule (agent_tokens.py).
COUNTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# What a role or a model may look like in a record: a label, never free text. Letters,
# digits and a few joining characters, no spaces, at most 40 characters, no UUID and no 8
# digits in a row (an id, an account or phone number). Anything else is written as "other".
# The same rule as the table's (``agent_tokens.label`` and the CHECKs of schema.sql; a
# test checks they agree, because this script can't import the app).
OTHER_LABEL = "other"
MAX_LABEL_LENGTH = 40
_LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/+-]*")
_UUID_START = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-")
_LONG_NUMBER = re.compile(r"[0-9]{8,}")
# The release date some model ids end with ("claude-sonnet-4-5-20250929"): dropped.
_MODEL_DATE = re.compile(r"-\d{8}$")
# The roles a record may name: the agents of ``.claude/agents`` (a test keeps this list equal
# to the folder), the main session, and Claude Code's own agents. Any other is ``other``: a
# record is public, and a role comes from a session's log.
MAIN_ROLE = "orchestrator"
ROLES = frozenset(
    {
        MAIN_ROLE,
        *("analyst", "developer", "qa", "release", "reviewer", "security-privacy", "spec"),
        "usage-reader",
        *("Explore", "Plan", "claude", "claude-code-guide", "fork", "general-purpose"),
        *("statusline-setup", "web-fetch"),
    }
)
# The efforts Claude Code records; anything else is written as "other".
NO_EFFORT = "not recorded"
EFFORTS = frozenset({"low", "medium", "high", "xhigh", "max", NO_EFFORT})


def clean_label(value: Any) -> str:
    """``value`` as a label that may be published and stored, or ``other``."""
    text = value.strip() if isinstance(value, str) else ""
    if (
        len(text) > MAX_LABEL_LENGTH
        or not _LABEL.fullmatch(text)
        or _UUID_START.search(text)
        or _LONG_NUMBER.search(text)
    ):
        return OTHER_LABEL
    return text


def clean_role(value: Any) -> str:
    """An agent's role from the known ones, or ``other``."""
    return value if isinstance(value, str) and value in ROLES else OTHER_LABEL


def clean_model(value: Any) -> str:
    """A Claude model id as a label, without the release date some ids end with."""
    label = clean_label(_MODEL_DATE.sub("", value.strip()) if isinstance(value, str) else value)
    return label if label.startswith("claude-") else OTHER_LABEL


def clean_effort(value: Any) -> str:
    """An effort from its known values (none recorded: ``not recorded``), or ``other``."""
    if not value:
        return NO_EFFORT
    return value if isinstance(value, str) and value in EFFORTS else OTHER_LABEL


@dataclass(frozen=True)
class Price:
    """List price in USD per million tokens."""

    input: float
    write_5m: float
    write_1h: float
    read: float
    output: float


# Copied from docs/analysis/2026-12-17-agent-models/agent_models.py (branch
# docs/190-analysis-agent-models), which took them from the platform.claude.com pricing page
# on 17 Dec 2026. Matched by the family name inside the model id ("claude-opus-5-5" -> opus).
PRICES = {
    "opus": Price(4.0, 5.0, 8.0, 0.20, 20.0),  # Claude Opus 5.5
    "sonnet": Price(2.0, 2.5, 4.0, 0.10, 10.0),  # Claude Sonnet 5.5
    "fable": Price(8.0, 10.0, 16.0, 0.20, 40.0),  # Claude Fable 5.2
}
PRICE_NOTE = (
    "List price from the platform.claude.com pricing page (17 Dec 2026), as copied in "
    "docs/analysis/2026-12-17-agent-models/agent_models.py. List price is not a bill: "
    "a subscription pays a flat fee."
)


def price_for(model: str) -> Price | None:
    """The list price of ``model``, or None for a model with no known price."""
    for family, price in PRICES.items():
        if family in model:
            return price
    return None


@dataclass
class Counts:
    """Token counts of a set of API messages, and their list-price cost."""

    messages: int = 0
    input: int = 0
    cache_read: int = 0
    cache_write_5m: int = 0
    cache_write_1h: int = 0
    output: int = 0
    thinking: int = 0  # part of output, shown on its own
    cost: float = 0.0  # list price, set by ``priced``
    unpriced: int = 0  # messages on a model with no known price (not in ``cost``)

    @property
    def cache_write(self) -> int:
        return self.cache_write_5m + self.cache_write_1h

    @property
    def total(self) -> int:
        """All tokens: input, cache read, cache write and output (thinking is inside output)."""
        return self.input + self.cache_read + self.cache_write + self.output

    def add(self, other: Counts) -> None:
        self.messages += other.messages
        self.input += other.input
        self.cache_read += other.cache_read
        self.cache_write_5m += other.cache_write_5m
        self.cache_write_1h += other.cache_write_1h
        self.output += other.output
        self.thinking += other.thinking
        self.cost += other.cost
        self.unpriced += other.unpriced

    def as_dict(self) -> dict[str, Any]:
        return {
            "messages": self.messages,
            "input": self.input,
            "cache_read": self.cache_read,
            "cache_write": self.cache_write,
            "output": self.output,
            "thinking": self.thinking,
            "total": self.total,
            "cost_usd": round(self.cost, 6),
        }


def counts_from_usage(usage: dict[str, Any], model: str) -> Counts:
    """Counts and list cost of one API message from its ``message.usage``."""
    write = int(usage.get("cache_creation_input_tokens") or 0)
    split = usage.get("cache_creation") or {}
    write_1h = int(split.get("ephemeral_1h_input_tokens") or 0)
    # Writes not marked as 1-hour are priced as 5-minute writes (the cheaper, default kind).
    write_5m = write - write_1h
    details = usage.get("output_tokens_details") or {}
    c = Counts(
        messages=1,
        input=int(usage.get("input_tokens") or 0),
        cache_read=int(usage.get("cache_read_input_tokens") or 0),
        cache_write_5m=write_5m,
        cache_write_1h=write_1h,
        output=int(usage.get("output_tokens") or 0),
        thinking=int(details.get("thinking_tokens") or 0),
    )
    return priced(c, model)


def priced(c: Counts, model: str) -> Counts:
    """``c`` with its list-price cost on ``model``, or marked as having no known price."""
    p = price_for(model)
    if p is None:
        c.unpriced = c.messages
    else:
        c.cost = (
            c.input * p.input
            + c.cache_read * p.read
            + c.cache_write_5m * p.write_5m
            + c.cache_write_1h * p.write_1h
            + c.output * p.output
        ) / 1e6
    return c


@dataclass(frozen=True)
class Message:
    """One API message: who sent it, on which model and effort, and its counts."""

    id: str
    at: datetime
    role: str
    model: str
    effort: str
    agent: str  # the subagent id, or "main"
    counts: Counts


def parse_time(text: str) -> datetime:
    """Parse an ISO time; a time without a zone is taken as UTC."""
    t = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_day(t: datetime) -> date:
    return t.astimezone(UTC).date()


def _lines(path: Path) -> Iterator[dict[str, Any]]:
    """The JSON objects of a JSONL file; a broken line (e.g. cut off mid-write) is skipped."""
    with path.open(encoding="utf-8") as f:
        for line in f:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                yield obj


def session_label(session_id: str) -> str:
    """A short, fixed label for a session id: the start of its SHA-256.

    Records are posted on a public issue. The label tells two records of the same session
    apart from two sessions (so a session is counted once) without publishing the id
    itself, which is part of the session's address in the Claude app.
    """
    return hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]


def _messages_in(path: Path, role: str, agent: str) -> Iterator[Message]:
    for d in _lines(path):
        msg = d.get("message")
        if d.get("type") != "assistant" or not isinstance(msg, dict):
            continue
        usage, model, mid = msg.get("usage"), str(msg.get("model") or ""), msg.get("id")
        # "<synthetic>" messages are written by Claude Code itself, not by the API.
        if not isinstance(usage, dict) or not mid or model.startswith("<"):
            continue
        yield Message(
            id=str(mid),
            at=parse_time(str(d["timestamp"])),
            # Role, model and effort are cleaned here, before anything is counted or
            # written: a record is published, and holds labels only. The price is looked
            # up with the model id as the API gave it.
            role=clean_role(role),
            model=clean_model(model),
            effort=clean_effort(d.get("effort")),
            agent=agent,
            counts=counts_from_usage(usage, model),
        )


def _main_messages(main: Path) -> Iterator[Message]:
    """The main session's messages in ``<project>/<session>.jsonl`` (the orchestrator)."""
    return _messages_in(main, MAIN_ROLE, "main")


def _subagent_messages(sub: Path) -> Iterator[Message]:
    """One subagent's messages in ``<project>/<session>/subagents/agent-<id>.jsonl``."""
    meta_path = sub.with_suffix(".meta.json")
    meta: dict[str, Any] = {}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    role = str(meta.get("agentType") or "unknown")
    return _messages_in(sub, role, sub.stem.removeprefix("agent-"))


def read_session(transcript: Path) -> list[Message]:
    """One session's messages: its main transcript and its own subagents, oldest first.

    ``transcript`` is the main file, ``<projects-dir>/<project>/<session>.jsonl`` (what a
    Claude Code hook receives as ``transcript_path``).
    """
    found = list(_main_messages(transcript)) if transcript.is_file() else []
    for sub in sorted(transcript.with_suffix("").glob("subagents/agent-*.jsonl")):
        found += _subagent_messages(sub)
    by_id: dict[str, Message] = {}
    for m in found:
        by_id.setdefault(m.id, m)  # a message logged once per content block counts once
    return sorted(by_id.values(), key=lambda m: m.at)


@dataclass
class Group:
    """Counts of one day, role and model, with its efforts and the agents that began in it."""

    counts: Counts = field(default_factory=Counts)
    efforts: set[str] = field(default_factory=set)
    agents: set[str] = field(default_factory=set)


def session_record(messages: list[Message], session_id: str) -> dict[str, Any]:
    """One session's JSON record: its messages (oldest first) per UTC day, role and model.

    It holds only numbers, times, role and model names, efforts and the session's label.
    """
    if not messages:
        raise SystemExit("session_usage: no assistant messages found in the session's transcript")
    rows: dict[tuple[date, str, str], Group] = defaultdict(Group)
    total = Counts()
    # An agent that worked past midnight is counted on its first day only, so the days'
    # ``agents`` add up.
    seen: set[tuple[str, str]] = set()
    for m in messages:
        row = rows[utc_day(m.at), m.role, m.model]
        row.counts.add(m.counts)
        row.efforts.add(m.effort)
        if m.agent != "main" and (m.model, m.agent) not in seen:
            row.agents.add(m.agent)
            seen.add((m.model, m.agent))
        total.add(m.counts)
    return {
        "kind": SESSION_RECORD_KIND,
        "version": RECORD_VERSION,
        "session": session_label(session_id),
        "since": iso(messages[0].at),
        "until": iso(messages[-1].at),
        "price_note": PRICE_NOTE,
        "rows": [
            {
                "day": day.isoformat(),
                "role": role,
                "model": model,
                "effort": sorted(g.efforts),
                "agents": len(g.agents),
                **g.counts.as_dict(),
            }
            for (day, role, model), g in sorted(
                rows.items(), key=lambda kv: (kv[0][0], -kv[1].counts.cost)
            )
        ],
        "total": {"agents": len({agent for _, agent in seen}), **total.as_dict()},
        "unpriced_messages": total.unpriced,
        "unpriced_models": sorted({m.model for m in messages if m.counts.unpriced}),
    }


# --- markdown ------------------------------------------------------------------------------


def tokens(n: int) -> str:
    """1234567 -> '1.23 M', 45600 -> '45.6 k'."""
    if n >= 1_000_000:
        return f"{n / 1e6:.2f} M"
    if n >= 1_000:
        return f"{n / 1e3:.1f} k"
    return str(n)


def money(x: float | None) -> str:
    return "-" if x is None else f"${x:,.2f}"


_SUMMED = (
    "agents", "messages", "input", "cache_read", "cache_write", "output", "thinking", "total",
    "cost_usd",
)  # fmt: skip


def _over_days(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The rows per role and model, with the days added up (the most expensive first)."""
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for r in rows:
        m = merged.setdefault((r["role"], r["model"]), {"effort": [], **dict.fromkeys(_SUMMED, 0)})
        m.update(role=r["role"], model=r["model"], effort=sorted({*m["effort"], *r["effort"]}))
        for key in _SUMMED:
            m[key] += r[key]
    return sorted(merged.values(), key=lambda r: -r["cost_usd"])


def _per_day(rows: list[dict[str, Any]]) -> list[str]:
    """One line per UTC day, when there is more than one."""
    days: dict[str, dict[str, int]] = {}
    for r in rows:
        d = days.setdefault(r["day"], {"messages": 0, "total": 0})
        for key in d:
            d[key] += r[key]
    if len(days) < 2:
        return []
    lines = ["", "| UTC day | Messages | Total |", "|---|---:|---:|"]
    return lines + [
        f"| {day} | {d['messages']:,} | {tokens(d['total'])} |" for day, d in sorted(days.items())
    ]


def _table(record: dict[str, Any]) -> list[str]:
    """The window line, the table per role and model with its total row, and the days."""
    t = record["total"]
    lines = [
        f"Window {record['since']} → {record['until']} (UTC): {t['messages']:,} API messages "
        f"from the main session and {t['agents']} agents.",
        "",
        "| Role | Model | Effort | Agents | Messages | Input | Cache read | Cache write "
        "| Output | of which thinking | Total | List cost |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in _over_days(record["rows"]):
        lines.append(
            f"| {r['role']} | {r['model']} | {', '.join(r['effort'])} | {r['agents']} "
            f"| {r['messages']:,} | {tokens(r['input'])} | {tokens(r['cache_read'])} "
            f"| {tokens(r['cache_write'])} | {tokens(r['output'])} | {tokens(r['thinking'])} "
            f"| {tokens(r['total'])} | {money(r['cost_usd'])} |"
        )
    lines.append(
        f"| **Total** | | | {t['agents']} | {t['messages']:,} | {tokens(t['input'])} "
        f"| {tokens(t['cache_read'])} | {tokens(t['cache_write'])} | {tokens(t['output'])} "
        f"| {tokens(t['thinking'])} | **{tokens(t['total'])}** | **{money(t['cost_usd'])}** |"
    )
    return lines + _per_day(record["rows"])


def _unpriced_note(record: dict[str, Any]) -> list[str]:
    if not record["unpriced_messages"]:
        return []
    return [
        f"{record['unpriced_messages']} messages on a model with no known price "
        f"({', '.join(record['unpriced_models'])}) are counted in tokens but not in cost."
    ]


def render_session(record: dict[str, Any]) -> str:
    """The markdown of one session's record: the table only (no comparison, no task labels)."""
    lines = [SESSION_MARKER, "### Token use of one session", "", *_table(record), "", PRICE_NOTE]
    return "\n".join(lines + _unpriced_note(record)) + "\n"


def comment_body(markdown: str, record: dict[str, Any]) -> str:
    """The issue comment: the markdown, then the record as JSON."""
    body = f"{markdown}\n```json\n{_record_json(record)}\n```\n"
    if len(body) > MAX_COMMENT:
        raise SystemExit("session_usage: the record is too long for one GitHub comment")
    return body


def _record_json(record: dict[str, Any]) -> str:
    """The record with one line per field and per row: a long session has many rows, and
    GitHub refuses a comment of more than 65,536 characters."""

    def text(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    fields = []
    for key, value in record.items():
        if isinstance(value, list) and value and isinstance(value[0], dict):
            rows = ",\n  ".join(text(row) for row in value)
            fields.append(f" {text(key)}: [\n  {rows}\n ]")
        else:
            fields.append(f" {text(key)}: {text(value)}")
    return "{\n" + ",\n".join(fields) + "\n}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument(
        "--session-transcript",
        type=Path,
        required=True,
        help="the session's main transcript (<session>.jsonl)",
    )
    ap.add_argument("--comment", type=Path, help="write the issue comment (markdown + JSON) here")
    args = ap.parse_args(argv)
    transcript: Path = args.session_transcript
    record = session_record(read_session(transcript), transcript.stem)
    markdown = render_session(record)
    if args.comment:
        args.comment.write_text(comment_body(markdown, record), encoding="utf-8")
    sys.stdout.write(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
