"""Tokens per task: which issue each agent's tokens were for (#510, dashboard "1. Agent tokens").

Defined in plain words in ``docs/PROJECT_METRICS.md`` ("Tokens per task"). A **task** is a
GitHub issue. Each period record on the records issue (#344) lists what every agent sent
(``runs``: input and cache tokens, exact) and the number in the agent's label, an issue's or a
PR's. A PR counts for the issue it closes. GitHub is asked once per number: what was linked to
a task is stored, and read from the table in the next runs. What can't be linked is stored as
such, never guessed, and asked for again while its day is recomputed.

Stored per day, session kind, number, role and model: a count of tokens, never a title.
"""

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import Annotated, Any, Literal

import psycopg
from pydantic import BaseModel, ConfigDict, Field, PositiveInt, TypeAdapter, ValidationError

from baby_sleep.project_metrics.agent_tokens import (
    RECORDS_ISSUE,
    Count,
    SessionKind,
    UsageRecord,
    counted_comments,
    counted_records,
    label,
    model_label,
    record_json,
    utc_day,
)
from baby_sleep.project_metrics.code_changes import closed_issues
from baby_sleep.project_metrics.github import GitHubClient

# The kinds of task, or why the tokens belong to none:
# - several or no numbers in the agent's label, or a PR that closes several issues;
# - a number that leads to no issue: a PR that closes none, or nothing in this repository;
# - the main session's own tokens;
# - tokens the record gives to no agent: calls the log doesn't say who made, or a day with
#   too many agents to list.
TaskKind = Literal[
    "feature", "bug", "chore", "analysis", "no-single-task", "not-linked", "main-session",
    "agent-not-known",
]  # fmt: skip
MAIN_ROLE = "orchestrator"
NO_NUMBER = 0  # ``github_number`` of tokens whose label names no single number


class Run(BaseModel):
    """What one agent sent on one model; ``task`` is the number in its label, if just one."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    session_kind: SessionKind
    role: Annotated[str, Field(min_length=1, max_length=200)]
    model: Annotated[str, Field(min_length=1, max_length=200)]
    task: Annotated[int, Field(ge=1, lt=10**6)] | None = None
    input: Count
    cache_read: Count
    cache_write: Count


_RUNS = TypeAdapter(list[Run])


class TaskRecord(UsageRecord):
    """A usage record with its ``runs``, which are looked at apart: odd ones cost only
    themselves, not the record."""

    runs: Any = None


@dataclass(frozen=True)
class Link:
    """What a number leads to: a task and its kind, or no task and why."""

    kind: TaskKind
    task: int | None = None


class TaskTokensRow(BaseModel):
    """One row of ``metrics.task_tokens``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    day: date
    session_kind: SessionKind
    github_number: int  # the issue or PR in the agent's label; 0: none, or several
    task_number: PositiveInt | None  # the issue it was work on
    task_kind: TaskKind
    role: str
    model: str
    sent_tokens: PositiveInt  # input + cache read + cache write; no output


# session kind, role, model, number in the label (0: none), main session or agent not known
_Key = tuple[SessionKind, str, str, int, TaskKind | None]


def _sent(part: Any) -> int:
    return int(part.input + part.cache_read + part.cache_write)


def tokens_by_number(record: TaskRecord) -> dict[_Key, int]:
    """The record's input and cache tokens per role, model and number in the agent's label.

    What the record gives to a role beyond its agents' runs is the main session's own, or an
    unknown agent's, so everything adds up to the record's own input and cache tokens. Runs
    that are malformed, or add up to more than their role, are not used at all.
    """
    left: dict[tuple[SessionKind, str, str], int] = defaultdict(int)
    for row in record.rows:
        left[row.session_kind, row.role, row.model] += _sent(row)
    whole = dict(left)
    sent: dict[_Key, int] = defaultdict(int)
    try:
        runs = _RUNS.validate_python(record.runs)
    except (ValidationError, RecursionError):
        runs = []
    for run in runs:
        sent[run.session_kind, run.role, run.model, run.task or NO_NUMBER, None] += _sent(run)
        left[run.session_kind, run.role, run.model] -= _sent(run)
    if any(n < 0 for n in left.values()):
        left, sent = defaultdict(int, whole), defaultdict(int)
    for (kind, role, model), n in left.items():
        why: TaskKind = "main-session" if role == MAIN_ROLE else "agent-not-known"
        sent[kind, role, model, NO_NUMBER, why] += n
    return {key: n for key, n in sent.items() if n}


class TaskTokensSource:
    """The collector's source for ``metrics.task_tokens``: the usage records' runs."""

    name = "tokens per task"
    table = "task_tokens"
    row_model = TaskTokensRow

    def __init__(self, github: GitHubClient) -> None:
        self.github = github
        self._links: dict[int, Link] = {NO_NUMBER: Link("no-single-task")}

    def read_stored(self, conn: psycopg.Connection) -> None:
        """Take over the links to a task that earlier runs stored, so each stays as it is and
        GitHub isn't asked again."""
        stored = conn.execute(
            "SELECT DISTINCT ON (github_number) github_number, task_kind, task_number "
            "FROM metrics.task_tokens WHERE task_number IS NOT NULL ORDER BY github_number, day"
        )
        self._links |= {number: Link(kind, task) for number, kind, task in stored.fetchall()}

    def rows(self, first_day: date, last_day: date) -> list[TaskTokensRow]:
        """Rows for the days from ``first_day`` to ``last_day`` (today)."""
        records = []
        for body in counted_comments(self.github, (RECORDS_ISSUE,), first_day):
            try:
                record = TaskRecord.model_validate(record_json(body))
            except (ValueError, RecursionError):
                continue
            if record.is_period and utc_day(record.until) <= last_day:
                records.append(record)
        return self._aggregate(r for r in counted_records(records) if r.day >= first_day)

    def _aggregate(self, records: Iterable[TaskRecord]) -> list[TaskTokensRow]:
        sums: dict[tuple[date, SessionKind, int, TaskKind, str, str], int] = defaultdict(int)
        for record in records:
            for (session, role, model, number, why), n in tokens_by_number(record).items():
                kind = why or self._link(number).kind
                key = (record.day, session, number, kind, label(role), model_label(model))
                sums[key] += n
        return [
            TaskTokensRow(
                day=day,
                session_kind=session,
                github_number=number,
                task_number=self._links[number].task,
                task_kind=kind,
                role=role,
                model=model,
                sent_tokens=n,
            )
            for (day, session, number, kind, role, model), n in sorted(sums.items())
        ]

    def _link(self, number: int) -> Link:
        """What ``number`` leads to; GitHub is asked once per number and run."""
        if number not in self._links:
            self._links[number] = self._ask(number)
        return self._links[number]

    def _ask(self, number: int) -> Link:
        """GitHub's answer for an issue also says whether the number is a PR, so the label's
        own words ("Review PR #490") aren't needed for it."""
        found = self.github.issue(number)
        if found is None:
            return Link("not-linked")
        if not found.is_pull:
            return Link(found.kind, number)
        closed = closed_issues(found.body)
        if len(closed) > 1:
            return Link("no-single-task")
        if not closed or (issue := self.github.issue(closed[0])) is None or issue.is_pull:
            return Link("not-linked")
        return Link(issue.kind, closed[0])
