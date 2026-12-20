"""Agent tokens: Claude Code's token use per UTC day (#381, dashboard "1. Agent tokens").

Every definition here is written in plain words in ``docs/PROJECT_METRICS.md`` ("Agent
tokens"); a change to a rule changes that page in the same PR.

The numbers come from **usage records**: JSON blocks that ``scripts/night_usage.py`` writes
and that are posted as comments on the records issue (#344). Two kinds:

- a **nightly** record (``kind: night_usage``): one agent cycle, posted by the cycle's
  step 7 (``.claude/commands/agent-cycle.md``);
- an **interactive** record (``kind: session_usage``): one other Claude Code session.

A record holds, per agent role and model, the messages, token counts and list-price cost.
This module reads only those numbers, the role and model names, the times and the session
labels; anything else in a comment is ignored. A record is counted on the UTC day its
session or cycle **started**, once, however often it was posted.

Stored per day, session kind, role and model: counts and sums only.
"""

import json
import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, time
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeFloat,
    NonNegativeInt,
    ValidationError,
)

from baby_sleep.project_metrics.github import GitHubClient
from baby_sleep.project_metrics.schema import MAX_LABEL_LENGTH, label_value_problem

SessionKind = Literal["nightly", "interactive"]

# The issue whose comments are the usage records (agent-cycle.md, step 7).
RECORDS_ISSUE = 344
# The ``kind`` of a record, as scripts/night_usage.py writes it (RECORD_KIND and
# SESSION_RECORD_KIND there; a test checks the two files agree).
KIND_OF_RECORD: dict[str, SessionKind] = {
    "night_usage": "nightly",
    "session_usage": "interactive",
}
# Only records posted by people with a role in the repository count: the repository is
# public, so anyone could otherwise post a made-up record (the same rule as the review
# rounds of code_changes.py). GitHub's ``author_association`` of the comment says it.
COUNTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})
# What a role or model that can't be stored as a label is counted under.
OTHER_LABEL = "other"

# A record is the last fenced ``json`` block of its comment (night_usage.comment_body).
_FENCED_JSON = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)
# The date some model ids end with ("claude-sonnet-4-5-20250929"). It is dropped, so two
# releases of one model are one line on the chart, and a label never holds a long number.
_MODEL_DATE = re.compile(r"-\d{8}$")


class _RecordModel(BaseModel):
    """A record holds more fields than these (efforts, notes); the rest is ignored."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class UsageRow(_RecordModel):
    """One role and model of a record: its message and token counts and list-price cost."""

    role: Annotated[str, Field(min_length=1, max_length=200)]
    model: Annotated[str, Field(min_length=1, max_length=200)]
    messages: NonNegativeInt
    input: NonNegativeInt
    cache_read: NonNegativeInt
    cache_write: NonNegativeInt
    output: NonNegativeInt
    thinking: NonNegativeInt = 0
    cost_usd: NonNegativeFloat


class UsageRecord(_RecordModel):
    """One usage record. ``session`` (interactive) and ``sessions`` (nightly) are labels
    of session ids (``night_usage.session_label``), used only to count a session once."""

    kind: Literal["night_usage", "session_usage"]
    since: AwareDatetime
    until: AwareDatetime
    rows: list[UsageRow]
    session: str | None = None
    sessions: list[str] = []

    @property
    def session_kind(self) -> SessionKind:
        return KIND_OF_RECORD[self.kind]

    @property
    def day(self) -> date:
        """The UTC day the session or cycle started: where all of it is counted."""
        return self.since.astimezone(UTC).date()

    @property
    def key(self) -> tuple[SessionKind, str] | None:
        """What says two records are the same session or cycle; None if it can't be told.

        An interactive record is its session; a cycle is its start time (the same session
        runs a cycle every night). An interactive record without a session label can't be
        told from a repeat, so it isn't counted.
        """
        if self.kind == "night_usage":
            return "nightly", self.since.astimezone(UTC).isoformat()
        return ("interactive", self.session) if self.session else None


def record_from_comment(body: str | None) -> UsageRecord | None:
    """The usage record in a comment (its last fenced json block that is one), or None.

    A comment that isn't a record, or whose record is malformed (broken JSON, a missing or
    negative count, a time without a zone), gives None: it is skipped, never an error.
    """
    for block in reversed(_FENCED_JSON.findall(body or "")):
        try:
            data: Any = json.loads(block)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict) or data.get("kind") not in KIND_OF_RECORD:
            continue
        try:
            return UsageRecord.model_validate(data)
        except ValidationError:
            return None
    return None


def counted_records(records: Iterable[UsageRecord]) -> list[UsageRecord]:
    """Each session or cycle once: the records to count, from all that were posted.

    - The same session or cycle posted more than once (a session that was resumed and
      ended again, a script run twice) is counted once: the record that ends last wins,
      and of two that end together, the one posted last.
    - A session that ran a nightly cycle is already in the cycle's record, so that
      session's own record is left out (the cycle's record names its sessions).
    """
    latest: dict[tuple[SessionKind, str], UsageRecord] = {}
    for record in records:  # oldest comment first
        key = record.key
        if key is None or record.until < record.since:
            continue
        if key not in latest or record.until >= latest[key].until:
            latest[key] = record
    in_a_cycle = {s for r in latest.values() if r.kind == "night_usage" for s in r.sessions}
    return [
        r for r in latest.values() if not (r.kind == "session_usage" and r.session in in_a_cycle)
    ]


def label(value: str) -> str:
    """``value`` as a label that may be stored, or ``other``.

    Roles and models come from the records, so they are held to the rule for stored labels
    (``schema.label_value_problem``, at most 40 characters): an agent role or a model id
    passes; anything that could be an email, an id or free text is counted under ``other``.
    """
    value = value.strip()
    if len(value) > MAX_LABEL_LENGTH or label_value_problem(value):
        return OTHER_LABEL
    return value


def model_label(model: str) -> str:
    """A model id as a label, without the release date some ids end with."""
    return label(_MODEL_DATE.sub("", model.strip()))


class AgentTokensRow(BaseModel):
    """One row of ``metrics.agent_tokens``: one day, session kind, role and model."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    day: date
    session_kind: SessionKind
    role: str
    model: str
    messages: NonNegativeInt
    input_tokens: NonNegativeInt
    cache_read_tokens: NonNegativeInt
    cache_write_tokens: NonNegativeInt
    output_tokens: NonNegativeInt
    thinking_tokens: NonNegativeInt  # part of output_tokens, shown on its own
    total_tokens: NonNegativeInt  # input + cache read + cache write + output
    list_cost_usd: NonNegativeFloat


_SUMMED = ("messages", "input", "cache_read", "cache_write", "output", "thinking")


def aggregate(records: Iterable[UsageRecord]) -> list[AgentTokensRow]:
    """Sum the records into rows per (day, session kind, role, model), in that order."""
    sums: dict[tuple[date, SessionKind, str, str], dict[str, float]] = defaultdict(
        lambda: defaultdict(float)
    )
    for record in records:
        for row in record.rows:
            totals = sums[
                (record.day, record.session_kind, label(row.role), model_label(row.model))
            ]
            for field in _SUMMED:
                totals[field] += getattr(row, field)
            totals["cost"] += row.cost_usd
    return [
        AgentTokensRow(
            day=day,
            session_kind=kind,
            role=role,
            model=model,
            messages=int(t["messages"]),
            input_tokens=int(t["input"]),
            cache_read_tokens=int(t["cache_read"]),
            cache_write_tokens=int(t["cache_write"]),
            output_tokens=int(t["output"]),
            thinking_tokens=int(t["thinking"]),
            # Counted here, from its parts, so the definition is in one place.
            total_tokens=int(t["input"] + t["cache_read"] + t["cache_write"] + t["output"]),
            list_cost_usd=round(t["cost"], 6),
        )
        for (day, kind, role, model), t in sorted(sums.items())
    ]


class AgentTokensSource:
    """The collector's source for ``metrics.agent_tokens``: the usage records on GitHub."""

    name = "agent tokens"
    table = "agent_tokens"
    row_model = AgentTokensRow

    def __init__(self, github: GitHubClient, issues: Sequence[int] = (RECORDS_ISSUE,)) -> None:
        self.github = github
        self.issues = issues

    def rows(self, first_day: date, last_day: date) -> list[AgentTokensRow]:
        """Rows for the sessions and cycles that started from ``first_day`` to ``last_day``.

        Only comments written or edited since ``first_day`` are asked for: a record is
        posted when its session ends, so after it started.
        """
        since = datetime.combine(first_day, time.min, tzinfo=UTC)
        records = []
        for issue in self.issues:
            for comment in self.github.comments(issue, since=since):
                if comment.author_association not in COUNTED_AUTHORS:
                    continue
                record = record_from_comment(comment.body)
                if record is not None:
                    records.append(record)
        return aggregate(r for r in counted_records(records) if first_day <= r.day <= last_day)
