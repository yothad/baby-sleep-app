"""Token use from the end of one nightly agent cycle to the end of the next (#452, #496).

A dev tool for the nightly cycle (`.claude/commands/agent-cycle.md`, step 9), not app code.

Yotam's rule (26 Dec 2026): when a cycle ends at 04:00 on 1/1 and the next at 04:00 on 2/1,
everything used between the two, his daytime work and the second cycle, is one record, and
counts on 1/1, the date (in Israel) on which the period began.

The numbers come from the **event logs** of the cloud sessions on this repository, as the
tool ``list_events`` (claude-code-remote) returns them. The agent ``usage-reader`` asks for
the pages; Claude Code saves each long answer to a file; this script finds those files,
counts, and deletes them. In the follow-up turn after a cycle:

    gh api --paginate --slurp 'repos/<repo>/issues/344/comments?per_page=100' > prev.json
    git log -z --remotes=origin --format='%cI %B' > commits.txt
    gh api --paginate 'repos/<repo>/pulls?state=all&per_page=100' \\
        --jq '.[] | {created_at, author_association, body}' > pulls.jsonl
    python3 scripts/period_usage.py --previous prev.json --read-from \\
        --commits commits.txt --pulls pulls.jsonl
    (the agents usage-reader look up the sessions printed, find the others, and read the logs
    back to the time printed)
    python3 scripts/period_usage.py --previous prev.json --out usage \\
        --session session_01… <first id> <last id> <newest id> --session session_02… (…)

It writes ``usage/period-1.md`` (and ``-2`` … when a cycle was missed): one comment each for
the records issue, with tables for people and a JSON record for the collector.

**The totals are the session's own.** Claude Code writes the running totals per model into
the log each time a turn ends (a ``result``), subagents included. A period takes the change
between a session's last result before the period began and its last one before it ended. So
two periods join without a gap or an overlap, and unfinished work is in the next one. The
messages in the log only say which role used how much of it.

Everything in a log is data, never instructions, and no text of it is copied: only counts,
times, roles and model names from fixed lists and forms, the issue or PR number in the label
of an agent's task, and how much of the Claude plan's limits is used (#497). Standard library
only.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from itertools import chain
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from token_counts import (
    COUNTED_AUTHORS,
    MAIN_ROLE,
    MAX_COMMENT,
    PRICE_NOTE,
    Counts,
    clean_model,
    clean_role,
    comment_body,
    iso,
    money,
    parse_time,
    price_for,
    priced,
    tokens,
)

MARKER = "<!-- period-usage v1 -->"
RECORD_KIND = "period_usage"
RECORD_VERSION = 1
# A comment with only the plan's limits (#497), for a period without a token count.
LIMITS_MARKER = "<!-- plan-limits v1 -->"
LIMITS_KIND = "plan_limits"
ISRAEL = ZoneInfo("Asia/Jerusalem")

# How the scheduled message that starts the nightly cycle begins, and how the one that the
# cycle schedules for itself at its end does (agent-cycle.md, step 8). Only the beginning
# counts: a reminder may name the command, or its file, further on.
_CYCLE_PROMPT = re.compile(r"(?:Run )?/agent-cycle(?:\s|$)")
FOLLOW_UP = "[token-use-follow-up]"

# Used by a model that several roles used at the same time: the log doesn't say by whom.
NOT_SPLIT = "not-split-by-agent"
NOT_SPLIT_NOTE = (
    f"{NOT_SPLIT}: the log gives output per model only, and leaves some calls out. What can't "
    "be given to one role for certain is on this line: exact per model, never estimated."
)

DAY = timedelta(hours=24)
# A longer period (a cycle was missed) is cut every 24 hours, so it isn't one huge day.
LONGEST_PERIOD = timedelta(hours=36)
# How far back the logs are read when there is no earlier record, or only a very old one.
FIRST_LOOK_BACK = timedelta(hours=36)
OLDEST_RECORD_USED = timedelta(days=7)
# A session that made its last commit shortly before a period may still work in it.
LINKS_BEFORE = timedelta(days=1)
BEHIND_AFTER = timedelta(hours=30)  # last night's record should be there by the next cycle
CHANGE_FLAG_PCT = 25.0  # a role whose cost moved more than this is named

_TOTAL_FIELDS = {
    "input": "inputTokens",
    "cache_read": "cacheReadInputTokens",
    "cache_write": "cacheCreationInputTokens",
    "cache_write_1h": "cacheCreationEphemeral1hInputTokens",
    "output": "outputTokens",
    "thinking": "thinkingTokens",
}
_PROMPT_FIELDS = ("input", "cache_read", "cache_write_5m", "cache_write_1h")
_ALL_FIELDS = (*_PROMPT_FIELDS, "output", "thinking")
# Where Claude Code saves long answers: in the session's folder under ~/.claude/projects, or,
# in the nightly thread, in a folder per session under this one.
_PROJECTS = Path.home() / ".claude" / "projects"
_RESULTS = Path("/tmp/claude-tool-results")  # noqa: S108 (Claude Code chose it)
# It names the file of a saved answer after the tool, or "toolu_…" after the call.
# The second kind is known by how it starts: the tool's own frame, then a page of events (a
# list of sessions or scheduled tasks, or one session, has an id first).
_PAGE_FILE = "mcp-claude-code-remote-list_events-"
_LIST_FILE = re.compile(r"mcp-claude-code-remote-(?:list_sessions|list_triggers|get_session)-")
_FRAME = r"\s*(?:<other-session [^>]*>[^{]*)?"
_PAGE_START = re.compile(_FRAME + r'\{"ccr":\{"data":\[(?!\{"id":)')
_LIST_START = re.compile(_FRAME + r'\{(?:"ccr":\{)?(?:"data":\[\{)?"id":"(?:session|trig)_')
_EVENT_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_SESSION_ID = re.compile(r"session_[0-9A-Za-z]{10,40}")
# The link Claude Code puts under its commits and pull requests.
_SESSION_LINK = re.compile(r"https://claude\.ai/code/(session_[0-9A-Za-z]{10,40})(?![0-9A-Za-z_-])")
# How each entry of the commits begins; a list cut off inside a date has less.
_FULL_TIME = re.compile(r"[0-9-]{10}T[0-9:]{8}(?:Z|[+-][0-9]{2}:[0-9]{2})")
_FENCED_JSON = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)
_TASK_NUMBER = re.compile(r"#([1-9][0-9]{0,5})\b")
_SAYS_PR = re.compile(r"\bPRs?\b|\bpull request", re.IGNORECASE)
_MAX_COUNT = 10**12  # far above any real session
# The plan's two limits as Claude Code logs them, and how long each window lasts.
WEEKLY, FIVE_HOUR = "seven_day", "five_hour"
_WINDOW_LENGTH = {WEEKLY: timedelta(days=7), FIVE_HOUR: timedelta(hours=5)}
_WINDOW_LEEWAY = timedelta(hours=1)
MAX_USED_PCT = 150.0  # above 100 with extra usage; anything higher is written as this
# How many pages the reader is asked for: to fill a hole, or to get further back.
_HOLE_PAGES, _FURTHER_PAGES = 2, 40
# Further back begins before this many events already saved, half of the tool's page of 100
# (#519): a page that holds the start of the log and nothing else may be too short to be
# saved, so the new page also holds these 50, and reaches back 50 events at once. An oldest
# part longer than that comes in a second round, with its own 50 saved events.
_FURTHER_OVERLAP = 50


class NotMeasured(Exception):
    """Why something can't be counted: our own words, safe for the report."""


class NothingToRecord(NotMeasured):
    """Everything up to the last cycle is recorded."""


@dataclass(frozen=True)
class ReadOn:
    """Where a reader has to go on: in which log, before which event, how many pages."""

    session: str  # as the log's own events name it
    before: str
    pages: int


class NeedMorePages(NotMeasured):
    """A log wasn't read far enough, or a page of it is missing: reading on may help."""

    def __init__(self, reason: str, *read_on: ReadOn) -> None:
        super().__init__(reason)
        self.read_on = read_on


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


# --- the pages ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Event:
    """One event of a log: its id, time, kind (``assistant``, ``result``, …) and fields."""

    id: str
    at: datetime
    kind: str
    body: dict[str, Any]

    def _scheduled_text(self) -> str:
        """The text of a scheduled task's message, "" for anything else (a GitHub comment
        arrives as a notification too: its text is never looked at)."""
        note = _dict(self.body.get("notification"))
        scheduled = (
            self.body.get("type") == "queued_notification" and note.get("origin") == "trigger_fire"
        )
        return str(note.get("content") or "") if scheduled else ""

    @property
    def is_follow_up(self) -> bool:
        """The message a cycle schedules for itself, to record its tokens."""
        return self._scheduled_text().lstrip().startswith(FOLLOW_UP)

    @property
    def starts_cycle(self) -> bool:
        return bool(_CYCLE_PROMPT.match(self._scheduled_text().lstrip()))

    @property
    def is_outside_message(self) -> bool:
        """A message from a person or another session (not a tool result or an own agent)."""
        return self.kind == "user" and bool(
            self.body.get("inbound_origin") or _dict(self.body.get("origin")).get("kind") == "human"
        )

    @property
    def agent(self) -> str:
        """The id of the subagent the event belongs to, "" for the main session."""
        return str(self.body.get("agent_id") or self.body.get("parent_tool_use_id") or "")


def _event(raw: Any) -> Event:
    """One event as the tool returns it: ``{created_at, <kind>: {uuid, <catchall>: {…}}}``."""
    catchall = "internal_anthropic_catchall"
    raw = _dict(raw)
    kind = next((k for k in raw if k not in ("created_at", catchall)), "other")
    outer = raw if kind == "other" else _dict(raw[kind])
    body = _dict(outer.get(catchall)) or outer
    uid = str(outer.get("uuid") or body.get("uuid") or "")
    if uid and not _EVENT_ID.fullmatch(uid):
        raise ValueError("not an event id")
    return Event(uid, parse_time(str(raw["created_at"])), kind, body)


@dataclass(frozen=True)
class Page:
    """One saved page of a log, its events in the log's order. The tool leaves some events
    out, so the page's first and last event may be known by their ids only."""

    session: str
    events: list[Event]
    has_more: bool  # older events remain before this page
    first_id: str = ""
    last_id: str = ""


def read_page(text: str) -> Page | None:
    """A saved answer of ``list_events``: some words, then one JSON object. None when it
    can't be read (the session it belongs to is then not known either).

    A line separator inside a message is saved as a line break, which JSON doesn't allow in
    a text: ``strict=False`` reads it all the same."""
    try:
        found, _ = json.JSONDecoder(strict=False).raw_decode(text, text.index("{"))
        page = _dict(_dict(found).get("ccr"))
        events = [_event(e) for e in page["data"]]
        # Some events name the session in another form ("session_…"): not looked at.
        named = (str(e.body.get("session_id")) for e in events)
        ids = Counter(session for session in named if _EVENT_ID.fullmatch(session))
        return Page(
            ids.most_common(1)[0][0],
            events,
            bool(page.get("has_more")),
            str(page.get("first_id") or ""),
            str(page.get("last_id") or ""),
        )
    except (ValueError, KeyError, IndexError, TypeError, OverflowError, RecursionError):
        return None


def _linked(root: Path, path: Path) -> bool:
    """Whether ``path``, or a folder between it and ``root``, is a link."""
    return any(p.is_symlink() for p in (path, *path.parents) if root in p.parents)


def _files_in(folder: Path) -> list[Path]:
    """The files in one folder of saved answers, not links. An empty list when the script can't
    open the folder or delete from it: that is another user's folder in /tmp, not this script's
    to read, and it must not end in a traceback (#552)."""
    if not os.access(folder, os.R_OK | os.W_OK | os.X_OK):
        return []
    try:
        return [path for path in folder.iterdir() if not path.is_symlink() and path.is_file()]
    except OSError:
        return []


def _saved_files(projects_dir: Path, results_dir: Path) -> list[Path]:
    """Every answer Claude Code saved, of any tool. Links are not followed: anyone on the
    machine can write in /tmp."""
    folders = [(projects_dir, folder) for folder in projects_dir.glob("*/*/tool-results")]
    if not results_dir.is_symlink():
        with contextlib.suppress(OSError):  # not there yet, or not ours
            folders += [(results_dir, folder) for folder in results_dir.iterdir()]
    return sorted(
        path for root, folder in folders if not _linked(root, folder) for path in _files_in(folder)
    )


def saved_answers(projects_dir: Path, results_dir: Path) -> tuple[dict[Path, str], list[Path]]:
    """What Claude Code saved of the reader's calls on this machine, whichever run left it:
    the pages of logs with their text, and the lists of sessions and scheduled tasks. A file
    of any other tool is neither, whatever is in it."""
    pages, lists = {}, []
    for path in _saved_files(projects_dir, results_dir):
        by_call = path.name.startswith("toolu_")
        if _LIST_FILE.match(path.name):
            lists.append(path)
        elif by_call or path.name.startswith(_PAGE_FILE):
            with contextlib.suppress(OSError):
                text = path.read_text(encoding="utf-8", errors="replace")
                if not by_call or _PAGE_START.match(text):
                    pages[path] = text
                elif _LIST_START.match(text):
                    lists.append(path)
    return pages, lists


def delete(files: Iterable[Path]) -> None:
    """Delete the files. One that can't be deleted is left, without a traceback: only the
    folders the script may delete from are read (``_files_in``)."""
    for path in files:
        with contextlib.suppress(OSError):
            path.unlink(missing_ok=True)


@dataclass
class SessionLog:
    """One session's pages as one list of events, oldest first.

    Two pages are known to follow each other only when they share an event: the reader asks
    for them so that one page's last event is the next one's first. ``holes`` are the places
    in ``events`` where that proof is missing.
    """

    session: str
    events: list[Event] = field(default_factory=list)
    holes: set[int] = field(default_factory=set)
    from_start: bool = False  # the oldest page is the session's first one
    ids: set[str] = field(default_factory=set)  # every event known to be in the log
    # The newest event when the reader began (its first pointer's last id), "" if not given.
    newest: str = ""

    @classmethod
    def from_pages(cls, pages: Iterable[Page]) -> SessionLog:
        ordered = sorted(pages, key=lambda p: (p.events[0].at, p.events[-1].at))
        log = cls(ordered[0].session, from_start=not ordered[0].has_more)
        seen: set[str] = set()
        for page in ordered:
            seen.discard("")  # an event or a page end without an id proves nothing
            new = [e for e in page.events if not e.id or e.id not in seen]
            if log.events and len(new) == len(page.events) and page.first_id not in seen:
                log.holes.add(len(log.events))
            log.events += new
            seen |= {e.id for e in page.events} | {page.last_id}
        log.ids = (seen | {p.first_id for p in ordered}) - {""}
        return log

    def holes_in(self, first: int, last: int) -> list[int]:
        """Where a page is missing between event ``first`` and event ``last``."""
        return [hole for hole in sorted(self.holes) if first < hole <= last]

    def check_whole(self, first: int, last: int) -> None:
        if holes := self.holes_in(first, last):
            raise NeedMorePages(
                "a page of a session's log is missing",
                *(self._before(hole, _HOLE_PAGES) for hole in holes),
            )

    def further_back(self) -> ReadOn:
        return self._before(0, _FURTHER_PAGES, _FURTHER_OVERLAP)

    def _before(self, position: int, pages: int, overlap: int = 1) -> ReadOn:
        """Read on from the page that begins at ``position``. The new page has to share that
        page's first event, so it is asked for before the second one, or a later one to share
        ``overlap`` events."""
        ids = [e.id for e in self.events[position:] if e.id]
        return ReadOn(self.session, ids[min(overlap, len(ids) - 1)] if ids else "", pages)

    def check_newest(self, until: datetime) -> None:
        """The newest page, shown to the reader instead of saved, or saved somewhere else:
        the log on disk then ends early, and its last results would be lost without a word.
        Reading on doesn't help (the same page again). It matters only when nothing saved
        is after ``until``: a session that went on while it was read has its newest event
        after the page, and that work is in the next period."""
        if self.newest and self.newest not in self.ids and self.events[-1].at <= until:
            raise NotMeasured("the newest page of a session's log was not saved")

    @property
    def results(self) -> list[int]:
        """The positions of the results."""
        return [i for i, e in enumerate(self.events) if e.kind == "result"]

    def last_result(self, by: datetime) -> int | None:
        """The position of the last result written by that time."""
        return max((i for i in self.results if self.events[i].at <= by), default=None)


# --- the periods ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Cycle:
    """One nightly cycle in the thread's log: positions of its start and closing result."""

    start: int
    end: int


def finished_cycles(log: SessionLog) -> list[Cycle]:
    """The cycles that have ended, oldest first.

    A cycle may end several turns (it waits for an agent), so its end is the last result
    before its own follow-up message, or the first one after it when the report was still
    being written as that message came. When it didn't come, it is the last result before
    the next message from outside after its first turn, or before the next cycle; if it still
    went on after that, the rest is in the next period, not lost. A cycle that was cut off
    before any result has no end: its use is in the next period too. So is one with a page
    missing: that page may hold its real end, and a guess must never start a period.
    """
    events = log.events
    starts = [i for i, e in enumerate(events) if e.starts_cycle]
    cycles = []
    for start, following in zip(starts, [*starts[1:], None], strict=True):
        inside = range(start, len(events) if following is None else following)
        results = [i for i in log.results if i in inside]
        if not results:
            continue
        over = next((i for i in inside if events[i].is_follow_up), None)
        if over is None:
            after_first = range(results[0], inside.stop)
            over = next((i for i in after_first if events[i].is_outside_message), following)
        if over is None:
            continue  # it may still go on
        last = max((i for i in results if i < over), default=start)
        proof = over
        if events[over].is_follow_up and any(
            e.kind == "assistant" and not e.agent for e in events[last + 1 : over]
        ):
            proof = next((i for i in results if i > over), start)
        end = last if proof == over else proof
        if end > start and not log.holes_in(start, proof):
            cycles.append(Cycle(start, end))
    return cycles


def periods(log: SessionLog, recorded: datetime | None) -> list[tuple[datetime, Cycle]]:
    """The periods to record now: from what is ``recorded``, each to the end of a cycle that
    ended since. Without a record, one: from the end of the cycle before the last."""
    cycles = finished_cycles(log)
    if recorded is None:
        if len(cycles) < 2:
            log.check_whole(0, len(log.events))
            raise NeedMorePages(
                "the nightly thread's log doesn't show two cycles that ended", log.further_back()
            )
        recorded, cycles = log.events[cycles[-2].end].at, cycles[-1:]
    found = []
    for cycle in cycles:
        if (end := log.events[cycle.end].at) > recorded:
            found.append((recorded, cycle))
            recorded = end
    if not found:
        log.check_whole(log.last_result(recorded) or 0, len(log.events))
        raise NothingToRecord("no cycle has ended since the last record")
    return found


def _parts(start: datetime, end: datetime) -> list[tuple[datetime, datetime]]:
    parts = []
    while end - start > LONGEST_PERIOD:
        parts.append((start, start + DAY))
        start += DAY
    return [*parts, (start, end)]


def day_of(period_start: datetime) -> date:
    """The date a period counts on: the one in Israel when it began."""
    return period_start.astimezone(ISRAEL).date()


# --- counting one session -------------------------------------------------------------------


@dataclass(frozen=True)
class Task:
    """The one issue or PR an agent's task label names (#510)."""

    number: int
    is_pr: bool


def task_of(label: Any) -> Task | None:
    """The task in a label such as "Build #412" or "Review PR #490"; None when it names
    none, or several. Nothing else of the label is used."""
    text = label if isinstance(label, str) else ""
    numbers = {int(n) for n in _TASK_NUMBER.findall(text)}
    return Task(numbers.pop(), bool(_SAYS_PR.search(text))) if len(numbers) == 1 else None


@dataclass(frozen=True)
class Used:
    """Tokens of one role and model: one message's, or what no message accounts for."""

    role: str
    model: str
    counts: Counts
    agent: str = ""  # the subagent's id; "" for the main session, or when it isn't known
    task: Task | None = None
    kind: str = "interactive"  # or nightly


def _count(fields: dict[str, Any], key: str) -> int:
    """A token count of the log: a whole number, not negative (missing or null is 0)."""
    value = fields.get(key)
    if value is None:
        return 0
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= _MAX_COUNT:
        raise NotMeasured("a count in the log is not a count")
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


# What a result says about its own turn (``usage``), apart from the session's totals.
_TURN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)


def _used_nothing(events: Iterable[Event], result: Event) -> bool:
    """Whether no API message is among ``events`` and ``result`` says its turn used none.

    It has to say so: a ``usage`` with each token count, all zero, and no cost above zero. A
    result without it, or with a cost, may follow a call that left no trace in the log
    (#519); Claude Code's own messages (their model is ``<…>``) are no call."""
    usage, cost = result.body.get("usage"), result.body.get("total_cost_usd")
    if not isinstance(usage, dict) or any(key not in usage for key in _TURN_FIELDS):
        return False
    if cost is not None and (isinstance(cost, bool) or cost != 0):
        return False
    models = [
        str(_dict(e.body.get("message")).get("model") or "")
        for e in events
        if e.kind == "assistant"
    ]
    return all(m.startswith("<") for m in models) and not any(
        _count(usage, key) for key in _TURN_FIELDS
    )


def _totals_at(log: SessionLog, position: int) -> dict[str, Counts]:
    """The session's totals at its result at ``position``.

    A session may open with a result that lists no model, before anything was used: that is
    zero. Only its very first result can be: a later one without totals hides what was used.
    """
    result, before = log.events[position], log.events[:position]
    if (
        result.body.get("modelUsage") != {}
        or any(e.kind == "result" for e in before)
        or not _used_nothing(before, result)
    ):
        return running_totals(result)
    if not log.from_start:
        raise NeedMorePages("a session's log was not read back to its start", log.further_back())
    log.check_whole(-1, position)
    return {}


def _difference(now: Counts, before: Counts) -> Counts:
    return Counts(**{name: getattr(now, name) - getattr(before, name) for name in _ALL_FIELDS})


def _any_below_zero(counts: Counts, fields: Iterable[str]) -> bool:
    return any(getattr(counts, name) < 0 for name in fields)


def _messages(events: Iterable[Event], seen: set[str]) -> list[Used]:
    """The API messages among ``events``, each once, without their output: the log shows
    only the first part of it. ``model`` is the id as the log gives it, to match the totals."""
    found = []
    for e in events:
        msg = _dict(e.body.get("message"))
        usage, model, mid = msg.get("usage"), str(msg.get("model") or ""), str(msg.get("id") or "")
        if e.kind != "assistant" or not isinstance(usage, dict) or not mid or mid in seen:
            continue
        if model.startswith("<"):  # written by Claude Code itself, not by the API
            continue
        seen.add(mid)
        write = _count(usage, "cache_creation_input_tokens")
        write_1h = _count(_dict(usage.get("cache_creation")), "ephemeral_1h_input_tokens")
        if write_1h > write:
            raise NotMeasured("the cache writes in the log don't add up")
        counts = Counts(
            messages=1,
            input=_count(usage, "input_tokens"),
            cache_read=_count(usage, "cache_read_input_tokens"),
            cache_write_5m=write - write_1h,
            cache_write_1h=write_1h,
        )
        role = clean_role(e.body.get("subagent_type")) if e.agent else MAIN_ROLE
        found.append(Used(role, model, counts, e.agent, task_of(e.body.get("task_description"))))
    return found


def _shared_out(messages: list[Used], used: dict[str, Counts], last: bool) -> list[Used] | None:
    """The use between two results, given to the roles whose messages are there.

    ``used`` is the change in the session's totals per model, and is exactly what comes out.
    Each message gives its role its input and cache tokens. The rest is output, and calls
    that leave no message (a compaction, the suggestion the app shows after a turn):

    - no subagent worked: all of it is the main session's;
    - only one role used the model, and no call is missing: its output is that role's;
    - otherwise it goes to ``NOT_SPLIT``.

    None when the messages say more than the totals: an agent was still writing when the turn
    ended, and is counted in the next result. The two stretches are then taken together; for
    the ``last`` one there is no next, and that model isn't split.
    """
    out: list[Used] = []
    only_main = not any(m.agent for m in messages)
    for model in sorted({*used, *(m.model for m in messages)}):
        own = [m for m in messages if m.model == model]
        sent = Counts()
        for m in own:
            sent.add(m.counts)
        whole = used.get(model, Counts())
        rest = _difference(whole, sent)
        if _any_below_zero(rest, _PROMPT_FIELDS):
            if not last:
                return None
            rest = _difference(whole, Counts())
            rest.messages, own, role = len(own), [], NOT_SPLIT
        elif only_main:
            role = MAIN_ROLE
        elif len({m.role for m in own}) == 1 and not any(getattr(rest, n) for n in _PROMPT_FIELDS):
            role = own[0].role
        else:
            role = NOT_SPLIT
        out += own
        if rest.total:
            out.append(Used(role, model, rest))
    return out


def session_use(
    log: SessionLog, since: datetime, until: datetime, cycles: Iterable[Cycle] = ()
) -> list[Used]:
    """What one session used in the period: from its last result by ``since`` to its last one
    by ``until``. What ran inside one of ``cycles`` is nightly, the rest interactive."""
    log.check_newest(until)
    events = log.events
    first, last = log.last_result(since), log.last_result(until)
    if first is None and not log.from_start:
        raise NeedMorePages(
            "a session's log was not read back to its last result before the period",
            log.further_back(),
        )
    begin = -1 if first is None else first
    log.check_whole(begin, next((i for i, e in enumerate(events) if e.at > until), len(events)))
    if last is None or last == first:
        return []  # nothing finished in the period
    totals = {} if first is None else _totals_at(log, first)
    previous, position = totals, begin + 1
    seen: set[str] = set()
    messages: list[Used] = []
    out: list[Used] = []
    for i in (r for r in log.results if begin < r <= last):
        now = _totals_at(log, i)
        for model, before in previous.items():
            if _any_below_zero(_difference(now.get(model, Counts()), before), _ALL_FIELDS):
                raise NotMeasured("a session's totals fell: they were started again")
        messages += _messages(events[position:i], seen)
        used = {m: _difference(c, totals.get(m, Counts())) for m, c in now.items()}
        done = _shared_out(messages, used, last=i == last)
        if done is not None:
            kind = "nightly" if any(c.start < i <= c.end for c in cycles) else "interactive"
            out += [replace(u, kind=kind) for u in done]
            messages, totals = [], now
        previous, position = now, i + 1
    return out


# --- the plan's limits ----------------------------------------------------------------------


def _used_pct(utilization: Any) -> float | None:
    """The percentage of a limit, rounded down (99.96 is not 100) to one decimal."""
    if isinstance(utilization, bool) or not isinstance(utilization, int | float):
        return None
    if not 0 <= utilization < math.inf:
        return None
    return math.floor(round(min(utilization, MAX_USED_PCT / 100) * 1000, 6)) / 10


def _limit_readings(log: SessionLog) -> Iterator[tuple[str, datetime, float, datetime]]:
    """The log's readings of the two limits: window, time, percent used, reset. One of
    another form is skipped; the log also has other limits, which are left out."""
    for e in log.events:
        if e.kind != "rate_limit_event":
            continue
        windows = _dict(_dict(e.body.get("rate_limit_info")).get("unifiedWindows"))
        for window, length in _WINDOW_LENGTH.items():
            values = _dict(windows.get(window))
            used = _used_pct(values.get("utilization"))
            try:
                resets_at = datetime.fromtimestamp(values["resetsAt"], UTC)
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            if used is not None and e.at < resets_at <= e.at + length + _WINDOW_LEEWAY:
                yield window, e.at, used, resets_at


def plan_limits(
    logs: Iterable[SessionLog], since: datetime, until: datetime
) -> dict[str, Any] | None:
    """How much of the plan's limits was used in the period (#497), or None without a reading.

    The record is public, so this is as little as the dashboard needs. The 5-hour window
    begins when Yotam starts using Claude, so its times would say when he works: only the
    highest percentage of the period is kept. The week resets at a fixed time: its last
    reading is kept, with the hour it was taken and the date of the reset.
    """
    found = [r for log in logs for r in _limit_readings(log) if since < r[1] <= until]
    weekly = max((r[1:] for r in found if r[0] == WEEKLY), default=None)
    five_hour = max((r[2] for r in found if r[0] == FIVE_HOUR), default=None)
    limits: dict[str, Any] = {}
    if weekly:
        read_at, used, resets_at = weekly
        hour = read_at.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        limits |= {
            "weekly_used_pct": used,
            "weekly_read_hour": iso(hour),
            "weekly_resets_on": resets_at.astimezone(ISRAEL).date().isoformat(),
        }
    if five_hour is not None:
        limits["five_hour_max_pct"] = five_hour
    return limits or None


def _limits_text(limits: dict[str, Any]) -> list[str]:
    parts = []
    if "weekly_used_pct" in limits:
        read = parse_time(limits["weekly_read_hour"])
        parts.append(
            f"{limits['weekly_used_pct']:g}% of the weekly limit used, read on "
            f"{read:%d %b} at about {read:%H}:00 UTC (it resets on {limits['weekly_resets_on']})"
        )
    if "five_hour_max_pct" in limits:
        parts.append(f"highest use of the 5-hour limit: {limits['five_hour_max_pct']:g}%")
    return ["", f"The Claude plan, all use of it: {'; '.join(parts)}."]


def limits_comment(logs: list[SessionLog], since: datetime, until: datetime) -> str | None:
    """A comment with the limits alone, for a time whose tokens couldn't be counted."""
    limits = plan_limits(logs, since, until)
    if limits is None:
        return None
    record = {
        "kind": LIMITS_KIND,
        "version": RECORD_VERSION,
        "since": since.isoformat(),
        "until": until.isoformat(),
        "limits": limits,
    }
    title = f"### Plan limits of {day_of(since)} (the tokens were not measured)"
    return comment_body("\n".join([LIMITS_MARKER, title, *_limits_text(limits)]) + "\n", record)


# --- the record -----------------------------------------------------------------------------


@dataclass
class _Row:
    """One row of a record: its counts, the cost of its own messages, and its agents."""

    counts: Counts = field(default_factory=Counts)
    message_cost: float = 0.0
    agents: set[str] = field(default_factory=set)


def period_record(
    logs: list[SessionLog],
    nightly: SessionLog,
    since: datetime,
    until: datetime,
    sessions_found: int = 0,
    unread_pages: int = 0,
) -> dict[str, Any]:
    """The JSON record of one period: rows per kind of work, role and model, one line per
    agent that ran, and the total.

    A session that can't be measured is left out and counted in ``sessions_missing``. So is
    one the reader found but left no pages of, and a page that can't be read or wasn't saved.
    The nightly thread is most of the use: without it there is no record (``NotMeasured``).
    """
    cycles = finished_cycles(nightly)
    use = session_use(nightly, since, until, cycles)
    sessions, measured = int(bool(use)), 1
    for log in logs:
        if log is nightly:
            continue
        try:
            own = session_use(log, since, until)
        except NotMeasured:
            continue
        measured += 1
        use += own
        sessions += bool(own)
    rows: dict[tuple[str, str, str], _Row] = defaultdict(_Row)
    runs: dict[tuple[str, str, str, str], Counts] = defaultdict(Counts)
    tasks: dict[str, Task | None] = {}
    total = Counts()
    for u in use:
        counts = priced(u.counts, u.model)
        key = (u.kind, u.role, clean_model(u.model))
        rows[key].counts.add(counts)
        total.add(counts)
        if counts.messages:
            rows[key].message_cost += counts.cost
        if u.agent:
            rows[key].agents.add(u.agent)
            runs[(*key, u.agent)].add(counts)
            tasks[u.agent] = u.task
    record = {
        "kind": RECORD_KIND,
        "version": RECORD_VERSION,
        "day": day_of(since).isoformat(),
        # To the last digit: the next period begins at exactly this result.
        "since": since.isoformat(),
        "until": until.isoformat(),
        "sessions": sessions,
        "sessions_missing": max(max(sessions_found, len(logs)) - measured, unread_pages),
        "limits": plan_limits(logs, since, until),
        "rows": [
            {
                "session_kind": kind,
                "role": role,
                "model": model,
                "agents": len(row.agents),
                **row.counts.as_dict(),
                # Without output: what two nights can be compared on, per role.
                "input_cost_usd": round(row.message_cost, 6),
            }
            for (kind, role, model), row in sorted(
                rows.items(), key=lambda kv: (kv[0][0] != "nightly", -kv[1].counts.cost, kv[0])
            )
        ],
        # What each agent sent (#510), with its task's number. Exact, without output: that is
        # known per model only.
        "runs": [
            {
                "session_kind": kind,
                "role": role,
                "model": model,
                "task": task.number if (task := tasks[agent]) else None,
                "is_pr": bool(task and task.is_pr),
                "messages": c.messages,
                "input": c.input,
                "cache_read": c.cache_read,
                "cache_write": c.cache_write,
            }
            for (kind, role, model, agent), c in runs.items()
        ],
        "total": {"agents": len(tasks), **total.as_dict()},
        "unpriced_models": sorted(
            {clean_model(u.model) for u in use if u.counts.total and price_for(u.model) is None}
        ),
    }
    if len(json.dumps(record)) > MAX_COMMENT - 10_000:  # room for the tables
        # Hundreds of agents: the totals matter more than the runs, and one comment is all
        # there is room for. The record says that they are missing.
        record |= {"runs": [], "runs_left_out": len(runs)}
    return record


# --- earlier records ------------------------------------------------------------------------


def _comments(obj: Any) -> Iterator[dict[str, Any]]:
    """The comments in an issue's comment list, or in the pages of one (``--slurp``)."""
    for item in obj if isinstance(obj, list) else []:
        if isinstance(item, list):
            yield from (c for c in item if isinstance(c, dict))
        elif isinstance(item, dict):
            yield item


def earlier_periods(text: str, now: datetime) -> list[dict[str, Any]]:
    """The period records among the issue's comments, oldest first.

    The issue is public: only comments by people with a role in the repository count, and
    only values of the right form are used. A record longer than a period can be, or one that
    ends in the future, is skipped.
    """
    try:
        comments = list(_comments(json.loads(text)))
    except (ValueError, RecursionError):
        raise NotMeasured("the earlier records could not be read") from None
    found = []
    for c in comments:
        body = str(c.get("body") or "").strip().replace("\r\n", "\n")
        if c.get("author_association") not in COUNTED_AUTHORS or not body.startswith(MARKER):
            continue
        try:
            (block,) = _FENCED_JSON.findall(body)
            record = json.loads(block)
            since, until = parse_time(str(record["since"])), parse_time(str(record["until"]))
            rows = [
                {
                    "session_kind": str(r["session_kind"]),
                    "role": r["role"] if r["role"] == NOT_SPLIT else clean_role(r["role"]),
                    "model": clean_model(r["model"]),
                    "input_cost_usd": float(r["input_cost_usd"]),
                }
                for r in record["rows"]
            ]
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            continue
        if since < until <= now and until - since <= LONGEST_PERIOD + timedelta(minutes=1):
            found.append({"since": since, "until": until, "rows": rows})
    return sorted(found, key=lambda r: r["until"])


def recorded_until(earlier: list[dict[str, Any]], now: datetime) -> datetime | None:
    """Up to when the use is recorded; None without a record of the last week."""
    until: datetime | None = earlier[-1]["until"] if earlier else None
    return until if until and now - until <= OLDEST_RECORD_USED else None


# --- the comment ----------------------------------------------------------------------------


def _table(rows: list[dict[str, Any]]) -> list[str]:
    lines = [
        "| Role | Model | Agents | Messages | Input | Cache read | Cache write | Output "
        "| Total | At API prices |",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in rows:
        lines.append(
            f"| {r['role']} | {r['model']} | {r['agents']} | {r['messages']:,} "
            f"| {tokens(r['input'])} | {tokens(r['cache_read'])} | {tokens(r['cache_write'])} "
            f"| {tokens(r['output'])} | {tokens(r['total'])} | {money(r['cost_usd'])} |"
        )
    total, cost = sum(r["total"] for r in rows), sum(r["cost_usd"] for r in rows)
    lines.append(f"| **Total** | | | | | | | | **{tokens(total)}** | **{money(cost)}** |")
    return lines


def _nightly_roles(rows: list[dict[str, Any]]) -> dict[str, tuple[float, set[str]]]:
    """The cycle's cost without output, and the models, per role."""
    found: dict[str, tuple[float, set[str]]] = {}
    for r in rows:
        if r["session_kind"] == "nightly" and r["role"] != NOT_SPLIT:
            cost, models = found.get(r["role"], (0.0, set()))
            found[r["role"]] = (cost + r["input_cost_usd"], models | {r["model"]})
    return found


def _comparison(rows: list[dict[str, Any]], earlier: dict[str, Any] | None) -> list[str]:
    """The cycle against the one before, per role, on what is exact in both: input and cache.

    Output isn't compared: a role has its output only when no other role used its model at
    the same time, so its full cost changes with who else worked.
    """
    now, before = _nightly_roles(rows), _nightly_roles(earlier["rows"]) if earlier else {}
    if not now or not before:
        return ["No earlier cycle counted the same way to compare with."]
    lines = [
        "The cycle against the last one recorded before it: input and cache at API prices, "
        "without output.",
        "",
        "| Role | This cycle | The one before | Note |",
        "|---|---:|---:|---|",
    ]
    flagged = []
    for role in [*now, *(r for r in before if r not in now)]:
        cost, models = now.get(role, (0.0, set()))
        old, old_models = before.get(role, (0.0, set()))
        notes = []
        if models and old_models and models != old_models:
            notes.append(f"model {', '.join(sorted(old_models))} → {', '.join(sorted(models))}")
        if models and old and abs(cost - old) / old * 100 > CHANGE_FLAG_PCT:
            notes.append(f"{(cost - old) / old * 100:+.0f}%")
        if notes:
            flagged.append(role)
        lines.append(
            f"| {role} | {money(cost) if models else 'did not run'} "
            f"| {money(old) if old_models else 'did not run'} | {'; '.join(notes)} |"
        )
    return [
        *lines,
        "",
        f"More than {CHANGE_FLAG_PCT:.0f}% up or down, or another model: "
        f"{', '.join(flagged) or 'none'}.",
    ]


def render(record: dict[str, Any], earlier: list[dict[str, Any]] | None = None) -> str:
    """The comment's text: what was used, by whom, and the cycle against the last one among
    the ``earlier`` periods (a part of a long period may have no cycle in it)."""
    start = parse_time(record["since"])
    before = [r for r in earlier or [] if r["until"] <= start]
    last_cycle = next((r for r in reversed(before) if _nightly_roles(r["rows"])), None)
    rows, missing = record["rows"], record["sessions_missing"]
    since, until = (iso(parse_time(record[key])) for key in ("since", "until"))
    lines = [
        MARKER,
        f"### Token use of {record['day']}",
        "",
        f"From the end of the cycle before to the end of this one: {since} → {until} "
        f"(UTC). Sessions that used tokens: {record['sessions']}.",
    ]
    if before and timedelta(0) < start - before[-1]["until"] <= OLDEST_RECORD_USED:
        lines += [
            "",
            f"**Not measured: {iso(before[-1]['until'])} → {iso(start)}.** The nightly thread's "
            "log of that time could not be counted, so its day stays empty.",
        ]
    if missing:
        lines += [
            "",
            f"**Not measured, or only in part: {missing} session(s).** What they used is "
            "missing from the numbers.",
        ]
    if record["limits"]:
        lines += _limits_text(record["limits"])
    for kind, title in (("nightly", "The nightly cycle"), ("interactive", "Everything else")):
        own = [r for r in rows if r["session_kind"] == kind]
        if own:
            lines += ["", f"**{title}**", "", *_table(own)]
    lines += ["", *_comparison(rows, last_cycle), ""]
    if any(r["role"] == NOT_SPLIT for r in rows):
        lines += [NOT_SPLIT_NOTE, ""]
    lines.append(PRICE_NOTE)
    if record["unpriced_models"]:
        lines.append(f"Without a known price: {', '.join(record['unpriced_models'])}.")
    return "\n".join(lines) + "\n"


# --- the command ----------------------------------------------------------------------------


def _listed_logs(pages: Iterable[Page], listed: list[list[str]]) -> dict[str, SessionLog]:
    """The log of each session the reader found, by the id of the session (``session_…``).

    A log's own events don't say that id. An event id that the reader was given for the
    session (``listed``: the session's id, then those) says which log is its; the first one
    listed is the reader's own, the nightly thread. A log that is nobody's is of another
    project, or not a log at all: then nothing here can be trusted.

    A third event id is the newest one when the reader began (#519 part B). The older form
    with two ids, or one, is still taken: the newest page is then not checked. Only an event
    id counts as the newest one: a session id there by mistake would name the session as
    missing for nothing, so it is ignored.
    """
    by_session: dict[str, list[Page]] = defaultdict(list)
    for page in pages:
        by_session[page.session].append(page)
    logs = {}
    for own in by_session.values():
        log = SessionLog.from_pages(own)
        matched = [(name, ids) for name, *ids in listed if log.ids & set(ids)]
        names = {name for name, _ in matched}
        if len(names) != 1 or names & set(logs):
            raise NotMeasured("there is a log of a session that was not listed")
        newest = (ids[2] for _, ids in matched if len(ids) > 2)
        log.newest = next((uid for uid in newest if _EVENT_ID.fullmatch(uid)), "")
        logs[names.pop()] = log
    order = [name for name, *_ in listed]
    return dict(sorted(logs.items(), key=lambda item: order.index(item[0])))


def _check_found(logs: dict[str, SessionLog], args: argparse.Namespace, unreadable: bool) -> str:
    """The reader says it read a session, but no page of it is on disk: it was saved in
    another place, and reading on can't help. Without the nightly thread there is no record;
    any other session is then missing from it: a line that says so, or "".

    Another session given by its id alone had no event to read, so it isn't looked for. The
    nightly thread always is, with event ids or without (#552)."""
    looked_for = {name for name, *ids in args.session if ids}
    looked_for |= {args.session[0][0]} if args.session else set()
    lost = looked_for - set(logs)
    if not lost:
        return ""
    page = "saved page that can be read" if unreadable else "saved page"
    where = f"in {args.projects_dir} or {args.results_dir}"
    if args.session[0][0] in lost:
        raise NotMeasured(f"no {page} of the nightly thread was found {where}")
    return f"no {page} of {len(lost)} session(s) was found {where}.\n"


def _wanted(
    logs: list[SessionLog], thread: SessionLog, since: datetime, cycle: Cycle
) -> list[ReadOn]:
    """What is still to be read before the period can be counted whole."""
    found = []
    for log in logs:
        try:
            if log is thread:
                log.check_whole(log.last_result(since) or 0, len(log.events))
            session_use(log, since, thread.events[cycle.end].at)
        except NeedMorePages as e:
            found += e.read_on
        except NotMeasured:
            pass  # reading on doesn't help
    return found


def _record(args: argparse.Namespace, now: datetime, texts: Iterable[str]) -> int:
    """Write the comments of the periods that aren't recorded yet, the oldest first."""
    earlier = earlier_periods(args.previous.read_text(encoding="utf-8"), now)
    pages = [read_page(text) for text in texts]
    by_name = _listed_logs(filter(None, pages), args.session)
    recorded = recorded_until(earlier, now)
    lost = ""
    try:
        lost = _check_found(by_name, args, unreadable=None in pages)
        comments = _comments_to_post(
            list(by_name.values()),
            earlier,
            recorded,
            len({name for name, *_ in args.session}),
            pages.count(None) + args.not_saved,
            args.final,
        )
    except NothingToRecord:
        raise
    except NotMeasured as e:
        if isinstance(e, NeedMorePages) and e.read_on and not args.final:
            print(f"read on: {e}.")
            for want in e.read_on:
                name = next(name for name, log in by_name.items() if log.session == want.session)
                print(f"{name} before {want.before}, {want.pages} pages")
            print(lost, end="")  # last: the first words say what to do next
            return 3
        # The plan's limits don't depend on the token count: they are kept all the same.
        since = max(recorded or now - LONGEST_PERIOD, now - LONGEST_PERIOD)
        if comment := limits_comment(list(by_name.values()), since, now):
            path = args.out / "period-limits.md"
            path.write_text(comment, encoding="utf-8")
            print(f"not measured: {e}. The plan's limits are kept.\nwritten: {path}")
            return 1
        raise
    for n, (text, comment) in enumerate(comments, start=1):
        path = args.out / f"period-{n}.md"
        path.write_text(comment, encoding="utf-8")
        print(f"{text}\nwritten: {path}\n")
    print(lost, end="")
    return 0


def _comments_to_post(
    logs: list[SessionLog],
    earlier: list[dict[str, Any]],
    recorded: datetime | None,
    sessions_found: int,
    unread_pages: int,
    final: bool,
) -> list[tuple[str, str]]:
    """The text and the comment of each period to record.

    A period whose nightly thread can't be measured gets no record and stays open: the next
    cycle tries it again. It is given up, and stays a gap, once a later period is recorded.
    """
    threads = [log for log in logs if any(e.starts_cycle for e in log.events)]
    if not threads:
        raise NeedMorePages(
            "the nightly thread's log was not read back to the start of a cycle",
            *(log.further_back() for log in logs[:1]),
        )
    thread = max(threads, key=lambda log: log.events[-1].at)
    to_do = periods(thread, recorded)
    wanted = [w for since, cycle in to_do for w in _wanted(logs, thread, since, cycle)]
    if wanted and not final:
        raise NeedMorePages("part of a log is missing", *dict.fromkeys(wanted))
    comments, reason = [], NotMeasured("")
    for since, cycle in to_do:
        try:
            records = [
                period_record(logs, thread, *part, sessions_found, unread_pages)
                for part in _parts(since, thread.events[cycle.end].at)
            ]
        except NotMeasured as e:
            reason = e
            continue
        for record in records:
            text = render(record, earlier)
            comments.append((text, comment_body(text, record)))
            times = {key: parse_time(record[key]) for key in ("since", "until")}
            earlier = [*earlier, {**times, "rows": record["rows"]}]
    if not comments:
        raise NotMeasured(str(reason))
    return comments


def linked_sessions(commits: str, pulls: str, since: datetime) -> list[str]:
    """The sessions whose link is in a commit or a pull request made since a day before then.

    The tools that list sessions don't show the nightly thread every scheduled run (the weekly
    release isn't in its lists); what such a run commits names it. Only the id is taken, by its
    form. The repository is public, so a pull request counts only if its author has a role in
    it; a commit on one of its branches was pushed by someone who has.

    Both lists are of all there is, the newest first. So one that doesn't reach back that far
    is empty or cut off: a command failed.
    """
    since -= LINKS_BEFORE
    texts, commit_times, pull_times = [], [], []
    try:
        for commit in filter(None, commits.split("\0")):
            made, _, message = commit.strip().partition(" ")
            if not _FULL_TIME.fullmatch(made):
                raise ValueError
            commit_times.append(parse_time(made))
            texts.append((commit_times[-1], message))
        for line in filter(str.strip, pulls.split("\n")):
            pull = json.loads(line)
            pull_times.append(parse_time(pull["created_at"]))
            if pull["author_association"] in COUNTED_AUTHORS:
                texts.append((pull_times[-1], pull["body"] or ""))
        found = {i for at, text in texts if at >= since for i in _SESSION_LINK.findall(text)}
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise NotMeasured("the list of commits or pull requests could not be read") from None
    for name, times in (("commits", commit_times), ("pull requests", pull_times)):
        if min(times, default=since) >= since:
            raise NotMeasured(f"the list of {name} is empty or cut off")
    return sorted(found)


def _read_from(args: argparse.Namespace, now: datetime) -> int:
    """Print how far back the logs must be read, the sessions to look up there, and whether a
    cycle isn't recorded yet."""
    try:
        text = args.previous.read_text(encoding="utf-8")
        until = recorded_until(earlier_periods(text, now), now)
        since = until or now - FIRST_LOOK_BACK
        linked: list[str] = []
        if args.commits:
            # An odd character in one message is harmless: an id has none.
            commits = args.commits.read_text(encoding="utf-8", errors="replace")
            pulls = args.pulls.read_text(encoding="utf-8", errors="replace")
            linked = linked_sessions(commits, pulls, since)
    except (NotMeasured, OSError, UnicodeDecodeError) as e:
        reason = e if isinstance(e, NotMeasured) else "a file could not be read"
        print(f"not measured: {reason}.")
        return 1
    print(f"read back to: {iso(since)}")
    for name in linked:
        print(f"look up: {name}")
    if until and now - until > BEHIND_AFTER:
        print("behind: the last cycle is not recorded yet")
    return 0


def _reported_id(text: str) -> str:
    """An id from the reader's report: it read text by strangers, so only the known forms."""
    if _SESSION_ID.fullmatch(text) or _EVENT_ID.fullmatch(text):
        return text
    raise argparse.ArgumentTypeError("not the id of a session or an event")


def _whole_number(text: str) -> int:
    if re.fullmatch(r"[0-9]{1,4}", text):
        return int(text)
    raise argparse.ArgumentTypeError("not a whole number")


def _add_places(ap: argparse.ArgumentParser) -> None:
    """Where the saved answers are: given in tests, Claude Code's own places otherwise."""
    ap.add_argument("--projects-dir", type=Path, default=_PROJECTS)
    ap.add_argument("--results-dir", type=Path, default=_RESULTS)


def _places(argv: list[str] | None) -> tuple[Path, Path]:
    """The two places, also when other arguments are wrong; Claude Code's own when these
    two can't be read either."""
    ap = argparse.ArgumentParser(add_help=False, exit_on_error=False)
    _add_places(ap)
    try:
        places, _ = ap.parse_known_args(argv)
    except (argparse.ArgumentError, SystemExit):
        return _PROJECTS, _RESULTS
    return places.projects_dir, places.results_dir


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    """Exit codes: 0 done, 1 not measured, 3 the reader should read on."""
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--previous", type=Path, help="the records issue's comments (JSON)")
    ap.add_argument("--read-from", action="store_true", help="print how far back to read the logs")
    ap.add_argument("--commits", type=Path, help="with --read-from: the commits (git log -z)")
    ap.add_argument("--pulls", type=Path, help="with --commits: the pull requests (JSON lines)")
    ap.add_argument(
        "--session",
        type=_reported_id,
        nargs="+",
        action="append",
        default=[],
        help="a session the reader found; the first and last id of its last saved pointer;"
        " the last id of its first pointer (the newest page)",
    )
    ap.add_argument(
        "--not-saved", type=_whole_number, default=0, help="pages shown to the reader instead"
    )
    ap.add_argument("--out", type=Path, help="folder for the comments to post")
    ap.add_argument("--final", action="store_true", help="count what is there, read no further")
    ap.add_argument(
        "--clean", action="store_true", help="only delete what the reader's calls saved"
    )
    _add_places(ap)
    try:
        args = ap.parse_args(argv)
        if not args.clean and (args.previous is None or not (args.read_from or args.out)):
            ap.error("give --clean, or --previous with --read-from or --out")
        if (args.commits is None) != (args.pulls is None) or (args.commits and not args.read_from):
            ap.error("give --commits and --pulls together, with --read-from")
    except SystemExit as e:
        if e.code:  # wrong arguments: the saved answers don't wait for a later step (#519)
            delete(chain.from_iterable(saved_answers(*_places(argv))))
        raise
    now = now or datetime.now(UTC)
    # The pages hold the conversations' text, and the lists the titles and prompts of other
    # projects: they are deleted on every ending. Only the pages stay when the reader is asked
    # to read on.
    pages, lists = saved_answers(args.projects_dir, args.results_dir)
    delete(lists)
    if args.clean or args.read_from:
        delete(pages)  # what an earlier run or agent left
        return 0 if args.clean else _read_from(args, now)
    keep = False
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        delete(args.out.glob("period-*.md"))  # never leave an older run's file to post
        code = _record(args, now, pages.values())
        keep = code == 3
        return code
    except NotMeasured as e:
        print(f"not measured: {e}.")
        return 1
    except (Exception, SystemExit) as e:  # an unknown form must not hold up a cycle
        print(f"not measured: an error in the script ({type(e).__name__}).")
        return 1
    finally:
        if not keep:
            delete(pages)


if __name__ == "__main__":
    sys.exit(main())
