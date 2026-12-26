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
    python3 scripts/period_usage.py --previous prev.json --read-from
    (the agents usage-reader read the logs back to the time printed)
    python3 scripts/period_usage.py --previous prev.json --sessions 3 --not-saved 0 --out usage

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
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from session_usage import (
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
    session_label,
    tokens,
)

MARKER = "<!-- period-usage v1 -->"
RECORD_KIND = "period_usage"
RECORD_VERSION = 1
# A comment with only the plan's limits (#497), for a period without a token count.
LIMITS_MARKER = "<!-- plan-limits v1 -->"
LIMITS_KIND = "plan_limits"
ISRAEL = ZoneInfo("Asia/Jerusalem")

# What the scheduled message that starts the nightly cycle always has, and what the message
# the cycle schedules for itself at its end starts with (agent-cycle.md, steps 0 and 9).
CYCLE_PROMPT = "/agent-cycle"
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
# How a saved answer of list_events starts; one of list_sessions has an id first.
_PAGE_START = re.compile(r'\{"ccr":\{"data":\[(?!\{"id":)')
_EVENT_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_FENCED_JSON = re.compile(r"```json\s*\n(.*?)\n```", re.DOTALL)
_TASK_NUMBER = re.compile(r"#([1-9][0-9]{0,5})\b")
_SAYS_PR = re.compile(r"\bPRs?\b|\bpull request", re.IGNORECASE)
_MAX_COUNT = 10**12  # far above any real session
# The plan's two limits as Claude Code logs them, and how long each window lasts.
WEEKLY, FIVE_HOUR = "seven_day", "five_hour"
_WINDOW_LENGTH = {WEEKLY: timedelta(days=7), FIVE_HOUR: timedelta(hours=5)}
_WINDOW_LEEWAY = timedelta(hours=1)
MAX_USED_PCT = 150.0  # above 100 with extra usage; anything higher is written as this


class NotMeasured(Exception):
    """Why something can't be counted: our own words, safe for the report."""


class NothingToRecord(NotMeasured):
    """Everything up to the last cycle is recorded."""


class NeedMorePages(NotMeasured):
    """A log wasn't read back far enough: reading on may help."""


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
        return FOLLOW_UP in self._scheduled_text()

    @property
    def starts_cycle(self) -> bool:
        return CYCLE_PROMPT in self._scheduled_text() and not self.is_follow_up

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
    can't be read (the session it belongs to is then not known either)."""
    try:
        found, _ = json.JSONDecoder().raw_decode(text, text.index("{"))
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


def saved_pages(projects_dir: Path) -> dict[Path, str]:
    """Every saved page on this machine, whichever run left it there, and its text."""
    found = {}
    for path in sorted(projects_dir.glob("*/*/tool-results/*")):
        with contextlib.suppress(OSError):
            text = path.read_text(encoding="utf-8", errors="replace")
            if _PAGE_START.search(text[:3000]):
                found[path] = text
    return found


def delete(pages: Iterable[Path]) -> None:
    for path in pages:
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
        return log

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
    before its own follow-up message. When that didn't come, it is the last result before
    the next message from outside after its first turn, or before the next cycle; if it still
    went on after that, the rest is in the next period, not lost. A cycle that was cut off
    before any result has no end: its use is in the next period too.
    """
    starts = [i for i, e in enumerate(log.events) if e.starts_cycle]
    cycles = []
    for start, following in zip(starts, [*starts[1:], None], strict=True):
        inside = range(start, len(log.events) if following is None else following)
        results = [i for i in log.results if i in inside]
        if not results:
            continue
        over = next((i for i in inside if log.events[i].is_follow_up), None)
        if over is None:
            after_first = range(results[0], inside.stop)
            over = next((i for i in after_first if log.events[i].is_outside_message), following)
        ends = [i for i in results if over is not None and i < over]
        if ends:
            cycles.append(Cycle(start, ends[-1]))
    return cycles


def periods(log: SessionLog, recorded: datetime | None) -> list[tuple[datetime, datetime]]:
    """The periods to record now: from what is ``recorded`` to each cycle that ended since."""
    ends = [log.events[c.end].at for c in finished_cycles(log)]
    if recorded is None:
        if len(ends) < 2:
            raise NeedMorePages("the nightly thread's log doesn't show two cycles that ended")
        recorded, ends = ends[-2], ends[-1:]
    found = []
    for end in ends:
        if end > recorded:
            found += _parts(recorded, end)
            recorded = end
    if not found:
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
    events = log.events
    first, last = log.last_result(since), log.last_result(until)
    if first is None and not log.from_start:
        raise NeedMorePages("a session's log was not read back to the start of the period")
    begin = -1 if first is None else first
    beyond = next((i for i, e in enumerate(events) if e.at > until), len(events))
    if any(begin < hole <= beyond for hole in log.holes):
        raise NotMeasured("a page of a session's log is missing")
    if last is None or last == first:
        return []  # nothing finished in the period
    totals = {} if first is None else running_totals(events[first])
    previous, position = totals, begin + 1
    seen: set[str] = set()
    messages: list[Used] = []
    out: list[Used] = []
    for i in (r for r in log.results if begin < r <= last):
        now = running_totals(events[i])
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
    final: bool = True,
) -> dict[str, Any]:
    """The JSON record of one period: rows per kind of work, role and model, one line per
    agent that ran, and the total.

    A session that can't be measured is left out and counted in ``sessions_missing``. So is
    one the reader found but left no pages of, and a page that can't be read or wasn't saved.
    When reading on may help and this isn't the ``final`` try, ``NeedMorePages`` says so.
    """
    cycles = finished_cycles(nightly)
    use: list[Used] = []
    labels, measured, nightly_measured = set(), 0, False
    for log in logs:
        try:
            own = session_use(log, since, until, cycles if log is nightly else ())
        except NotMeasured as e:
            if isinstance(e, NeedMorePages) and not final:
                raise
            continue
        measured += 1
        nightly_measured |= log is nightly
        use += own
        if own:
            labels.add(session_label(log.session))
    if not use and not nightly_measured:
        # The cycle did work: a record of 0 tokens would close the period with nothing in it.
        raise NotMeasured("none of the sessions' logs could be counted")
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
        "sessions": sorted(labels),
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
        "The cycle against the one before: input and cache at API prices, without output.",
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


def render(record: dict[str, Any], earlier: dict[str, Any] | None = None) -> str:
    """The comment's text: what was used, by whom, and the cycle against the one before."""
    rows, missing = record["rows"], record["sessions_missing"]
    since, until = (iso(parse_time(record[key])) for key in ("since", "until"))
    lines = [
        MARKER,
        f"### Token use of {record['day']}",
        "",
        f"From the end of the cycle before to the end of this one: {since} → {until} "
        f"(UTC). Sessions that used tokens: {len(record['sessions'])}.",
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
    lines += ["", *_comparison(rows, earlier), ""]
    if any(r["role"] == NOT_SPLIT for r in rows):
        lines += [NOT_SPLIT_NOTE, ""]
    lines.append(PRICE_NOTE)
    if record["unpriced_models"]:
        lines.append(f"Without a known price: {', '.join(record['unpriced_models'])}.")
    return "\n".join(lines) + "\n"


# --- the command ----------------------------------------------------------------------------


def _record(args: argparse.Namespace, now: datetime, texts: Iterable[str]) -> int:
    """Write one comment per period that isn't recorded yet, the oldest first."""
    earlier = earlier_periods(args.previous.read_text(encoding="utf-8"), now)
    pages = [read_page(text) for text in texts]
    by_session: dict[str, list[Page]] = defaultdict(list)
    for page in filter(None, pages):
        by_session[page.session].append(page)
    logs = [SessionLog.from_pages(own) for own in by_session.values()]
    try:
        comments = _period_comments(args, logs, earlier, now, pages.count(None) + args.not_saved)
    except NothingToRecord:
        raise
    except NotMeasured as e:
        if isinstance(e, NeedMorePages) and not args.final:
            raise
        # The plan's limits don't depend on the token count: they are kept all the same.
        since = max(recorded_until(earlier, now) or now - LONGEST_PERIOD, now - LONGEST_PERIOD)
        if comment := limits_comment(logs, since, now):
            path = args.out / "period-limits.md"
            path.write_text(comment, encoding="utf-8")
            print(f"not measured: {e}. The plan's limits are kept.\nwritten: {path}")
            return 1
        raise
    for n, (text, comment) in enumerate(comments, start=1):
        path = args.out / f"period-{n}.md"
        path.write_text(comment, encoding="utf-8")
        print(f"{text}\nwritten: {path}\n")
    return 0


def _period_comments(
    args: argparse.Namespace,
    logs: list[SessionLog],
    earlier: list[dict[str, Any]],
    now: datetime,
    unread: int,
) -> list[tuple[str, str]]:
    """The text and the comment of each period that isn't recorded yet, the oldest first."""
    threads = [log for log in logs if any(e.starts_cycle for e in log.events)]
    if not threads:
        raise NeedMorePages("the nightly thread's log was not read back to its last cycle")
    thread = max(threads, key=lambda log: log.events[-1].at)
    comments = []
    for since, until in periods(thread, recorded_until(earlier, now)):
        record = period_record(logs, thread, since, until, args.sessions, unread, args.final)
        text = render(record, next((r for r in reversed(earlier) if r["until"] <= since), None))
        comments.append((text, comment_body(text, record)))
        earlier.append({"since": since, "until": until, "rows": record["rows"]})
    return comments


def _read_from(args: argparse.Namespace, now: datetime) -> int:
    """Print how far back the logs must be read, and whether a cycle isn't recorded yet."""
    try:
        text = args.previous.read_text(encoding="utf-8")
        until = recorded_until(earlier_periods(text, now), now)
    except NotMeasured as e:
        print(f"not measured: {e}.")
        return 1
    print(f"read back to: {iso(until or now - FIRST_LOOK_BACK)}")
    if until and now - until > BEHIND_AFTER:
        print("behind: the last cycle is not recorded yet")
    return 0


def main(argv: list[str] | None = None, now: datetime | None = None) -> int:
    """Exit codes: 0 done, 1 not measured, 3 the reader should read on."""
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--previous", type=Path, help="the records issue's comments (JSON)")
    ap.add_argument("--read-from", action="store_true", help="print how far back to read the logs")
    ap.add_argument("--sessions", type=int, help="how many sessions the reader found")
    ap.add_argument("--not-saved", type=int, default=0, help="pages shown to the reader instead")
    ap.add_argument("--out", type=Path, help="folder for the comments to post")
    ap.add_argument("--final", action="store_true", help="count what is there, read no further")
    ap.add_argument("--clean", action="store_true", help="only delete the saved log pages")
    ap.add_argument("--projects-dir", type=Path, default=Path.home() / ".claude" / "projects")
    args = ap.parse_args(argv)
    now = now or datetime.now(UTC)
    if args.clean:
        delete(saved_pages(args.projects_dir))
        return 0
    if args.previous is None or not (args.read_from or (args.out and args.sessions is not None)):
        ap.error("give --previous with --read-from, or --previous with --sessions and --out")
    if args.read_from:
        delete(saved_pages(args.projects_dir))  # what an earlier run or agent left
        return _read_from(args, now)

    # The pages hold the conversations' text: they are deleted on every ending but one, when
    # the reader is asked to read on.
    pages, keep = saved_pages(args.projects_dir), False
    try:
        args.out.mkdir(parents=True, exist_ok=True)
        delete(args.out.glob("period-*.md"))  # never leave an older run's file to post
        return _record(args, now, pages.values())
    except NeedMorePages as e:
        keep = not args.final
        print(f"{'read on' if keep else 'not measured'}: {e}.")
        return 3 if keep else 1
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
