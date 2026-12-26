"""Token use of one agent cycle, per UTC day, agent role and model, vs the night before.

A dev tool for the nightly cycle (`.claude/commands/agent-cycle.md`, step 7), not app code.

**The nightly thread** has no transcripts on its machine (#452), so a night is counted from
the session's event log: the pages the tool ``list_events`` (claude-code-remote) returned,
saved to files. The next cycle records the night before:

    python3 scripts/night_usage.py --events nightlog --next-page      # which page to read next
    python3 scripts/night_usage.py --events nightlog --comment comment.md --previous prev.json

See "the session's event log" below for the rules. A night that can't be checked against the
session's own totals gives "not measured" and the reason, never a number.

**Any other session** has the transcripts Claude Code writes on its own machine:

- the main session (the orchestrator): ``<projects-dir>/<project>/<session>.jsonl``;
- each subagent: ``<projects-dir>/<project>/<session>/subagents/agent-<id>.jsonl``, with
  ``agent-<id>.meta.json`` next to it (``agentType``, the task label ``description``, ``model``).

Only counts and labels are copied (role, model, effort, task label, token counts). Prompts,
transcript text and file contents are never read into the output.

    python3 scripts/night_usage.py                                  # the latest cycle, to stdout
    python3 scripts/night_usage.py --since 2026-12-17T23:42:00Z --merged 2 --prs 3 \\
        --previous prev.json --json tonight.json --comment comment.md

``--previous`` takes last night's JSON record, a markdown comment that holds it in a fenced
``json`` block, or the comment list ``gh api --paginate --slurp .../issues/<n>/comments`` returns
(the latest comment with a record from before this window is used).

Each message counts on the UTC day it was sent (#496): a record's rows carry their ``day``.

One session's own record, for a session that isn't a nightly cycle (#381; counts and labels
only, without the task labels):

    python3 scripts/night_usage.py --comment comment.md \\
        --session-transcript ~/.claude/projects/<project>/<session>.jsonl

Both kinds of record are read by the daily collector of the project dashboards
(``src/baby_sleep/project_metrics/agent_tokens.py``, docs/PROJECT_METRICS.md "Agent tokens").

Definitions follow docs/analysis/2026-12-17-token-usage-new-vs-old-rules.md: one row per API
message (Claude Code logs a message once per content block with the same counts, so repeats are
dropped by message id), "orchestrator" for the main session, thinking tokens are part of output.
Uses the standard library only, so it runs before ``uv sync``.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

MARKER = "<!-- night-usage v1 -->"
RECORD_KIND = "night_usage"
# One session that isn't a nightly cycle (#381): its own marker and kind, so the nightly
# comparison (``load_previous``) never reads one as "last night".
MAX_COMMENT = 65_536  # characters GitHub accepts in one comment
SESSION_MARKER = "<!-- session-usage v1 -->"
SESSION_RECORD_KIND = "session_usage"
# Version 2 (#496): each row has its UTC ``day``. A version 1 row has none.
RECORD_VERSION = 2
# Where a night was counted from (``source`` of its record).
TRANSCRIPTS = "transcripts"
EVENT_LOG = "event_log"
CHANGE_FLAG_PCT = 25.0  # a role whose cost moved more than this is named in the report

# Whose comments on the records issue may be read back as "last night": people with a role
# in the repository (GitHub's ``author_association``). The issue is public, so anyone else
# could post a made-up record. The collector has the same rule (agent_tokens.py).
COUNTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})

# The role of output that can't be given to one agent role, and of a compaction's tokens (read
# as "not split by agent"; a label has no spaces). Never an estimate of who used them.
NOT_SPLIT = "not-split-by-agent"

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


def clean_model(value: Any) -> str:
    """A model id as a label, without the release date some ids end with."""
    return clean_label(_MODEL_DATE.sub("", value.strip()) if isinstance(value, str) else value)


def clean_effort(value: Any) -> str:
    """An effort from its known values (none recorded: ``not recorded``), or ``other``."""
    if not value:
        return NO_EFFORT
    return value if isinstance(value, str) and value in EFFORTS else OTHER_LABEL


def clean_task_label(value: Any) -> str:
    """A task label on one line and without backticks, so it can't open a code block."""
    return " ".join(str(value or "").replace("`", "'").split())


# Prompts that start no cycle: background agents finishing and messages from other sessions.
NOT_A_CYCLE_START = {"task-notification", "peer"}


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


NOT_SPLIT_NOTE = (
    f"{NOT_SPLIT}: the log gives output per model only. Output of a model that several roles "
    "used is on this line, and those roles' own lines are without it. So is what the compaction "
    "of a long conversation read. Exact per model, never estimated per role."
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
    label: str  # the task label the orchestrator gave the subagent ("" for main)
    counts: Counts
    session: str = ""  # the id of the session it belongs to (its transcript's file name)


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


def _messages_in(path: Path, role: str, agent: str, label: str, session: str) -> Iterator[Message]:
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
            role=clean_label(role),
            model=clean_model(model),
            effort=clean_effort(d.get("effort")),
            agent=agent,
            label=clean_task_label(label),
            counts=counts_from_usage(usage, model),
            session=session,
        )


def _is_cycle_prompt(d: dict[str, Any]) -> bool:
    """A prompt to the main session that can start a cycle (a person's or a scheduled one)."""
    if d.get("type") != "user" or d.get("isMeta"):
        return False
    origin = d.get("origin")
    if not isinstance(origin, dict) or origin.get("kind") in NOT_A_CYCLE_START:
        return False
    content = (d.get("message") or {}).get("content")
    if isinstance(content, list):  # tool results come back as lists of blocks
        return not any(b.get("type") == "tool_result" for b in content if isinstance(b, dict))
    return isinstance(content, str)


@dataclass
class Transcripts:
    """Every API message found, deduplicated by id, and the times of cycle-starting prompts."""

    messages: list[Message] = field(default_factory=list)
    prompts: list[datetime] = field(default_factory=list)


def read_transcripts(projects_dir: Path) -> Transcripts:
    """Read all main-session and subagent transcripts under ``projects_dir``."""
    out = Transcripts()
    seen: set[str] = set()

    def keep(found: Iterable[Message]) -> None:
        for m in found:
            if m.id not in seen:
                seen.add(m.id)
                out.messages.append(m)

    for main in sorted(projects_dir.glob("*/*.jsonl")):
        keep(_main_messages(main))
        out.prompts += [
            parse_time(str(d["timestamp"])) for d in _lines(main) if _is_cycle_prompt(d)
        ]
    for sub in sorted(projects_dir.glob("*/*/subagents/agent-*.jsonl")):
        keep(_subagent_messages(sub))
    out.messages.sort(key=lambda m: m.at)
    return out


def _main_messages(main: Path) -> Iterator[Message]:
    """The main session's messages in ``<project>/<session>.jsonl`` (the orchestrator)."""
    return _messages_in(main, "orchestrator", "main", "", main.stem)


def _subagent_messages(sub: Path) -> Iterator[Message]:
    """One subagent's messages in ``<project>/<session>/subagents/agent-<id>.jsonl``."""
    meta_path = sub.with_suffix(".meta.json")
    meta: dict[str, Any] = {}
    if meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    role = str(meta.get("agentType") or "unknown")
    label = str(meta.get("description") or "")
    return _messages_in(sub, role, sub.stem.removeprefix("agent-"), label, sub.parent.parent.name)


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


def default_window(t: Transcripts) -> tuple[datetime, datetime]:
    """The latest cycle: from the last cycle-starting prompt to the last message."""
    if not t.messages:
        raise SystemExit("night_usage: no assistant messages found in the transcripts")
    until = t.messages[-1].at
    starts = [p for p in t.prompts if p <= until]
    return (max(starts) if starts else t.messages[0].at), until


@dataclass
class Group:
    """Counts of one role (or one role and model), with what is needed to describe it."""

    counts: Counts = field(default_factory=Counts)
    models: set[str] = field(default_factory=set)
    efforts: set[str] = field(default_factory=set)
    agents: set[str] = field(default_factory=set)
    labels: list[str] = field(default_factory=list)

    def add(self, m: Message, new_agent: bool = True) -> None:
        self.counts.add(m.counts)
        self.models.add(m.model)
        self.efforts.add(m.effort)
        if new_agent:
            self.agents.add(m.agent)
        if m.label and m.label not in self.labels:
            self.labels.append(m.label)


def summarize(
    messages: Iterable[Message],
    since: datetime,
    until: datetime,
    merged: int | None = None,
    prs: int | None = None,
) -> dict[str, Any]:
    """The night's JSON record: rows per day, role and model, per role, and the total."""
    rows: dict[tuple[date, str, str], Group] = {}
    roles: dict[str, Group] = {}
    total = Group()
    sessions: set[str] = set()
    unpriced_models: set[str] = set()
    # An agent that worked past midnight is counted on its first day only, so the days'
    # ``agents`` add up (the messages come oldest first).
    counted: set[tuple[str, str, str]] = set()
    for m in messages:
        if since <= m.at <= until:
            if m.counts.unpriced:
                unpriced_models.add(m.model)
            row = rows.setdefault((utc_day(m.at), m.role, m.model), Group())
            agent = (m.role, m.model, m.agent)
            row.add(m, new_agent=agent not in counted)
            counted.add(agent)
            roles.setdefault(m.role, Group()).add(m)
            total.add(m)
            if m.session:
                sessions.add(session_label(m.session))

    def agent_count(g: Group) -> int:
        return len(g.agents - {"main"})

    record: dict[str, Any] = {
        "kind": RECORD_KIND,
        "version": RECORD_VERSION,
        "source": TRANSCRIPTS,
        "since": iso(since),
        "until": iso(until),
        # The sessions the cycle ran in, as labels (#381): the collector leaves out a
        # session's own record when a cycle's record already counts that session.
        "sessions": sorted(sessions),
        "merged": merged,
        "prs": prs,
        "price_note": PRICE_NOTE,
        "rows": [
            {
                "day": day.isoformat(),
                "role": role,
                "model": model,
                "effort": sorted(g.efforts),
                "agents": agent_count(g),
                **g.counts.as_dict(),
            }
            for (day, role, model), g in sorted(
                rows.items(), key=lambda kv: (kv[0][0], -kv[1].counts.cost)
            )
        ],
        "roles": {
            role: {
                "models": sorted(g.models),
                "effort": sorted(g.efforts),
                "agents": agent_count(g),
                "labels": g.labels,
                **g.counts.as_dict(),
            }
            for role, g in sorted(roles.items(), key=lambda kv: -kv[1].counts.cost)
        },
        "total": {"agents": agent_count(total), **total.counts.as_dict()},
        "unpriced_messages": total.counts.unpriced,
        "unpriced_models": sorted(unpriced_models),
    }
    return record


def session_record(messages: list[Message], session_id: str) -> dict[str, Any]:
    """One session's JSON record (#381): all its messages, per UTC day, role and model.

    The same counting as the night's record (``summarize``), with fewer fields: no task
    labels (they are free text written in the session) and no PR counts. So it holds only
    numbers, times, role and model names, efforts and the session's label.
    """
    if not messages:
        raise SystemExit("night_usage: no assistant messages found in the session's transcript")
    night = summarize(messages, messages[0].at, messages[-1].at)
    kept = ("since", "until", "price_note", "rows", "total", "unpriced_messages", "unpriced_models")
    return {
        "kind": SESSION_RECORD_KIND,
        "version": RECORD_VERSION,
        "session": session_label(session_id),
        **{key: night[key] for key in kept},
    }


# --- the session's event log (#452) --------------------------------------------------------
#
# What ``list_events`` returns, one page per file. Used: the ``assistant`` events (each API
# message with its role, model and input and cache counts), the ``result`` events (written
# when a turn ends, with the session's running totals per model, subagents included), the
# compactions, and when prompts came in. Message text is never copied. The rules:
#
# - The messages' own output counts are only partial, so output and thinking come from the
#   change in the running totals. They are known per model, not per agent.
# - A night is measured only if its messages' input and cache tokens add up to the change in
#   the totals, per model. The one gap allowed is a compaction's own call, which leaves no
#   message: at most the size of the conversation that was compacted.
# - Anything else gives ``NotMeasured`` with the reason: a page is missing, a total fell, the
#   night has no closing result, or the log looks different from what is known here.

# A nightly cycle starts by itself about 23:42 UTC. The night of a date is the cycle that
# started from 18:00 that day to 06:00 the next.
NIGHT_FROM = timedelta(hours=18)
NIGHT_LENGTH = timedelta(hours=12)
_TOTAL_FIELDS = {
    "input": "inputTokens",
    "cache_read": "cacheReadInputTokens",
    "cache_write": "cacheCreationInputTokens",
    "cache_write_1h": "cacheCreationEphemeral1hInputTokens",
    "output": "outputTokens",
    "thinking": "thinkingTokens",
}
# The Claude plan's limits that are recorded (#497), and how long each window lasts. The log
# sometimes has others, whose meaning isn't known: those are left out.
LIMIT_WINDOWS = {"five_hour": timedelta(hours=5), "seven_day": timedelta(days=7)}
LIMIT_NAMES = {"five_hour": "5-hour limit", "seven_day": "weekly limit"}
MAX_USED_PCT = 150.0  # above 100 with extra usage; far above it the number means something else
_PROMPT_FIELDS = ("input", "cache_read", "cache_write_5m", "cache_write_1h")


class NotMeasured(Exception):
    """Why a night can't be counted: our own words, safe for the report."""


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


@dataclass(frozen=True)
class Event:
    """One event of the log: its id, time, kind (``assistant``, ``result``, …) and fields."""

    id: str
    at: datetime
    kind: str
    body: dict[str, Any]

    @property
    def is_scheduled_start(self) -> bool:
        """A scheduled task's message, such as the one that starts the nightly cycle."""
        return (
            self.body.get("type") == "queued_notification"
            and _dict(self.body.get("notification")).get("fire_reason") == "scheduled"
        )

    @property
    def is_outside_message(self) -> bool:
        """A message from a person or another session (not a tool result or an own agent)."""
        return self.kind == "user" and bool(
            self.body.get("inbound_origin") or _dict(self.body.get("origin")).get("kind") == "human"
        )


def _event(raw: Any) -> Event:
    """One event as the tool returns it: ``{created_at, <kind>: {uuid, <catchall>: {…}}}``."""
    catchall = "internal_anthropic_catchall"
    raw = _dict(raw)
    kind = next((k for k in raw if k not in ("created_at", catchall)), "other")
    outer = raw if kind == "other" else _dict(raw[kind])
    body = _dict(outer.get(catchall)) or outer
    try:
        at = parse_time(str(raw["created_at"]))
    except (KeyError, ValueError):
        raise NotMeasured("an event in the log has no readable time") from None
    return Event(str(outer.get("uuid") or body.get("uuid") or ""), at, kind, body)


@dataclass(frozen=True)
class Page:
    """One saved page of the log, its events in the log's order."""

    events: list[Event]
    has_more: bool  # older events remain before this page

    @property
    def ids(self) -> set[str]:
        return {e.id for e in self.events if e.id}


def read_page(path: Path) -> Page | None:
    """A saved answer of ``list_events``: some words, then one JSON object. None if empty."""
    try:
        text = path.read_text(encoding="utf-8")
        found, _ = json.JSONDecoder().raw_decode(text, text.index("{"))
        page = _dict(_dict(found).get("ccr")) or _dict(found)
        raw = page["data"]
        if not isinstance(raw, list):
            raise ValueError
    except (OSError, ValueError, KeyError, RecursionError):
        raise NotMeasured(f"{path.name} is not a whole page of the log") from None
    return Page([_event(e) for e in raw], bool(page.get("has_more"))) if raw else None


def page_files(paths: Iterable[Path]) -> list[Path]:
    """The files named, and every file in the folders named."""
    return [
        file
        for path in paths
        for file in (sorted(f for f in path.iterdir() if f.is_file()) if path.is_dir() else [path])
    ]


@dataclass
class EventLog:
    """The saved pages as one list of events, oldest first.

    Two pages are known to follow each other only when they share an event (``next_page``
    asks for the pages that way). ``holes`` are the places in ``events`` where that proof is
    missing: events may be lost before that position.
    """

    events: list[Event] = field(default_factory=list)
    holes: set[int] = field(default_factory=set)
    # The oldest page of the unbroken row of pages that ends with the newest one.
    oldest: Page | None = None

    @classmethod
    def from_pages(cls, pages: Iterable[Page | None]) -> EventLog:
        log = cls()
        seen: set[str] = set()
        for page in sorted((p for p in pages if p), key=lambda p: p.events[0].at):
            new = [e for e in page.events if not e.id or e.id not in seen]
            if len(new) == len(page.events):  # nothing in common with the pages before
                log.holes.add(len(log.events))
                log.oldest = page
            log.events += new
            seen |= page.ids
        return log

    def last(self, kind: str, start: int, stop: int) -> int | None:
        """The position of the last event of ``kind`` in ``events[start:stop]``."""
        return next(
            (i for i in range(stop - 1, start - 1, -1) if self.events[i].kind == kind), None
        )


@dataclass(frozen=True)
class NightSpan:
    """Where a night is in the log (positions in ``EventLog.events``)."""

    before: int  # the last result before the cycle: the running totals it started from
    start: int  # the scheduled message that started the cycle
    end: int  # the cycle's closing result


def default_night(now: datetime) -> date:
    """The night before the one ``now`` is in: what a cycle records when it starts."""
    return utc_day(now - NIGHT_FROM) - timedelta(days=1)


def _agent(e: Event) -> str:
    """The id of the subagent an event belongs to, or "" for the main session."""
    return str(e.body.get("agent_id") or "")


def _night_start(log: EventLog, night: date) -> int | None:
    begin = datetime.combine(night, datetime.min.time(), tzinfo=UTC) + NIGHT_FROM
    for i, e in enumerate(log.events):
        if e.is_scheduled_start and begin <= e.at < begin + NIGHT_LENGTH:
            return i
    return None


def find_night(log: EventLog, night: date) -> NightSpan:
    """The cycle that started on ``night``, from its scheduled start to its closing result.

    A cycle may end several turns (it waits for an agent, and goes on when the agent is
    done), so its closing result is the last one before something new starts: a message
    from a person or another session after the cycle's first result, or the next night's
    scheduled start. That something must be in the log, or the cycle might still go on.
    """
    events = log.events
    start = _night_start(log, night)
    if start is None:
        raise NotMeasured(f"the log pages hold no scheduled start for the night of {night}")
    before = log.last("result", 0, start)
    if before is None:
        raise NotMeasured("the log pages don't go back to the last result before the cycle")
    first_result = next(
        (i for i in range(start, len(events)) if events[i].kind == "result"), len(events)
    )
    next_start = next(
        (
            i
            for i in range(start + 1, len(events))
            if (events[i].is_outside_message and i > first_result)
            or (events[i].is_scheduled_start and events[i].at >= events[start].at + NIGHT_LENGTH)
        ),
        None,
    )
    end = log.last("result", start, len(events) if next_start is None else next_start)
    if end is None:
        raise NotMeasured("the cycle has no closing result, so its totals were never written")
    if next_start is None:
        raise NotMeasured("the log pages don't show what came after the cycle")
    if any(before < hole <= next_start for hole in log.holes):
        raise NotMeasured("a page of the log is missing")
    agents = {_agent(e) for e in events[start:end]} - {""}
    if any(e.kind == "assistant" for e in events[end:next_start]) or any(
        e.kind == "assistant" and _agent(e) in agents for e in events[next_start:]
    ):
        raise NotMeasured("the cycle went on after its last result")
    if any(e.kind == "assistant" for e in events[before:start]):
        raise NotMeasured("the work before the cycle has no closing result")
    return NightSpan(before, start, end)


def next_page(log: EventLog, night: date) -> str | None:
    """The ``before_id`` for the next (older) page, or None when the pages reach far enough.

    Not the page's oldest event but the one after it: so the next page ends with an event
    this page has too, which proves that nothing between them is missing.
    """
    if log.oldest is None:
        raise NotMeasured("there are no log pages yet: ask for the newest one first")
    unbroken = EventLog(log.events[max(log.holes) :])
    start = _night_start(unbroken, night)
    if start is not None and unbroken.last("result", 0, start) is not None:
        return None
    ids = [e.id for e in log.oldest.events if e.id]
    if not log.oldest.has_more or len(ids) < 2:
        raise NotMeasured(f"the log has no older pages, and no whole cycle on the night of {night}")
    return ids[1]


def _count(fields: dict[str, Any], key: str) -> int:
    """A token count of the log: a whole number, not negative (missing or null is 0)."""
    value = fields.get(key)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise NotMeasured(f"{key} in the log is not a count")
    return value


def running_totals(result: Event) -> dict[str, Counts]:
    """The session's totals so far per model, from a ``result`` event (``modelUsage``)."""
    usage = result.body.get("modelUsage")
    if not isinstance(usage, dict) or not usage:
        raise NotMeasured("a result in the log has no totals per model")
    totals = {}
    for model, value in usage.items():
        fields = _dict(value)
        if any(key not in fields for key in _TOTAL_FIELDS.values()):
            raise NotMeasured("a total in the log lacks one of the counts")
        n = {name: _count(fields, key) for name, key in _TOTAL_FIELDS.items()}
        write_5m = n.pop("cache_write") - n["cache_write_1h"]
        if write_5m < 0:
            raise NotMeasured("the cache writes in the log don't add up")
        totals[str(model)] = Counts(cache_write_5m=write_5m, **n)
    return totals


def _difference(now: Counts, before: Counts) -> Counts:
    names = (*_PROMPT_FIELDS, "output", "thinking")
    return Counts(**{name: getattr(now, name) - getattr(before, name) for name in names})


def _log_messages(events: Iterable[Event], seen: set[str]) -> list[Message]:
    """The API messages among ``events``, each once, with the output counts left out.

    ``Message.model`` is the model id as the log gives it, to match the totals.
    """
    found = []
    for e in events:
        msg = _dict(e.body.get("message"))
        usage, model, mid = msg.get("usage"), str(msg.get("model") or ""), str(msg.get("id") or "")
        if e.kind != "assistant" or not isinstance(usage, dict) or not mid or mid in seen:
            continue
        if model.startswith("<"):  # written by Claude Code itself, not by the API
            continue
        seen.add(mid)
        for key in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"):
            _count(usage, key)
        _count(_dict(usage.get("cache_creation")), "ephemeral_1h_input_tokens")
        counts = counts_from_usage(
            {**usage, "output_tokens": 0, "output_tokens_details": {}}, model
        )
        is_agent = bool(_agent(e) or e.body.get("parent_tool_use_id"))
        role = (e.body.get("subagent_type") or "unknown") if is_agent else "orchestrator"
        found.append(
            Message(
                id=mid,
                at=e.at,
                role=clean_label(role),
                model=model,
                effort=NO_EFFORT,  # the log doesn't say it
                agent=(_agent(e) or str(role)) if is_agent else "main",
                label="",  # what an agent was asked is text of the log: not copied
                counts=counts,
                session=str(e.body.get("session_id") or ""),
            )
        )
    return found


def _stretch(
    messages: list[Message], used: dict[str, Counts], compactions: list[Event], end: datetime
) -> list[Message] | None:
    """The night's messages between two results, with the output they were given.

    ``used`` is the change in the totals per model. None if the messages don't add up to it.
    What no message can be given becomes an entry without messages of its own:

    - a compaction's tokens go to ``NOT_SPLIT``;
    - a model's output and thinking go to the role that used the model, when only one did;
      otherwise to ``NOT_SPLIT``;
    - their day is the day of the model's messages, when all are on one day. Across midnight
      it isn't known how much was written before, so all of it is on the day of the result
      that reports it.
    """
    gaps = {}
    for model in {*used, *(m.model for m in messages)}:
        sent = Counts()
        for m in messages:
            if m.model == model:
                sent.add(m.counts)
        gaps[model] = _difference(used.get(model, Counts()), sent)
    sizes = [getattr(gap, name) for gap in gaps.values() for name in _PROMPT_FIELDS]
    allowed = sum(_count(_dict(c.body.get("compact_metadata")), "pre_tokens") for c in compactions)
    if min(sizes, default=0) < 0 or sum(sizes) > allowed:
        return None
    out = list(messages)
    for model, gap in gaps.items():
        own = [m for m in messages if m.model == model]
        roles = {m.role for m in own}
        times = [m.at for m in own]
        if any(getattr(gap, name) for name in _PROMPT_FIELDS):
            roles.add(NOT_SPLIT)
            times += [c.at for c in compactions]
        role = roles.pop() if len(roles) == 1 else NOT_SPLIT
        at = max(times) if len({utc_day(t) for t in times}) == 1 else end
        # The output goes to an agent already counted, so the number of agents stays right.
        agent = own[-1].agent if own and role != NOT_SPLIT else "main"
        written = Counts(output=gap.output, thinking=gap.thinking)
        left = _difference(gap, written)
        for to, counts in ((role, written), (NOT_SPLIT, left)):
            if counts.total:
                out.append(Message("", at, to, model, NO_EFFORT, agent, "", priced(counts, model)))
    return out


def night_from_log(log: EventLog, span: NightSpan) -> list[Message]:
    """Every token of the night, checked against the session's own totals.

    Checked result by result where the messages add up, so that a turn only one role worked
    in gives that role its output. An agent still working when a turn ended can put its last
    message on the other side of the result: those stretches are then checked together.
    """
    events = log.events
    totals = running_totals(events[span.before])
    seen: set[str] = set()
    out: list[Message] = []
    messages: list[Message] = []
    compactions: list[Event] = []
    previous, position = totals, span.before
    for i in range(span.before + 1, span.end + 1):
        if events[i].kind != "result":
            continue
        now = running_totals(events[i])
        for model, before in previous.items():
            change = _difference(now.get(model, Counts()), before)
            if min(getattr(change, n) for n in (*_PROMPT_FIELDS, "output", "thinking")) < 0:
                raise NotMeasured("the session's totals fell: they were started again")
        between = events[position:i]
        messages += _log_messages(between, seen)
        compactions += [e for e in between if e.body.get("subtype") == "compact_boundary"]
        used = {m: _difference(c, totals.get(m, Counts())) for m, c in now.items()}
        done = _stretch(messages, used, compactions, events[i].at)
        if done is not None:
            out, messages, compactions, totals = out + done, [], [], now
        previous, position = now, i
    if totals is not previous:
        raise NotMeasured("the messages in the log don't add up to the session's own totals")
    return out


def _limit_reading(at: datetime, window: str, values: dict[str, Any]) -> dict[str, Any] | None:
    """One limit's use at ``at``, or None when it isn't in the form known here."""
    used, resets = values.get("utilization"), values.get("resetsAt")
    if (
        isinstance(used, bool)
        or not isinstance(used, int | float)
        or not 0 <= used * 100 <= MAX_USED_PCT
    ):
        return None
    if isinstance(resets, bool) or not isinstance(resets, int):
        return None
    left = resets - at.timestamp()
    if not 0 < left <= LIMIT_WINDOWS[window].total_seconds() + 3600:
        return None  # already reset, or not the window it is named for
    return {
        "at": iso(at),
        "window": window,
        "used_pct": round(used * 100, 1),
        "resets_at": iso(datetime.fromtimestamp(resets, UTC)),
    }


def limit_readings(events: Iterable[Event]) -> list[dict[str, Any]]:
    """How much of the plan's 5-hour and weekly limits was used, when the log says so (#497).

    The time, the window, the percentage and the reset time; nothing else of the event. Kept
    per window: each reading that differs from the one before it, and the newest one.
    """
    readings: list[dict[str, Any]] = []
    newest: dict[str, dict[str, Any]] = {}
    for e in events:
        if e.kind != "rate_limit_event":
            continue
        windows = _dict(_dict(e.body.get("rate_limit_info")).get("unifiedWindows"))
        for window in LIMIT_WINDOWS:
            reading = _limit_reading(e.at, window, _dict(windows.get(window)))
            if reading is None:
                continue
            before = newest.get(window)
            if before is None or any(before[k] != reading[k] for k in ("used_pct", "resets_at")):
                readings.append(reading)
            newest[window] = reading
    readings += [r for r in newest.values() if r not in readings]
    return sorted(readings, key=lambda r: (r["at"], r["window"]))


def night_record(log: EventLog, night: date, merged: int | None, prs: int | None) -> dict[str, Any]:
    """The JSON record of the night of ``night``, from the event log."""
    span = find_night(log, night)
    since, until = log.events[span.start].at, log.events[span.end].at
    found = [
        # The log's order isn't exactly by time: kept inside the window by a moment.
        replace(m, model=clean_model(m.model), at=min(max(m.at, since), until))
        for m in night_from_log(log, span)
    ]
    return {
        **summarize(found, since, until, merged, prs),
        "source": EVENT_LOG,
        # Up to the newest page, so tonight's first readings too: as fresh as the log is.
        "limits": limit_readings(log.events[span.before :]),
    }


# --- last night's record -------------------------------------------------------------------

_FENCED_JSON = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)


def record_from_text(text: str) -> dict[str, Any] | None:
    """The night record in a markdown comment (its last fenced json block), if any."""
    for block in reversed(_FENCED_JSON.findall(text)):
        try:
            obj = json.loads(block)
        except (ValueError, RecursionError):  # broken JSON, a huge number, deep nesting
            continue
        if isinstance(obj, dict) and obj.get("kind") == RECORD_KIND:
            return obj
    return None


def _flatten(obj: Any) -> Iterator[Any]:
    """Comments from ``gh api --paginate --slurp`` come as a list of pages (lists)."""
    if isinstance(obj, list):
        for item in obj:
            yield from _flatten(item)
    else:
        yield obj


def load_previous(text: str, before: datetime) -> dict[str, Any] | None:
    """Last night's record from a JSON record, a comment body or a list of issue comments.

    Only a record whose window ended by ``before`` counts, so running the script twice in
    one night (after tonight's comment is posted) still compares with the night before.
    """
    try:
        obj: Any = json.loads(text)
    except (ValueError, RecursionError):
        obj = None
    found: list[dict[str, Any] | None]
    if isinstance(obj, dict) and obj.get("kind") == RECORD_KIND:
        found = [obj]
    elif isinstance(obj, list):
        # The issue is public: only comments by people with a role in the repository count.
        comments = [
            c
            for c in _flatten(obj)
            if isinstance(c, dict) and c.get("author_association") in COUNTED_AUTHORS
        ]
        comments.sort(key=lambda c: str(c.get("created_at") or ""))
        found = [record_from_text(str(c.get("body") or "")) for c in comments]
    else:
        found = [record_from_text(text)]
    candidates = [clean for clean in map(previous_fields, found) if clean]
    earlier = [r for r in candidates if parse_time(r["until"]) <= before]
    return max(earlier, key=lambda r: str(r["until"])) if earlier else None


def previous_fields(record: dict[str, Any] | None) -> dict[str, Any] | None:
    """What the comparison uses of an earlier record, each value checked; else None.

    Tonight's comment is posted from the owner's account and read by the collector, so
    nothing of an earlier record is copied into it as it is: times are parsed and written
    again, roles, models and efforts go through the label rules, and numbers must be
    numbers. A record that doesn't fit is not used.
    """
    if not record:
        return None
    try:
        roles = {
            clean_label(role): {
                "models": [clean_model(m) for m in list(info["models"])[:20]],
                "effort": [clean_effort(e) for e in list(info["effort"])[:20]],
                "cost_usd": float(info["cost_usd"]),
            }
            for role, info in list(dict(record["roles"]).items())[:100]
        }
        return {
            "kind": RECORD_KIND,
            "since": iso(parse_time(str(record["since"]))),
            "until": iso(parse_time(str(record["until"]))),
            "roles": roles,
            "total": {
                "cost_usd": float(record["total"]["cost_usd"]),
                "total": int(record["total"]["total"]),
            },
        }
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


@dataclass(frozen=True)
class RoleChange:
    """One role tonight vs last night."""

    role: str
    cost: float | None
    prev_cost: float | None
    notes: list[str]

    @property
    def pct(self) -> float | None:
        if self.cost is None or not self.prev_cost:
            return None
        return (self.cost - self.prev_cost) / self.prev_cost * 100

    @property
    def flagged(self) -> bool:
        return bool(self.notes) or (self.pct is not None and abs(self.pct) > CHANGE_FLAG_PCT)


def compare(cur: dict[str, Any], prev: dict[str, Any]) -> list[RoleChange]:
    """Per role: cost now and last night, and whether its model or effort changed."""
    out = []
    cur_roles, prev_roles = cur["roles"], prev["roles"]
    for role in list(cur_roles) + [r for r in prev_roles if r not in cur_roles]:
        now, before = cur_roles.get(role), prev_roles.get(role)
        notes = []
        if now and before:
            for key, word in (("models", "model"), ("effort", "effort")):
                if now[key] != before[key]:
                    notes.append(f"{word} {', '.join(before[key])} → {', '.join(now[key])}")
        elif now:
            notes.append("not run last night")
        else:
            notes.append("not run tonight")
        out.append(
            RoleChange(
                role,
                now["cost_usd"] if now else None,
                before["cost_usd"] if before else None,
                notes,
            )
        )
    return out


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


def change(now: float | None, before: float | None) -> str:
    if now is None or before is None:
        return "-"
    diff = now - before
    sign = "+" if diff >= 0 else "-"
    pct = f" ({sign}{abs(diff) / before * 100:.0f}%)" if before else ""
    return f"{sign}${abs(diff):,.2f}{pct}"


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


def _limits(record: dict[str, Any]) -> list[str]:
    """One line per limit of the Claude plan: its newest reading."""
    newest = {r["window"]: r for r in record.get("limits", [])}
    if not newest:
        return []
    return [""] + [
        f"- Claude plan, {LIMIT_NAMES[window]}: {r['used_pct']:g}% used at {r['at']}, "
        f"resets at {r['resets_at']}."
        for window, r in sorted(newest.items(), reverse=True)
    ]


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


def render(record: dict[str, Any], prev: dict[str, Any] | None = None) -> str:
    """The markdown summary: tables, per-PR cost, flags and what each role did."""
    t = record["total"]
    from_log = record["source"] == EVENT_LOG
    title = "Token use of the last night" if from_log else "Token use tonight vs last night"
    lines = [MARKER, f"### {title}", "", *_table(record), *_limits(record)]

    if prev is not None:
        changes = compare(record, prev)
        pt = prev["total"]
        lines += [
            "",
            f"Compared with the night of {prev['since']} → {prev['until']}:",
            "",
            "| Role | Model | Effort | List cost | Last night | Change | Note |",
            "|---|---|---|---:|---:|---:|---|",
        ]
        for c in changes:
            info = record["roles"].get(c.role) or prev["roles"][c.role]
            note = "; ".join(c.notes)
            if c.pct is not None and abs(c.pct) > CHANGE_FLAG_PCT:
                note = "; ".join([f"cost {c.pct:+.0f}%", *c.notes])
            lines.append(
                f"| {c.role} | {', '.join(info['models'])} | {', '.join(info['effort'])} "
                f"| {money(c.cost)} | {money(c.prev_cost)} | {change(c.cost, c.prev_cost)} "
                f"| {'⚑ ' + note if c.flagged else ''} |"
            )
        lines.append(
            f"| **Total** | | | **{money(t['cost_usd'])}** | {money(pt['cost_usd'])} "
            f"| {change(t['cost_usd'], pt['cost_usd'])} | tokens {tokens(t['total'])} vs "
            f"{tokens(pt['total'])} |"
        )
        flagged = [c.role for c in changes if c.flagged]
        lines += ["", f"Flagged roles: {', '.join(flagged) if flagged else 'none'}."]
    else:
        lines += ["", "No record from last night to compare with."]

    per_pr = []
    for key, word in (("merged", "merged PR"), ("prs", "PR touched")):
        n = record.get(key)
        if n:
            per_pr.append(f"{money(t['cost_usd'] / n)} per {word} ({n})")
        elif n == 0:
            per_pr.append(f"no {word}s")
    if per_pr:
        lines += ["", "Cost " + "; ".join(per_pr) + "."]

    if NOT_SPLIT in record["roles"]:
        lines += ["", NOT_SPLIT_NOTE]
    if not from_log:  # the event log record has no task labels
        lines += ["", "What each role did:"]
        for role, info in record["roles"].items():
            did = "; ".join(info["labels"]) if info["labels"] else "(main session)"
            lines.append(f"- **{role}** ({info['agents']} agents): {did}")

    lines += ["", PRICE_NOTE, *_unpriced_note(record)]
    if not from_log:
        lines.append(
            "Not counted: the orchestrator's turn after this script ran (writing the report)."
        )
    return "\n".join(lines) + "\n"


def comment_body(markdown: str, record: dict[str, Any]) -> str:
    """The issue comment: the markdown, then the record the next night reads back."""
    body = f"{markdown}\n```json\n{_record_json(record)}\n```\n"
    if len(body) > MAX_COMMENT:
        raise SystemExit("night_usage: the record is too long for one GitHub comment")
    return body


def _record_json(record: dict[str, Any]) -> str:
    """The record with one line per field and per row: a long session has many rows, and
    GitHub refuses a comment of more than 65,536 characters."""

    def text(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False)

    fields = []
    for key, value in record.items():
        if key in ("rows", "limits") and value:
            rows = ",\n  ".join(text(row) for row in value)
            fields.append(f" {text(key)}: [\n  {rows}\n ]")
        else:
            fields.append(f" {text(key)}: {text(value)}")
    return "{\n" + ",\n".join(fields) + "\n}"


def _main_events(args: argparse.Namespace, now: datetime) -> int:
    """``--events``: the next page to read, or the record of a night. 1: not measured."""
    night: date = args.night or default_night(now)
    try:
        log = EventLog.from_pages(read_page(f) for f in page_files(args.events))
        if args.next_page:
            cursor = next_page(log, night)
            print(f"before_id: {cursor}" if cursor else f"enough: the night of {night} is here")
            return 0
        record = night_record(log, night, args.merged, args.prs)
    except NotMeasured as e:
        for path in (args.json, args.comment):  # never leave an older night's file to post
            if path:
                with contextlib.suppress(FileNotFoundError):
                    path.unlink()
        print(f"Token use of the night of {night}: not measured. Reason: {e}.")
        return 1
    prev = None
    if args.previous:
        text = args.previous.read_text(encoding="utf-8")
        prev = load_previous(text, parse_time(record["since"]))
    _write(args, record, render(record, prev))
    return 0


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    ap.add_argument("--since", type=parse_time, help="UTC ISO time; default: the latest cycle")
    ap.add_argument("--until", type=parse_time, help="UTC ISO time; default: the last message")
    ap.add_argument("--projects-dir", type=Path, default=Path.home() / ".claude" / "projects")
    ap.add_argument("--merged", type=int, help="PRs the cycle merged into dev")
    ap.add_argument("--prs", type=int, help="PRs the cycle worked on (built, reviewed, fixed)")
    ap.add_argument("--previous", type=Path, help="last night's record, comment or comment list")
    ap.add_argument("--json", type=Path, help="write tonight's JSON record here")
    ap.add_argument("--comment", type=Path, help="write the issue comment (markdown + JSON) here")
    ap.add_argument(
        "--session-transcript",
        type=Path,
        help="one session's record instead of a cycle's: its main transcript (<session>.jsonl)",
    )
    ap.add_argument(
        "--events",
        type=Path,
        nargs="+",
        help="count a night from saved list_events pages: files, or folders of them",
    )
    ap.add_argument(
        "--night",
        type=date.fromisoformat,
        help="with --events: the UTC date the night started on; default: the night before",
    )
    ap.add_argument(
        "--next-page",
        action="store_true",
        help="with --events: print the before_id of the next page to read, or 'enough'",
    )
    args = ap.parse_args(argv)

    if args.events:
        if args.session_transcript or args.since or args.until:
            ap.error("--events counts one night: choose it with --night")
        return _main_events(args, now or datetime.now(UTC))
    if args.night or args.next_page:
        ap.error("--night and --next-page go with --events")
    if args.session_transcript:
        if args.since or args.until or args.previous or args.merged or args.prs:
            ap.error("--session-transcript counts the whole session: no window, PRs or --previous")
        transcript: Path = args.session_transcript
        record = session_record(read_session(transcript), transcript.stem)
        _write(args, record, render_session(record))
        return 0

    transcripts = read_transcripts(args.projects_dir)
    since, until = default_window(transcripts)
    since, until = args.since or since, args.until or until
    record = summarize(transcripts.messages, since, until, args.merged, args.prs)
    prev = None
    if args.previous:
        prev = load_previous(args.previous.read_text(encoding="utf-8"), since)
    _write(args, record, render(record, prev))
    return 0


def _write(args: argparse.Namespace, record: dict[str, Any], markdown: str) -> None:
    """Write the files asked for, and the markdown to stdout."""
    if args.json:
        args.json.write_text(json.dumps(record, indent=1) + "\n", encoding="utf-8")
    if args.comment:
        args.comment.write_text(comment_body(markdown, record), encoding="utf-8")
    sys.stdout.write(markdown)


if __name__ == "__main__":
    raise SystemExit(main())
