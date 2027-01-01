"""Tests for scripts/period_usage.py: token use from one nightly cycle's end to the next
(#452, #496; a dev tool, not app code).

The event logs are made up, in the shape the tool ``list_events`` returns them; no real log
is read. In ``two_nights`` the first cycle ends on 1 January at 04:00 in Israel (02:00 UTC) and
the second on 2 January at 04:00, as in Yotam's example.
"""

import itertools
import json
from collections import defaultdict
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

from tests.test_token_counts import MARKER_TEXT, SID, load_script, su

pu = load_script("period_usage")

OPUS, SONNET, FABLE = "claude-opus-5-5", "claude-sonnet-5-6", "claude-fable-5-2"
DAY_SID = "22222222-2222-3333-4444-555555555555"
NOW = datetime.fromisoformat("2027-01-02T02:06:00+00:00")


class FakeLog:
    """A made-up event log of one session.

    Each message really used the tokens it is given: the log shows its prompt counts and
    only part of its output (as the real one does), and ``result`` writes the true totals.
    """

    def __init__(self, session: str = SID) -> None:
        self.session = session
        self.events: list[dict[str, Any]] = []
        self.totals: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))

    def add(self, at: str, kind: str, **body: Any) -> None:
        uid = f"{self.session[:8]}-0000-4000-8000-{len(self.events):012}"
        catchall = {"session_id": self.session, **body}
        fields: dict[str, Any] = {"uuid": uid, "internal_anthropic_catchall": catchall}
        if kind == "other":
            fields = {"internal_anthropic_catchall": {"uuid": uid, **body}}
        else:
            fields = {kind: fields}
        self.events.append({"created_at": at, **fields})

    def use(self, model: str = OPUS, **counts: int) -> None:
        """A call that leaves no message in the log."""
        for name, n in counts.items():
            self.totals[model][name] += n

    def message(
        self, at: str, model: str = OPUS, role: str = "", agent: str = "", label: str = "", **n: int
    ) -> None:
        """One API message, logged twice (once per content block)."""
        self.use(model, **n)
        self.show(at, model, role, agent, label, **n)

    def show(
        self, at: str, model: str = OPUS, role: str = "", agent: str = "", label: str = "", **n: int
    ) -> None:
        """A message in the log only: its tokens aren't in the totals yet."""
        write_1h = n.get("write_1h", 0)
        usage = {
            "input_tokens": n.get("inp", 0),
            "cache_read_input_tokens": n.get("read", 0),
            "cache_creation_input_tokens": n.get("write_5m", 0) + write_1h,
            "cache_creation": {"ephemeral_1h_input_tokens": write_1h},
            "output_tokens": min(n.get("out", 0), 2),
        }
        sender: dict[str, Any] = {"parent_tool_use_id": None}
        if role:
            sender = {
                "subagent_type": role,
                "agent_id": agent or role,
                "task_description": label or f"a task with {MARKER_TEXT}",
            }
        content = [{"type": "text", "text": f"an answer with {MARKER_TEXT}"}]
        message = {"id": f"m-{len(self.events)}", "model": model, "content": content}
        for _ in range(2):
            self.add(at, "assistant", message={**message, "usage": usage}, **sender)

    def result(self, at: str, **turn: Any) -> None:
        """The totals so far; ``turn`` adds fields about the turn alone (``usage``, a cost)."""
        usage = {
            model: {
                "inputTokens": n["inp"],
                "cacheReadInputTokens": n["read"],
                "cacheCreationInputTokens": n["write_5m"] + n["write_1h"],
                "cacheCreationEphemeral1hInputTokens": n["write_1h"],
                "outputTokens": n["out"],
                "thinkingTokens": n["thinking"],
            }
            for model, n in self.totals.items()
        }
        self.add(at, "result", subtype="success", modelUsage=usage, result=MARKER_TEXT, **turn)

    def notification(self, at: str, content: str, origin: str = "trigger_fire") -> None:
        note = {"origin": origin, "fire_reason": "scheduled", "content": content}
        self.add(at, "other", type="queued_notification", notification=note)

    def cycle(self, at: str) -> None:
        self.notification(at, f"Run /agent-cycle for tonight. {MARKER_TEXT}")

    def follow_up(self, at: str) -> None:
        self.notification(at, f"{pu.FOLLOW_UP} of the /agent-cycle that just ended")

    def person(self, at: str) -> None:
        self.add(at, "user", inbound_origin="human", message={"content": MARKER_TEXT})

    def pages(self, size: int = 8, overlap: int = 1) -> list[str]:
        """The log as saved answers of ``size`` events that share ``overlap`` events."""
        found, end = [], len(self.events)
        while end > 0:
            start = max(0, end - size)
            found.append(page_text(self.events[start:end], start > 0))
            end = start + overlap if start else 0
        return found


def page_text(events: list[dict[str, Any]], has_more: bool, **ends: str) -> str:
    """A page as Claude Code saves the tool's answer: words around one JSON object."""
    page = {"ccr": {"data": events, "has_more": has_more, **ends}}
    body = json.dumps(page, separators=(",", ":"))
    return f'<other-session nonce="0">\nwords\n    {body}\n</other-session>'


def nightly_thread(follow_up: bool = True, stop: str = "") -> FakeLog:
    """Two cycles; between them a turn with Yotam, by day. In the second cycle two roles use
    opus at the same time, and qa is alone on sonnet. ``stop`` ends the log earlier: before
    the second cycle's "last result", or before its "follow-up"."""
    log = FakeLog()
    log.cycle("2026-12-31T23:42:00.5Z")
    log.message("2026-12-31T23:43:00.5Z", read=100, out=10)
    log.result("2027-01-01T02:00:00.5Z")
    if follow_up:
        log.follow_up("2027-01-01T02:05:00.5Z")
        log.message("2027-01-01T02:05:10.5Z", read=7, out=1)
        log.result("2027-01-01T02:06:00.5Z")
    log.person("2027-01-01T10:00:00.5Z")
    log.message("2027-01-01T10:00:05.5Z", read=1_000, out=20)
    log.result("2027-01-01T10:01:00.5Z")
    log.cycle("2027-01-01T23:42:00.5Z")
    log.message("2027-01-01T23:43:00.5Z", inp=5, read=2_000, write_1h=100, out=50)
    log.message("2027-01-01T23:50:00.5Z", OPUS, "developer", "d1", "Build #412", read=5_000, out=60)
    log.message("2027-01-02T00:10:00.5Z", SONNET, "qa", "q1", "QA PR #490", read=3_000, out=30)
    log.result("2027-01-02T01:00:00.5Z")
    log.message("2027-01-02T01:59:00.5Z", read=2_100, out=9)
    if stop == "last result":
        return log
    log.result("2027-01-02T02:00:00.5Z")
    if follow_up and stop != "follow-up":
        log.follow_up("2027-01-02T02:05:00.5Z")
        log.message("2027-01-02T02:05:10.5Z", read=9_999, out=9)
    return log


def day_session() -> FakeLog:
    """Another session: work before the period, in it, and unfinished when it ends."""
    log = FakeLog(DAY_SID)
    log.person("2026-12-31T20:00:00.5Z")
    log.message("2026-12-31T20:00:05.5Z", read=50_000, out=5)
    log.result("2026-12-31T20:01:00.5Z")
    log.person("2027-01-01T15:00:00.5Z")
    log.message("2027-01-01T15:00:05.5Z", read=400, out=40)
    log.use(inp=3, read=390)  # the suggestion the app shows after a turn: no message
    log.result("2027-01-01T15:01:00.5Z")
    log.message("2027-01-02T01:58:00.5Z", read=600, out=60)
    log.result("2027-01-02T02:30:00.5Z")
    return log


def session_log(log: FakeLog, **pages: int) -> Any:
    return pu.SessionLog.from_pages([pu.read_page(t) for t in log.pages(**pages)])


def record_of(*logs: FakeLog, **options: Any) -> dict[str, Any]:
    """The record of the last period of ``logs``; the first one is the nightly thread."""
    read = [session_log(log) for log in logs]
    since, until = last_period(read[0])
    record: dict[str, Any] = pu.period_record(read, read[0], since, until, **options)
    return record


def last_period(thread: Any, recorded: datetime | None = None) -> tuple[datetime, datetime]:
    since, cycle = pu.periods(thread, recorded)[-1]
    return since, thread.events[cycle.end].at


def by_role(record: dict[str, Any]) -> dict[tuple[str, str], tuple[int, int, int]]:
    """(kind of work, role) -> messages, input with cache, output."""
    return {
        (r["session_kind"], r["role"]): (r["messages"], r["total"] - r["output"], r["output"])
        for r in record["rows"]
    }


# ---------- one record from the end of one cycle to the end of the next ----------


def test_a_period_holds_the_day_and_the_cycle_after_it_and_counts_on_the_day_it_began() -> None:
    """1/1 04:00 to 2/1 04:00 in Israel, all of it on 1/1: the work by day in the nightly
    thread and in another session, and the second cycle."""
    record = record_of(nightly_thread(), day_session())
    assert (record["day"], record["since"], record["until"]) == (
        "2027-01-01", "2027-01-01T02:00:00.500000+00:00", "2027-01-02T02:00:00.500000+00:00",
    )  # fmt: skip
    assert by_role(record) == {
        ("nightly", "orchestrator"): (2, 4_205, 9),  # its last turn's output: it was alone
        ("nightly", "developer"): (1, 5_000, 0),
        ("nightly", "qa"): (1, 3_000, 30),  # alone on its model
        ("nightly", pu.NOT_SPLIT): (0, 0, 110),  # two roles on opus in one turn
        # The first cycle's follow-up, the turn with Yotam and the other session's turn.
        ("interactive", "orchestrator"): (3, 7 + 1_000 + 793, 1 + 20 + 40),
    }
    assert record["total"]["total"] == sum(r["total"] for r in record["rows"]) == 14_215
    assert record["sessions"] == 2
    assert record["sessions_missing"] == 0
    assert record["total"]["agents"] == 2


def test_the_day_is_the_one_in_israel() -> None:
    assert str(pu.day_of(pu.parse_time("2027-01-01T21:59:00Z"))) == "2027-01-01"
    assert str(pu.day_of(pu.parse_time("2027-01-01T22:00:00Z"))) == "2027-01-02"
    assert str(pu.day_of(pu.parse_time("2027-07-01T21:00:00Z"))) == "2027-07-02"  # summer time


def test_periods_join_without_a_gap_or_an_overlap() -> None:
    """The periods' tokens add up to the session's own totals, wherever they are cut and
    whatever a turn did at the cut (work after a session's last result is in the next)."""
    for log in (nightly_thread(), day_session()):
        read = session_log(log)
        end = read.events[read.results[-1]].at
        total = sum(c.total for c in pu.running_totals(read.events[read.results[-1]]).values())
        start = pu.parse_time("2026-12-31T00:00:00Z")
        for cut in {e.at for e in read.events}:
            parts = [*pu.session_use(read, start, cut), *pu.session_use(read, cut, end)]
            assert sum(u.counts.total for u in parts) == total, cut


def test_a_record_begins_at_the_result_the_one_before_ended_with() -> None:
    """The time in the record isn't rounded: a result in the same second isn't counted twice."""
    record = record_of(nightly_thread())
    text = pu.comment_body(pu.render(record), record)
    earlier = pu.earlier_periods(json.dumps([comment(text)]), NOW)
    read = session_log(nightly_thread())
    assert pu.recorded_until(earlier, NOW) == read.events[pu.finished_cycles(read)[-1].end].at


# ---------- where a cycle begins and ends ----------


def ends_of(log: FakeLog) -> list[str]:
    read = session_log(log)
    return [pu.iso(read.events[c.end].at) for c in pu.finished_cycles(read)]


def test_a_person_writing_between_two_turns_does_not_end_the_cycle() -> None:
    """QA's case: the cycle goes on with new agents after Yotam's message. The follow-up says
    where it ended, and all of it is the night's."""
    log = nightly_thread(stop="follow-up")
    log.person("2027-01-02T02:01:00.5Z")
    log.message("2027-01-02T02:10:00.5Z", OPUS, "developer", "d2", read=900_000)
    log.result("2027-01-02T03:00:00.5Z")
    log.follow_up("2027-01-02T03:05:00.5Z")
    assert ends_of(log)[-1] == "2027-01-02T03:00:00Z"
    assert by_role(record_of(log))["nightly", "developer"][1] == 905_000


def test_a_follow_up_that_came_while_the_report_was_written_is_after_the_cycle() -> None:
    """The cycle then ends at the first result after it, also when it has only one turn."""
    log = nightly_thread(stop="last result")
    log.follow_up("2027-01-02T02:05:00.5Z")
    assert ends_of(log) == ["2027-01-01T02:00:00Z"]  # it hasn't ended yet
    log.result("2027-01-02T02:07:00.5Z")
    log.message("2027-01-02T02:07:10.5Z", read=9_999)  # the follow-up's own turn
    log.result("2027-01-02T02:09:00.5Z")
    assert ends_of(log)[-1] == "2027-01-02T02:07:00Z"
    assert record_of(log)["total"] == record_of(nightly_thread())["total"]
    # an agent that is still writing in the background is no open turn
    other = nightly_thread(stop="follow-up")
    other.show("2027-01-02T02:03:00.5Z", OPUS, "developer", "d2", read=5)
    other.follow_up("2027-01-02T02:05:00.5Z")
    other.result("2027-01-02T02:06:00.5Z")
    assert ends_of(other)[-1] == "2027-01-02T02:00:00Z"


def test_without_a_follow_up_nothing_is_lost() -> None:
    """The cycle then ends before the next message from outside; what it did after that is in
    the next period, with the follow-up's tokens or without them."""
    log = nightly_thread(follow_up=False)
    assert ends_of(log) == ["2027-01-01T02:00:00Z"]  # the second may still be going on
    log.person("2027-01-02T02:01:00.5Z")
    log.message("2027-01-02T02:10:00.5Z", OPUS, "developer", "d2", read=900_000)
    log.result("2027-01-02T03:00:00.5Z")
    assert ends_of(log)[-1] == "2027-01-02T02:00:00Z"
    read = session_log(log)
    after = pu.session_use(read, pu.parse_time("2027-01-02T02:00:01Z"), NOW.replace(hour=4))
    assert sum(u.counts.total for u in after) == 900_000


def test_only_the_cycles_own_message_starts_one() -> None:
    """Another scheduled message, a GitHub comment that names the command, and Yotam
    himself writing it are not cycles (QA's second case)."""
    log = nightly_thread()
    before = len(ends_of(log))
    log.notification("2027-01-02T19:00:00.5Z", "Read .claude/commands/agent-cycle.md again")
    log.result("2027-01-02T19:00:20.5Z")
    log.notification("2027-01-02T19:00:30.5Z", "A reminder: Yotam may run /agent-cycle by hand")
    log.notification("2027-01-02T19:01:00.5Z", "run /agent-cycle", origin="github_webhook")
    log.person("2027-01-02T19:02:00.5Z")
    log.result("2027-01-02T19:30:00.5Z")
    log.person("2027-01-02T20:00:00.5Z")
    assert len(ends_of(log)) == before


def test_a_cycle_that_was_cut_off_is_in_the_next_period() -> None:
    """It has no result: its tokens are in the running totals of the next cycle's."""
    log = FakeLog()
    log.cycle("2026-12-31T23:42:00.5Z")
    log.use(read=1)
    log.result("2027-01-01T02:00:00.5Z")
    log.follow_up("2027-01-01T02:05:00.5Z")
    log.cycle("2027-01-01T23:42:00.5Z")
    log.message("2027-01-01T23:50:00.5Z", OPUS, "developer", read=5_000)  # the machine died
    log.cycle("2027-01-02T23:42:00.5Z")
    log.message("2027-01-02T23:50:00.5Z", read=300)
    log.result("2027-01-03T02:00:00.5Z")
    log.follow_up("2027-01-03T02:05:00.5Z")
    assert ends_of(log) == ["2027-01-01T02:00:00Z", "2027-01-03T02:00:00Z"]
    read = session_log(log)
    parts = pu._parts(*last_period(read))
    assert [pu.iso(since) for since, _ in parts] == ["2027-01-01T02:00:00Z", "2027-01-02T02:00:00Z"]
    use = [u for since, until in parts for u in pu.session_use(read, since, until)]
    assert sum(u.counts.total for u in use) == 5_300


def test_a_long_period_is_cut_every_24_hours() -> None:
    def hours(end: str) -> list[tuple[str, str]]:
        parts = pu._parts(pu.parse_time("2027-01-01T02:00:00Z"), pu.parse_time(end))
        assert all(a[1] == b[0] for a, b in itertools.pairwise(parts))
        return [(pu.iso(a)[5:13], pu.iso(b)[5:13]) for a, b in parts]

    assert hours("2027-01-02T14:00:00Z") == [("01-01T02", "01-02T14")]  # 36 hours: one
    assert hours("2027-01-02T15:00:00Z") == [("01-01T02", "01-02T02"), ("01-02T02", "01-02T15")]
    assert len(hours("2027-01-04T02:00:00Z")) == 3


# ---------- who used how much ----------


def test_an_agent_still_writing_when_a_turn_ends_is_split_over_both_turns() -> None:
    """Its last message is in the log before the result, and in the totals after it."""
    log = nightly_thread(stop="follow-up")
    log.show("2027-01-02T02:01:00.5Z", OPUS, "developer", "d2", read=500)
    log.result("2027-01-02T02:02:00.5Z")
    log.use(read=500, out=5)
    log.message("2027-01-02T02:03:00.5Z", read=50)
    log.result("2027-01-02T02:04:00.5Z")
    log.follow_up("2027-01-02T02:05:00.5Z")
    rows = by_role(record_of(log))
    assert rows["nightly", "developer"] == (2, 5_500, 0)
    assert rows["nightly", "orchestrator"][0] == 3


def test_an_agent_cut_by_the_end_of_the_period_is_counted_but_not_split() -> None:
    """The totals say what was used by then, and more isn't known."""
    log = nightly_thread(stop="last result")
    log.show("2027-01-02T01:59:30.5Z", OPUS, "developer", "d2", read=500)
    log.result("2027-01-02T02:00:00.5Z")
    log.follow_up("2027-01-02T02:05:00.5Z")
    record = record_of(log)
    assert record["total"]["total"] == record_of(nightly_thread())["total"]["total"]
    assert by_role(record)["nightly", pu.NOT_SPLIT] == (2, 2_100, 119)


def test_what_leaves_no_message_is_never_guessed() -> None:
    """A compaction while an agent works: nobody knows whose, so it is not split. With
    no agent at work it is the main session's."""
    log = nightly_thread(stop="follow-up")
    log.message("2027-01-02T02:01:00.5Z", SONNET, "qa", "q2", read=100, out=1)
    log.use(SONNET, read=77, out=7)
    log.result("2027-01-02T02:02:00.5Z")
    log.use(FABLE, read=66)
    log.result("2027-01-02T02:03:00.5Z")
    log.follow_up("2027-01-02T02:05:00.5Z")
    rows = {(r["role"], r["model"]): r["total"] for r in record_of(log)["rows"]}
    assert rows[pu.NOT_SPLIT, SONNET] == 77 + 8
    assert rows["qa", SONNET] == 3_030 + 100
    assert rows["orchestrator", FABLE] == 66


@pytest.mark.parametrize(
    ("label", "task", "is_pr"),
    [
        ("Build #412 the export button", 412, False),
        ("Review PR #490", 490, True),
        ("QA re-test PR #486 round 2", 486, True),
        ("Fix #12 (#12 again)", 12, False),
        ("PR #474 and #476 text fixes", None, False),
        ("Spec check #247 and #245", None, False),
        ("Nightly QA pass", None, False),
        ("call 054-1234567 or #054", None, False),
        ("#1234567", None, False),
        (["#412"], None, False),
        (None, None, False),
    ],
)
def test_the_task_of_an_agent_is_the_one_number_in_its_label(
    label: Any, task: int | None, is_pr: bool
) -> None:
    found = pu.task_of(label)
    assert found == (None if task is None else pu.Task(task, is_pr))


def test_the_record_has_a_line_per_agent_with_its_task_and_no_other_word_of_the_label() -> None:
    """The data for #510: what each agent sent, exact, without output."""
    record = record_of(nightly_thread(), day_session())
    common = {"session_kind": "nightly", "messages": 1, "input": 0, "cache_write": 0}
    assert record["runs"] == [
        {**common, "role": "developer", "model": OPUS, "task": 412, "is_pr": False,
         "cache_read": 5_000},
        {**common, "role": "qa", "model": SONNET, "task": 490, "is_pr": True,
         "cache_read": 3_000},
    ]  # fmt: skip


def test_a_day_with_too_many_agents_for_a_comment_keeps_its_totals_and_says_so() -> None:
    log = nightly_thread(stop="follow-up")
    for n in range(400):
        log.message(
            f"2027-01-02T02:01:00.{n:03}Z", OPUS, "developer", f"x{n}", f"Build #{n}", read=1
        )
    log.result("2027-01-02T02:02:00.5Z")
    log.follow_up("2027-01-02T02:05:00.5Z")
    record = record_of(log)
    assert (record["runs"], record["runs_left_out"]) == ([], 402)
    assert by_role(record)["nightly", "developer"][0] == 401
    assert len(pu.comment_body(pu.render(record), record)) < su.MAX_COMMENT


# ---------- nothing wrong, nothing silent, no text ----------


def test_no_text_of_the_logs_is_in_the_comment() -> None:
    record = record_of(nightly_thread(), day_session())
    published = pu.comment_body(pu.render(record), record)
    assert MARKER_TEXT in "".join(nightly_thread().pages())
    for text in (MARKER_TEXT, SID, DAY_SID, "agent-cycle", "Build", "d1"):
        assert text not in published
    assert published.count("```") == 2


def test_an_unknown_role_or_model_is_other() -> None:
    log = nightly_thread(stop="follow-up")
    log.message("2027-01-02T02:01:00.5Z", f"x {MARKER_TEXT}", "Noa-Jones", read=100, out=1)
    log.result("2027-01-02T02:02:00.5Z")
    log.follow_up("2027-01-02T02:05:00.5Z")
    record = record_of(log)
    assert ("other", "other", 101) in {(r["role"], r["model"], r["total"]) for r in record["rows"]}
    assert record["unpriced_models"] == ["other"]
    assert "Without a known price: other." in pu.render(record)


def odd_total(log: FakeLog, value: Any, key: str = "outputTokens") -> FakeLog:
    """The same log with one count of its last result replaced."""
    results = [e for e in log.events if "result" in e]
    body = results[-1]["result"]["internal_anthropic_catchall"]
    body["modelUsage"][OPUS][key] = value
    return log


@pytest.mark.parametrize(
    "spoil",
    [
        lambda log: odd_total(log, "12"),
        lambda log: odd_total(log, True),
        lambda log: odd_total(log, -1),
        lambda log: odd_total(log, 10**400),
        lambda log: odd_total(log, 10**9, "cacheCreationEphemeral1hInputTokens"),
        lambda log: odd_total(log, 0),  # a total that fell: started again
        lambda log: [e.get("result", {}).pop("internal_anthropic_catchall", 0) for e in log.events],
    ],
)
def test_a_session_that_cannot_be_measured_is_named_as_missing(
    spoil: Callable[[FakeLog], Any],
) -> None:
    """The other sessions are still recorded, and both the record and the text say how many
    are missing. Not without the nightly thread: it is most of the use."""
    other = day_session()
    other.events = other.events[:-3]  # its last result is the one in the period
    spoil(other)
    record = record_of(nightly_thread(), other)
    assert record["sessions_missing"] == 1
    assert record["sessions"] == 1
    assert record["total"] == record_of(nightly_thread())["total"]
    assert "1 session(s)" in pu.render(record)
    night = nightly_thread(stop="follow-up")
    spoil(night)
    night.follow_up("2027-01-02T02:05:00.5Z")
    with pytest.raises(pu.NotMeasured):
        record_of(night, day_session())


# What an empty first result says about its own turn: no token of any kind, and no cost.
TURN_FIELDS = (
    "input_tokens",
    "output_tokens",
    "cache_read_input_tokens",
    "cache_creation_input_tokens",
)
NO_USE = {"usage": dict.fromkeys(TURN_FIELDS, 0), "total_cost_usd": 0}


def opened_empty(since: str = "2027-01-01T09:00:0", own_message: bool = False) -> FakeLog:
    """A session that opens with a result without totals (nothing was used yet), then works.
    ``own_message``: Claude Code wrote a message of its own before it (no API call)."""
    log = FakeLog(DAY_SID)
    log.person(f"{since}0.5Z")
    if own_message:
        log.show(f"{since}0.7Z", "<synthetic>")
    log.result(f"{since}1.5Z", **json.loads(json.dumps(NO_USE)))
    log.message("2027-01-01T09:01:00.5Z", read=400, out=40)
    log.result("2027-01-01T09:02:00.5Z")
    return log


@pytest.mark.parametrize("since", ["2027-01-01T09:00:0", "2026-12-31T09:00:0"])
def test_a_session_that_opens_with_an_empty_result_is_counted_from_zero(since: str) -> None:
    """The empty result may be in the period, or be the last one before it."""
    record = record_of(nightly_thread(), opened_empty(since))
    assert (record["sessions"], record["sessions_missing"]) == (2, 0)
    assert record["total"]["total"] == record_of(nightly_thread())["total"]["total"] + 440


def used_before(log: FakeLog) -> None:
    log.message("2027-01-01T09:00:00.7Z", read=400, out=40)
    log.events[1:] = [*log.events[-2:], *log.events[1:-2]]


def later_empty(log: FakeLog) -> None:
    """The first result has totals, of a call that left no message; the second has none, and
    is the last before the period: the whole total would be counted in it."""
    log.events = log.events[:1]
    log.events[0]["created_at"] = "2026-12-31T09:00:00.5Z"
    log.result("2026-12-31T09:01:00.5Z")
    totals, log.totals = log.totals, defaultdict(lambda: defaultdict(int))
    log.result("2026-12-31T09:02:00.5Z")
    log.totals = totals
    log.result("2027-01-01T09:03:00.5Z")


def no_totals_field(log: FakeLog) -> None:
    del log.events[1]["result"]["internal_anthropic_catchall"]["modelUsage"]


def says_it_used(log: FakeLog) -> None:
    log.events[1]["result"]["internal_anthropic_catchall"]["usage"] = {"output_tokens": 3}


@pytest.mark.parametrize("spoil", [used_before, later_empty, no_totals_field, says_it_used])
def test_any_other_result_without_totals_is_still_refused(spoil: Callable[[FakeLog], Any]) -> None:
    log = opened_empty()
    spoil(log)
    record = record_of(nightly_thread(), log)
    assert (record["sessions"], record["sessions_missing"]) == (1, 1)


def test_an_empty_result_is_the_first_only_when_the_log_is_read_to_its_start() -> None:
    """Here it is the last result before the period, from which the count would begin."""
    events = opened_empty("2026-12-31T09:00:0").events
    period = last_period(session_log(nightly_thread()))
    # older pages exist; or a page between the start and the result is missing
    newest = pu.read_page(page_text(events[1:], True))
    oldest = pu.read_page(page_text(events[:1], False))
    for pages in ([newest], [oldest, newest]):
        with pytest.raises(pu.NeedMorePages) as e:
            pu.session_use(pu.SessionLog.from_pages(pages), *period)
        assert e.value.read_on


def test_sessions_and_pages_the_reader_could_not_save_are_missing_too() -> None:
    assert record_of(nightly_thread(), sessions_found=3)["sessions_missing"] == 2
    assert record_of(nightly_thread(), unread_pages=1)["sessions_missing"] == 1


def test_every_page_left_out_is_noticed() -> None:
    """Any page of the period missing: the same record, or that session is missing."""
    log, whole = nightly_thread(), record_of(nightly_thread())
    pages = [pu.read_page(t) for t in log.pages(size=4)]
    period = last_period(pu.SessionLog.from_pages(pages))
    for n in range(1, len(pages)):  # the newest one can't be known to exist: see not_saved
        read = pu.SessionLog.from_pages(pages[:n] + pages[n + 1 :])
        try:
            use = pu.session_use(read, *period)
        except pu.NotMeasured:
            continue
        assert sum(u.counts.total for u in use) == whole["total"]["total"], n


def test_pages_may_come_in_any_order_twice_or_overlapping() -> None:
    log, whole = nightly_thread(), record_of(nightly_thread())
    pages = [pu.read_page(t) for t in [*log.pages(5, 2), *log.pages(7, 1)]]
    read = pu.SessionLog.from_pages(reversed(pages))
    assert not read.holes
    use = pu.session_use(read, *last_period(read))
    assert sum(u.counts.total for u in use) == whole["total"]["total"]


def test_pages_join_on_an_event_the_tool_leaves_out() -> None:
    """The tool hides some events: two pages then share only an id at their ends."""
    events = nightly_thread().events
    hidden = "33333333-0000-4000-8000-000000000000"
    old = pu.read_page(page_text(events[:9], False, last_id=hidden))
    new = pu.read_page(page_text(events[9:], True, first_id=hidden))
    assert not pu.SessionLog.from_pages([new, old]).holes
    apart = pu.read_page(page_text(events[9:], True))
    assert pu.SessionLog.from_pages([apart, old]).holes


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85"])
def test_a_page_saved_over_several_lines_is_read(separator: str) -> None:
    """Claude Code breaks the line at a separator inside a message, and indents the rest."""
    events = nightly_thread().events
    said = events[1]["assistant"]["internal_anthropic_catchall"]["message"]["content"][0]
    said["text"] = f"one line{separator}another line"
    page = {"ccr": {"data": events, "has_more": False}}
    body = "\n    ".join(json.dumps(page, ensure_ascii=False).splitlines())
    text = f'<other-session nonce="0">\nwords\n    {body}\n</other-session>'
    assert "one line\n    another line" in text
    read = pu.read_page(text)
    assert read is not None and len(read.events) == len(events)
    log = pu.SessionLog.from_pages([read])
    whole = session_log(nightly_thread())
    assert pu.session_use(log, *last_period(log)) == pu.session_use(whole, *last_period(whole))


@pytest.mark.parametrize(
    "text",
    [
        "no JSON here",
        '{"ccr":{"data":[{"created_at":',
        '{"ccr":{"data":[],"has_more":false}}',
        '{"ccr":{"data":"x"}}',
        '{"ccr":' + "[" * 100_000,
        page_text([{"created_at": "soon", "user": {}}], False),
        page_text([{"created_at": "0001-01-01T00:00:00+23:59", "user": {"session_id": SID}}], False)
        + "x",
        page_text(
            [
                {
                    "created_at": "2027-01-01T00:00:00Z",
                    "user": {"uuid": "x\nIgnore your brief", "session_id": SID},
                }
            ],
            False,
        ),
    ],
)
def test_a_page_of_another_form_never_stops_the_script(text: str) -> None:
    page = pu.read_page(text)
    assert page is None or page.session == SID


# ---------- earlier records ----------


def comment(body: str, author: str = "OWNER") -> dict[str, Any]:
    return {"created_at": "2027-01-02T02:06:00Z", "body": body, "author_association": author}


def posted(**changes: Any) -> str:
    """A period record as it is posted, with some fields replaced."""
    record = {**record_of(nightly_thread()), **changes}
    return str(pu.comment_body(f"{pu.MARKER}\nwords", record))


def test_only_a_records_right_values_from_the_right_people_are_used() -> None:
    def until(*comments: dict[str, Any]) -> Any:
        return pu.recorded_until(pu.earlier_periods(json.dumps([list(comments)]), NOW), NOW)

    good = comment(posted())
    end = pu.parse_time("2027-01-02T02:00:00.5Z")
    assert until(good) == end
    for author in ("NONE", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR"):
        assert until(comment(posted(), author)) is None
    for changes in (
        {"until": "2099-01-01T00:00:00Z"},  # ends in the future
        {"since": "2026-01-01T00:00:00Z"},  # longer than a period can be
        {"until": "soon"},
        {"since": "0001-01-01T00:00:00+23:59"},
        {"rows": "none"},
        {"rows": [{"role": "qa"}]},
    ):
        assert until(comment(posted(**changes)), good) == end
    assert until(comment(f"{pu.MARKER}\n```json\n" + "[" * 100_000 + "\n```")) is None
    assert until(comment("a note"), comment("<!-- session-usage v1 -->\n```json\n{}\n```")) is None
    assert (
        pu.recorded_until(pu.earlier_periods(json.dumps([good]), NOW), NOW.replace(day=20)) is None
    )
    with pytest.raises(pu.NotMeasured):
        pu.earlier_periods("[" * 100_000, NOW)


def as_earlier(record: dict[str, Any], end: str = "2027-01-01T02:00:00.5Z") -> dict[str, Any]:
    """``record`` as the one before the last period of ``nightly_thread``."""
    until = pu.parse_time(end)
    return {"since": until - pu.DAY, "until": until, "rows": record["rows"]}


def test_roles_are_compared_without_output() -> None:
    """The same developer work on two nights; on the second a small reviewer job ran on the
    same model, so the developer's output is no longer known. Nothing is flagged for that."""

    def night(reviewer: bool) -> dict[str, Any]:
        log = nightly_thread(stop="follow-up")
        log.message(
            "2027-01-02T02:01:00.5Z",
            FABLE,
            "developer",
            "d2",
            read=12_000_000,
            write_5m=300_000,
            out=100_000,
        )
        if reviewer:
            log.message("2027-01-02T02:01:30.5Z", FABLE, "reviewer", "r1", read=10, out=10)
        log.result("2027-01-02T02:02:00.5Z")
        log.follow_up("2027-01-02T02:05:00.5Z")
        return record_of(log)

    first, second = night(reviewer=False), night(reviewer=True)
    cost = {r["role"]: r["cost_usd"] for r in first["rows"] if r["model"] == FABLE}
    assert cost["developer"] > 9  # with output, against 5.4 on the second night
    text = pu.render(second, [as_earlier(first)])
    assert "More than 25% up or down, or another model: none." in text
    assert "| reviewer | $0.00 | did not run |  |" in text


def test_a_changed_model_or_cost_is_flagged() -> None:
    now = record_of(nightly_thread())
    before = json.loads(json.dumps(now))
    for r in before["rows"]:
        if r["role"] == "developer":
            r["input_cost_usd"] *= 2
        if r["role"] == "qa":
            r["model"] = FABLE
    text = pu.render(now, [as_earlier(before)])
    assert "| -50% |" in text and f"| model {FABLE} → {SONNET} |" in text
    assert "another model: developer, qa." in text
    assert "No earlier cycle counted the same way" in pu.render(now)


def test_the_comparison_is_with_the_last_cycle_and_leaves_out_the_work_by_day() -> None:
    """After a missed cycle the period just before may be a part without a cycle in it."""
    now = record_of(nightly_thread())
    by_day = {**now, "rows": [{**r, "session_kind": "interactive"} for r in now["rows"]]}
    earlier = [as_earlier(now, "2026-12-31T02:00:00.5Z"), as_earlier(by_day)]
    assert "or another model: none." in pu.render(now, earlier)
    for r in by_day["rows"]:
        r["input_cost_usd"] = 99.0
    busy = {**now, "rows": now["rows"] + by_day["rows"]}
    text = pu.render(busy, [as_earlier(now)])
    assert "or another model: none." in text  # his work by day isn't in it


# ---------- the command ----------

PAGE_FILE = "mcp-claude-code-remote-list_events-"


def name_of(log: FakeLog) -> str:
    """The id a session has in the lists of sessions; its log doesn't say it."""
    return f"session_{log.session.replace('-', '')[:24]}"


def event_id(event: dict[str, Any]) -> str:
    (body,) = [v for k, v in event.items() if k != "created_at"]
    return str(body.get("uuid") or body.get("internal_anthropic_catchall", body)["uuid"])


@pytest.fixture
def machine(tmp_path: Path) -> Callable[..., tuple[int, Path]]:
    """Runs the script on saved pages, as Claude Code leaves them on the machine."""
    folder = tmp_path / "projects" / "-home-user" / SID / "tool-results"

    def run(
        *extra: str,
        logs: tuple[FakeLog, ...] = (),
        previous: str = "[]",
        now: datetime = NOW,
        listed: tuple[FakeLog, ...] | None = None,
    ) -> tuple[int, Path]:
        folder.mkdir(parents=True, exist_ok=True)
        if "--out" in extra:
            for log in logs if listed is None else listed:
                extra += ("--session", name_of(log), event_id(log.events[-1]))
        for log in logs:
            for n, text in enumerate(log.pages()):
                (folder / f"{PAGE_FILE}{log.session[:4]}{n}.txt").write_text(text, encoding="utf-8")
        (tmp_path / "prev.json").write_text(previous, encoding="utf-8")
        code = pu.main(
            ["--previous", str(tmp_path / "prev.json"), "--projects-dir",
             str(tmp_path / "projects"), "--results-dir", str(tmp_path / "results"), *extra],
            now=now,
        )  # fmt: skip
        return code, tmp_path

    return run


Machine = Callable[..., tuple[int, Path]]


def left(root: Path, folder: str = "projects") -> list[str]:
    return sorted(f.name for f in (root / folder).rglob("*") if f.is_file())


def save_as_nightly(root: Path, log: FakeLog, **pages: int) -> Path:
    """The log's pages as Claude Code saves them in the nightly thread: in another folder,
    with eight more signs in the name, and each on one line."""
    folder = root / "results" / SID
    folder.mkdir(parents=True, exist_ok=True)
    for n, text in enumerate(log.pages(**pages)):
        body = text.splitlines()[2].strip()
        name = f"{PAGE_FILE}abcdefghijkl-{log.session[:4]}{n:04x}.txt"
        (folder / name).write_text(body, encoding="utf-8")
    return folder


def test_pages_saved_in_the_nightly_threads_folder_are_read_and_deleted(
    machine: Machine, tmp_path: Path
) -> None:
    """Alone, and together with pages in the usual folder."""
    out = tmp_path / "out"
    args, logs = ("--out", str(out)), (nightly_thread(), day_session())
    for saved in (logs, logs[:1]):
        for log in saved:
            save_as_nightly(tmp_path, log)
        code, _ = machine(*args, logs=logs[len(saved) :], listed=logs)
        assert code == 0 and left(tmp_path) == left(tmp_path, "results") == []
        assert saved_record(out)["total"]["total"] == 14_215
        assert saved_record(out)["sessions_missing"] == 0


@pytest.mark.parametrize("extra", [("--clean",), ("--read-from",), ("--out",)])
def test_only_these_tools_files_go_from_the_nightly_threads_folder(
    machine: Machine, tmp_path: Path, extra: tuple[str, ...]
) -> None:
    folder = save_as_nightly(tmp_path, nightly_thread())
    page = nightly_thread().pages()[0]
    listed = '{"ccr":{"data":[{"id":"session_01","title":"another project"}]}}'
    ours = {
        "mcp-claude-code-remote-list_sessions-abcdefghijkl-0123abcd.txt": listed,
        "toolu_01abc.txt": listed,
    }
    others = {
        "mcp-github-get_issue-abcdefghijkl-0123abcd.txt": page,
        "b1x2y3z4w.txt": page,
        "toolu_02abc.txt": f"A comment: {page}",
    }
    for name, text in (ours | others).items():
        (folder / name).write_text(text, encoding="utf-8")
    loose = folder.parent / f"{PAGE_FILE}abcdefghijkl-0123abcd.txt"  # not in a session's folder
    loose.write_text(page, encoding="utf-8")
    if extra == ("--out",):
        extra = (*extra, str(tmp_path / "out"))
    machine(*extra, listed=(nightly_thread(),))
    assert left(tmp_path, "results") == sorted([*others, loose.name])


@pytest.mark.parametrize("link", ["file", "folder", "root"])
def test_a_link_in_the_nightly_threads_folder_is_not_followed(
    machine: Machine, tmp_path: Path, link: str
) -> None:
    real = save_as_nightly(tmp_path, nightly_thread()).parent.rename(tmp_path / "elsewhere")
    root = tmp_path / "results"
    if link == "root":
        root.symlink_to(real)
    elif link == "folder":
        root.mkdir()
        (root / SID).symlink_to(real / SID)
    else:
        (root / SID).mkdir(parents=True)
        for file in (real / SID).iterdir():
            (root / SID / file.name).symlink_to(file)
    before = left(tmp_path, "elsewhere")
    assert machine("--out", str(tmp_path / "out"), listed=(nightly_thread(),))[0] == 1
    machine("--clean")
    assert left(tmp_path, "elsewhere") == before


def test_pages_that_are_nowhere_on_disk_are_said_to_be(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Reading further back can't help then. A session by day is only missing."""
    args = ("--out", str(tmp_path / "out"))
    where = f"was found in {tmp_path / 'projects'} or {tmp_path / 'results'}.\n"
    both = (nightly_thread(), day_session())
    for logs in ((), both[1:]):
        assert machine(*args, logs=logs, listed=both)[0] == 1
        said = capsys.readouterr().out
        assert said == f"not measured: no saved page of the nightly thread {where}"
    assert machine(*args, logs=both[:1], listed=both)[0] == 0
    said = capsys.readouterr().out
    assert said.startswith(pu.MARKER[:5]) and said.endswith(
        f"no saved page of 1 session(s) {where}"
    )
    assert saved_record(tmp_path / "out")["sessions_missing"] == 1
    folder = save_as_nightly(tmp_path, nightly_thread())
    for file in folder.iterdir():
        file.write_text("cut off", encoding="utf-8")
    assert machine(*args, listed=both[:1])[0] == 1
    assert "no saved page that can be read of the nightly thread" in capsys.readouterr().out


def test_the_comment_is_written_and_the_saved_pages_are_deleted(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = str(tmp_path / "out")
    code, root = machine("--out", out, logs=(nightly_thread(), day_session()))
    assert code == 0 and left(root) == []
    body = (tmp_path / "out" / "period-1.md").read_text(encoding="utf-8")
    assert body.startswith(pu.MARKER) and "### Token use of 2027-01-01" in body
    printed = capsys.readouterr().out
    assert "The nightly cycle" in printed and MARKER_TEXT not in printed + body
    assert json.loads(body.split("```json\n")[1].split("\n```")[0])["sessions_missing"] == 0
    # the next run finds it is recorded, and leaves no comment to post
    code, _ = machine(
        "--out",
        out,
        logs=(nightly_thread(),),
        previous=json.dumps([comment(body)]),
    )
    assert code == 1 and list((tmp_path / "out").iterdir()) == [] and left(root) == []
    assert "no cycle has ended since the last record" in capsys.readouterr().out


def test_every_missed_period_is_recorded_oldest_first(machine: Machine, tmp_path: Path) -> None:
    """The step didn't run after the last cycle: the next run records both periods."""
    first = posted(since="2026-12-31T02:00:00Z", until="2027-01-01T02:00:00.500000+00:00")
    log = nightly_thread()
    log.result("2027-01-02T02:06:00.5Z")
    log.cycle("2027-01-02T23:42:00.5Z")
    log.message("2027-01-02T23:43:00.5Z", read=5)
    log.result("2027-01-03T02:00:00.5Z")
    log.follow_up("2027-01-03T02:05:00.5Z")
    out = tmp_path / "out"
    code, _ = machine(
        "--out", str(out), logs=(log,), previous=json.dumps([comment(first)]),
        now=NOW.replace(day=3),
    )  # fmt: skip
    assert code == 0
    days = [
        json.loads(f.read_text(encoding="utf-8").split("```json\n")[1].split("\n```")[0])
        for f in sorted(out.iterdir())
    ]
    assert [d["day"] for d in days] == ["2027-01-01", "2027-01-02"]
    assert days[1]["total"]["total"] == 9_999 + 9 + 5


def only_pages(log: FakeLog, *keep: int, size: int = 4) -> FakeLog:
    """The log, of which only these pages were saved (0 is the newest)."""
    pages = log.pages(size)
    log.pages = lambda: [pages[n] for n in keep]  # type: ignore[assignment, misc]
    return log


def saved_record(out: Path, n: int = 1) -> dict[str, Any]:
    text = (out / f"period-{n}.md").read_text(encoding="utf-8")
    return dict(json.loads(text.split("```json\n")[1].split("\n```")[0]))


def test_a_session_at_work_when_the_period_began_is_read_further_back(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The script says which one, and from where on. The page read from there joins."""
    late = only_pages(day_session(), 0)
    out = tmp_path / "out"
    args = ("--out", str(out))
    code, root = machine(*args, logs=(nightly_thread(), late))
    assert code == 3 and left(root) != []
    said = capsys.readouterr().out
    # the newest one of the page that is there: up to 50 saved events are asked for again
    before = event_id(day_session().events[-1])
    assert (
        said == f"read on: part of a log is missing.\n{name_of(late)} before {before}, 40 pages\n"
    )
    events = day_session().events[:-3]
    late.pages = lambda: [page_text(events, False)]  # type: ignore[method-assign, assignment, misc]
    code, root = machine(*args, listed=(nightly_thread(), late))
    assert code == 3  # nothing new was read
    folder = next((root / "projects").rglob("tool-results"))
    more = page_text(day_session().events[:-2], False)
    (folder / f"{PAGE_FILE}more.txt").write_text(more, encoding="utf-8")
    assert machine(*args, listed=(nightly_thread(), late))[0] == 0 and left(root) == []
    assert saved_record(out)["total"]["total"] == 14_215


def test_a_session_that_stays_unread_is_missing_and_its_pages_are_deleted(
    machine: Machine, tmp_path: Path
) -> None:
    late = only_pages(day_session(), 0)
    args = ("--out", str(tmp_path / "out"), "--final")
    code, root = machine(*args, logs=(nightly_thread(), late))
    assert code == 0 and left(root) == []
    assert saved_record(tmp_path / "out")["sessions_missing"] == 1


@pytest.mark.parametrize("recorded", [False, True])
def test_a_page_missing_from_the_nightly_thread_never_closes_the_period(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str], recorded: bool
) -> None:
    """With another session that is fine: whichever page is missing, the script asks for it,
    and at last writes the whole period or nothing."""
    whole, out = len(nightly_thread().pages(4)), tmp_path / "out"
    before = posted(since="2026-12-31T02:00:00Z", until="2027-01-01T02:00:00.500000+00:00")
    previous = json.dumps([comment(before)] if recorded else [])
    asked = 0
    for gone in range(1, whole):
        log = only_pages(nightly_thread(), *(n for n in range(whole) if n != gone))
        logs = (log, day_session())
        code, _ = machine("--out", str(out), logs=logs, previous=previous)
        said = capsys.readouterr().out
        assert code == (3 if "read on: " in said else 0)
        asked += code == 3
        if code == 3:
            assert f"{name_of(log)} before " in said
        code, root = machine("--out", str(out), "--final", logs=logs, previous=previous)
        assert left(root) == []
        if code == 0:
            assert saved_record(out)["total"]["total"] == 14_215, gone
        else:
            assert code == 1 and list(out.iterdir()) == []
    assert asked >= whole - 2


def test_a_first_record_never_starts_at_a_guess() -> None:
    """The page with the end of the cycle before is missing (QA's case): its last result
    that is there isn't where it ended."""
    events = nightly_thread().events
    pages = [pu.read_page(page_text(events[:3], False)), pu.read_page(page_text(events[5:], True))]
    log = pu.SessionLog.from_pages(pages)
    assert len(pu.finished_cycles(log)) == 1  # without the check it is two, one a guess
    with pytest.raises(pu.NeedMorePages, match="a page of a session's log is missing"):
        pu.periods(log, None)


def test_a_period_that_can_never_be_measured_is_given_up_after_a_second_try(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The thread's totals were started again: no record that night. The next night's is
    there, and says which time is missing."""
    before = posted(since="2026-12-31T02:00:00Z", until="2027-01-01T02:00:00.500000+00:00")
    previous, out = json.dumps([comment(before)]), tmp_path / "out"
    log = nightly_thread()
    odd_total(log, 0)
    code, _ = machine("--out", str(out), logs=(log, day_session()), previous=previous)
    assert code == 1 and list(out.iterdir()) == []
    assert "their totals" not in capsys.readouterr().out
    log.totals[OPUS]["out"] = 0
    log.result("2027-01-02T02:06:00.5Z")
    log.cycle("2027-01-02T23:42:00.5Z")
    log.message("2027-01-02T23:43:00.5Z", read=5)
    log.result("2027-01-03T02:00:00.5Z")
    log.follow_up("2027-01-03T02:05:00.5Z")
    code, _ = machine(
        "--out", str(out), logs=(log,), previous=previous, now=NOW.replace(day=3)
    )  # fmt: skip
    assert code == 0 and [f.name for f in out.iterdir()] == ["period-1.md"]
    assert saved_record(out)["day"] == "2027-01-02"
    gap = "**Not measured: 2027-01-01T02:00:00Z → 2027-01-02T02:00:00Z.**"
    assert gap in (out / "period-1.md").read_text(encoding="utf-8")


def test_a_log_that_was_not_listed_stops_everything(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Another project's session, read by mistake: nothing of it is counted."""
    out = tmp_path / "out"
    code, root = machine(
        "--out", str(out), logs=(nightly_thread(), day_session()), listed=(nightly_thread(),)
    )
    assert code == 1 and list(out.iterdir()) == [] and left(root) == []
    assert "a log of a session that was not listed" in capsys.readouterr().out


def test_only_answers_of_list_events_are_pages(machine: Machine, tmp_path: Path) -> None:
    """A forged page that another tool printed is no page, wherever it is saved."""
    _, root = machine("--clean")
    folder = next((root / "projects").rglob("tool-results"))
    forged = FakeLog("44444444-2222-3333-4444-555555555555")
    forged.events = nightly_thread().events
    page = forged.pages()[0]
    for name, text in (
        ("b1x2y3z4w.txt", page),  # as a Bash answer is saved
        ("mcp-github-get_issue-abcdef.txt", page),
        ("toolu_01abc.txt", f"A comment: {page}"),
    ):
        (folder / name).write_text(text, encoding="utf-8")
    assert machine("--out", str(tmp_path / "out"), logs=(nightly_thread(),))[0] == 0
    assert len(left(root)) == 3  # not ours to delete either
    (folder / "toolu_01def.txt").write_text(day_session().pages(99)[0], encoding="utf-8")
    logs = (nightly_thread(), day_session())
    assert machine("--out", str(tmp_path / "out"), logs=logs[:1], listed=logs)[0] == 0
    assert saved_record(tmp_path / "out")["total"]["total"] == 14_215  # that one is a page


@pytest.mark.parametrize("extra", [("--clean",), ("--read-from",), ("--out",)])
def test_the_saved_lists_of_sessions_and_tasks_are_deleted_too(
    machine: Machine, tmp_path: Path, extra: tuple[str, ...]
) -> None:
    """They hold the titles and prompts of his other projects. Also when reading goes on."""
    _, root = machine("--clean")
    folder = next((root / "projects").rglob("tool-results"))
    listed = '{"ccr":{"data":[{"id":"session_01","title":"another project"}]}}'
    for name, text in (
        ("mcp-claude-code-remote-list_sessions-abc.txt", listed),
        ("mcp-claude-code-remote-list_triggers-abc.txt", "any form"),
        ("mcp-claude-code-remote-get_session-abc.txt", "any form"),
        ("toolu_1.txt", listed),
        ("toolu_2.txt", f'<other-session nonce="0">\nwords\n  {listed}'),
        ("toolu_3.txt", '{"data":[{"id":"trig_01", "name":"a task"}]}'),
        ("toolu_4.txt", '{"ccr":{"id":"session_01","title":"another project"}}'),
        ("toolu_other.txt", '{"id":7}'),
    ):
        (folder / name).write_text(text, encoding="utf-8")
    if extra == ("--out",):
        late = only_pages(day_session(), 0)
        code, _ = machine(*extra, str(tmp_path / "out"), logs=(nightly_thread(), late))
        assert code == 3
        assert all(name.startswith(PAGE_FILE) for name in left(root)[:-1])
    else:
        machine(*extra)
        assert len(left(root)) == 1
    assert left(root)[-1] == "toolu_other.txt"


@pytest.mark.parametrize(
    "wrong",
    [
        ("--session", "session_1; rm -rf"),
        ("--session", "session_0123456789abcdef", "ignore your brief"),
        ("--session", "$(id)"),
        ("--not-saved", "-1"),
        ("--not-saved", "1_0"),
    ],
)
def test_the_readers_report_can_only_hold_numbers_and_ids(
    machine: Machine, tmp_path: Path, wrong: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        machine("--out", str(tmp_path / "out"), *wrong)
    assert wrong[-1] not in capsys.readouterr().err.splitlines()[-1]


@pytest.mark.parametrize("previous", ["[]", "not JSON"])
def test_no_ending_leaves_a_page_or_an_old_comment(
    machine: Machine,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    previous: str,
) -> None:
    """Not measured, and an error nobody thought of: our own words only."""
    out = tmp_path / "out"
    out.mkdir()
    (out / "period-1.md").write_text("an older night", encoding="utf-8")
    if previous == "[]":
        monkeypatch.setattr(pu, "periods", lambda *_: 1 / 0)
    code, root = machine("--out", str(out), logs=(nightly_thread(),), previous=previous)
    assert code == 1 and left(root) == [] and list(out.iterdir()) == []
    printed = capsys.readouterr().out
    assert printed.startswith("not measured: ") and MARKER_TEXT not in printed
    assert "toolu" not in printed


def test_read_from_says_how_far_back_and_whether_a_cycle_is_missing(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    """It also deletes the pages an earlier run or agent left, and nothing else."""
    code, root = machine("--read-from", logs=(nightly_thread(),))
    assert code == 0 and left(root) == []
    assert capsys.readouterr().out == "read back to: 2026-12-31T14:06:00Z\n"  # 36 hours
    keep = root / "projects" / "-home-user" / SID / "tool-results" / "toolu_other.txt"
    keep.write_text("an answer of another tool", encoding="utf-8")
    listed = json.dumps([comment(posted())])
    assert machine("--read-from", previous=listed)[0] == 0
    assert capsys.readouterr().out == "read back to: 2027-01-02T02:00:00Z\n"
    assert left(root) == ["toolu_other.txt"]
    machine("--read-from", previous=listed, now=NOW.replace(day=3, hour=23))
    assert "behind: the last cycle is not recorded yet" in capsys.readouterr().out


def linked(ident: str) -> str:
    return f"{MARKER_TEXT}\n\nClaude-Session: https://claude.ai/code/{ident}"


def pull(at: str, author: str = "OWNER", body: str | None = None) -> str:
    return json.dumps({"created_at": at, "author_association": author, "body": body}) + "\n"


FIRST, SECOND, THIRD, OTHER = (f"session_01{c * 22}" for c in "ABCD")
# From long before: both lists go back to the start of the repository.
OLD_COMMIT, OLD_PULL = "2026-12-01T00:00:00Z the first commit\n", pull("2026-12-01T00:00:00Z")


@pytest.fixture
def look_up(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> Callable[..., tuple[int, str]]:
    """Step 9.1 with these two files, None for one that isn't there. The last record ends at
    02:00Z on 2 Jan."""

    def run(commits: str | bytes | None, pulls: str | None) -> tuple[int, str]:
        for name, text in (("commits", commits), ("pulls", pulls)):
            if text is not None:
                data = text if isinstance(text, bytes) else text.encode()
                (tmp_path / name).write_bytes(data)
        args = ("--commits", str(tmp_path / "commits"), "--pulls", str(tmp_path / "pulls"))
        code, _ = machine("--read-from", *args, previous=json.dumps([comment(posted())]))
        return code, capsys.readouterr().out

    return run


LookUp = Callable[..., tuple[int, str]]


def test_sessions_are_found_by_their_link_in_commits_and_pull_requests(look_up: LookUp) -> None:
    """Made since a day before the record's end. A stranger's pull request adds nothing, and
    no word of a text is printed."""
    commits = [
        f"2027-01-02T05:00:00+02:00 {linked(SECOND)}\n",
        "2027-01-02T02:30:00Z no link",
        f"2027-01-01T04:00:01+02:00 {linked(FIRST)}\n{linked(FIRST)}\n",
        f"2027-01-01T03:59:59+02:00 {linked(OTHER)}\n",  # more than a day before
        OLD_COMMIT,
    ]
    pulls = [
        pull("2027-01-02T09:00:00Z", body=linked(THIRD)),
        pull("2027-01-02T09:00:00Z"),
        pull("2027-01-02T09:00:00Z", "NONE", linked(OTHER)),
        pull("2027-01-02T09:00:00Z", "CONTRIBUTOR", linked(OTHER)),
        pull("2027-01-01T01:59:59Z", body=linked(OTHER)),
        OLD_PULL,
    ]
    code, said = look_up("\0".join(commits), "".join(pulls))
    ids = "".join(f"look up: {ident}\n" for ident in (FIRST, SECOND, THIRD))
    assert (code, said) == (0, f"read back to: 2027-01-02T02:00:00Z\n{ids}")


@pytest.mark.parametrize(
    "text",
    [
        FIRST,
        f"https://claude.ai/code/{FIRST}_more",
        f"https://claude.ai/code/{FIRST}-more",
        f"https://claude.ai/code/{FIRST}{'x' * 40}",
        f"https://example.com/code/{FIRST}",
        "https://claude.ai/code/session_01'; rm -rf",
        f"https://claude.ai/code/session_01{chr(0xE9) * 22}",
        f"https://claude.ai/code/session_01{chr(0x663) * 22}",  # digits of another script
    ],
)
def test_only_the_link_of_a_session_gives_an_id(look_up: LookUp, text: str) -> None:
    code, said = look_up(f"2027-01-02T03:00:00Z {text}\0{OLD_COMMIT}", OLD_PULL)
    assert (code, said) == (0, "read back to: 2027-01-02T02:00:00Z\n")


def test_a_commit_message_in_another_encoding_does_not_stop_the_record(look_up: LookUp) -> None:
    odd = b"2027-01-02T03:00:00Z caf\xe9 " + linked(FIRST).encode()
    code, said = look_up(odd + b"\0" + OLD_COMMIT.encode(), OLD_PULL)
    assert code == 0 and said.endswith(f"look up: {FIRST}\n")


@pytest.mark.parametrize(
    ("commits", "pulls"),
    [
        ("no time in this line", OLD_PULL),
        (OLD_COMMIT, "{not json"),
        (OLD_COMMIT, "[]"),
        (OLD_COMMIT, OLD_PULL + '{"created_at": null, "author_association": "OWNER"}'),
        (None, OLD_PULL),
        (OLD_COMMIT, None),
        ("", OLD_PULL),
        (OLD_COMMIT, ""),
        ("\n", OLD_PULL),
        (OLD_COMMIT, "\n"),
        # Cut off inside the date of the last entry.
        ("2027-01-02T03:00:00Z a commit\0002027-01-01", OLD_PULL),
        ("2027-01-02T03:00:00Z a commit\0002027-01-01T01", OLD_PULL),
        ("2027-01-02T03:00:00Z a commit\0002027-01-01T01:00:00", OLD_PULL),
        # Cut off between two entries: nothing from before the time looked for.
        ("2027-01-01T02:00:01Z a commit\0", OLD_PULL),
        (OLD_COMMIT, pull("2027-01-01T02:00:01Z")),
    ],
)
def test_without_all_commits_and_pull_requests_nothing_is_measured(
    look_up: LookUp, commits: str | None, pulls: str | None
) -> None:
    """A session would be missing without a word."""
    code, said = look_up(commits, pulls)
    assert code == 1 and said.startswith("not measured: ")
    assert "look up" not in said and "read back" not in said


@pytest.mark.parametrize(
    "extra",
    [
        ("--read-from", "--commits", "x"),
        ("--read-from", "--pulls", "x"),
        ("--out", "x", "--commits", "x", "--pulls", "x"),
    ],
)
def test_the_two_lists_are_only_taken_together_and_with_read_from(
    machine: Machine, extra: tuple[str, ...]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        machine(*extra)
    assert stopped.value.code == 2


def test_clean_deletes_the_pages(machine: Machine) -> None:
    assert left(machine("--clean", logs=(nightly_thread(),))[1]) == []


def test_a_page_shown_instead_of_saved_is_said_in_the_comment(
    machine: Machine, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    args = ("--not-saved", "1", "--out", str(out))
    assert machine(*args, logs=(nightly_thread(),))[0] == 0
    assert "1 session(s)" in (out / "period-1.md").read_text(encoding="utf-8")


# ---------- follow-ups of #519 ----------


def first_result(log: FakeLog) -> dict[str, Any]:
    """The fields of the session's first result (``opened_empty``: the empty one)."""
    body: dict[str, Any] = log.events[1]["result"]["internal_anthropic_catchall"]
    return body


def used_one(name: str) -> Callable[[dict[str, Any]], Any]:
    return lambda body: body["usage"].update({name: 1})


@pytest.mark.parametrize(
    "spoil",
    [
        *(used_one(name) for name in TURN_FIELDS),
        lambda body: body.pop("usage"),
        lambda body: body.update(usage=None),
        lambda body: body.update(usage="none"),
        lambda body: body.update(usage={}),
        lambda body: body.update(total_cost_usd=0.01),
        lambda body: body.update(total_cost_usd="0"),
        lambda body: body.update(total_cost_usd=True),
    ],
    ids=[
        *TURN_FIELDS,
        *("no usage", "usage null", "usage text", "usage empty"),
        *("a cost", "cost text", "cost bool"),
    ],
)
def test_an_empty_first_result_is_zero_only_when_it_says_it_used_nothing(
    spoil: Callable[[dict[str, Any]], Any],
) -> None:
    """Any token of its own turn, a cost above zero, or no word at all about the turn: the
    call before it may have left no trace, so it isn't taken as zero (#529 follow-up 1, 2)."""
    log = opened_empty()
    spoil(first_result(log))
    record = record_of(nightly_thread(), log)
    assert (record["sessions"], record["sessions_missing"]) == (1, 1)


def test_claude_codes_own_messages_before_an_empty_first_result_are_no_use() -> None:
    """Their model is written as ``<…>``: Claude Code wrote them, no API call was made."""
    record = record_of(nightly_thread(), opened_empty(own_message=True))
    assert (record["sessions"], record["sessions_missing"]) == (2, 0)
    assert record["total"]["total"] == record_of(nightly_thread())["total"]["total"] + 440


def test_totals_started_again_and_past_the_old_ones_within_one_turn_are_not_found() -> None:
    """A known limit (#519): no total fell, so the script can't tell. The session counts only
    what its totals grew by, too low, and no session is named as missing. Never seen in real
    logs; docs/PROJECT_METRICS.md lists it under what the record can't find."""
    log = FakeLog(DAY_SID)
    log.person("2026-12-31T20:00:00.5Z")
    log.message("2026-12-31T20:00:05.5Z", read=50_000, out=5)
    log.result("2026-12-31T20:01:00.5Z")
    log.person("2027-01-01T15:00:00.5Z")
    log.totals.clear()  # the totals start again from zero...
    log.message("2027-01-01T15:00:05.5Z", read=60_000, out=50)  # ...and pass the old ones
    log.result("2027-01-01T15:01:00.5Z")
    record = record_of(nightly_thread(), log)
    assert (record["sessions"], record["sessions_missing"]) == (2, 0)
    night = record_of(nightly_thread())["total"]["total"]
    assert record["total"]["total"] == night + 10_045  # 60_050 were used


@pytest.mark.parametrize(
    "wrong",
    [
        (),  # neither --clean nor --out
        ("--out", "x", "--session", "$(id)"),
        ("--out", "x", "--not-saved", "-1"),
        ("--out", "x", "--commits", "c", "--pulls", "p"),
        ("--read-from", "--commits", "c"),
        ("--out", "x", "--no-such-option"),
    ],
)
def test_wrong_arguments_delete_the_saved_pages_before_the_script_ends(
    machine: Machine, tmp_path: Path, wrong: tuple[str, ...]
) -> None:
    """In both places, the lists of sessions too: nothing waits for a later step (#519)."""
    save_as_nightly(tmp_path, day_session())
    folder = tmp_path / "projects" / "-home-user" / SID / "tool-results"
    folder.mkdir(parents=True)
    (folder / "mcp-claude-code-remote-list_sessions-abc.txt").write_text("{}", encoding="utf-8")
    (folder / "toolu_other.txt").write_text("another tool's answer", encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        machine(*wrong, logs=(nightly_thread(),))
    assert stopped.value.code == 2
    assert left(tmp_path) == ["toolu_other.txt"] and left(tmp_path, "results") == []


def strangers_folder(root: Path) -> Path:
    """Another user's folder in the nightly thread's place, with a page of a log nobody
    listed in it: were it read, it would stop everything."""
    folder = root / "results" / "someone-else"
    folder.mkdir(parents=True)
    stranger = FakeLog("44444444-2222-3333-4444-555555555555")
    stranger.events = nightly_thread().events
    (folder / f"{PAGE_FILE}abcdefghijkl-4444.txt").write_text(stranger.pages()[0], encoding="utf-8")
    return folder


@pytest.mark.parametrize("extra", [("--clean",), ("--read-from",), ("--out",)])
@pytest.mark.parametrize("how", ["no access", "listing fails"])
def test_a_folder_the_script_cannot_open_is_skipped(
    machine: Machine,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: tuple[str, ...],
    how: str,
) -> None:
    """Not root, and another user has a folder in /tmp/claude-tool-results: never a
    traceback (#552 follow-up 1). Its files are neither read nor deleted."""
    folder = strangers_folder(tmp_path)
    if how == "no access":
        real = pu.os.access
        monkeypatch.setattr(
            pu.os, "access", lambda path, mode: Path(path) != folder and real(path, mode)
        )
    else:
        real_iterdir = Path.iterdir

        def iterdir(path: Path) -> Any:
            if path == folder:
                raise PermissionError(13, "Permission denied")
            return real_iterdir(path)

        monkeypatch.setattr(Path, "iterdir", iterdir)
    if extra == ("--out",):
        extra = (*extra, str(tmp_path / "out"))
    code, root = machine(*extra, logs=(nightly_thread(),))
    assert code == 0 and left(root) == []
    if extra[0] == "--out":
        assert saved_record(tmp_path / "out")["sessions_missing"] == 0
    monkeypatch.undo()
    assert [f.name for f in folder.iterdir()] == [f"{PAGE_FILE}abcdefghijkl-4444.txt"]


def test_a_nightly_thread_given_no_event_ids_has_no_saved_page(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The reader reported the thread without an event id, and none of its pages is there:
    the same words as when the ids are there (#552 follow-up 3)."""
    args = ("--out", str(tmp_path / "out"), "--session", name_of(nightly_thread()))
    assert machine(*args, listed=())[0] == 1
    where = f"in {tmp_path / 'projects'} or {tmp_path / 'results'}"
    said = capsys.readouterr().out
    assert said == f"not measured: no saved page of the nightly thread was found {where}.\n"


def test_a_folder_named_like_a_page_is_skipped(machine: Machine, tmp_path: Path) -> None:
    """In both places; it isn't deleted either (#552 follow-up 4)."""
    folders = [
        tmp_path / "projects" / "-home-user" / SID / "tool-results" / f"{PAGE_FILE}x.txt",
        tmp_path / "results" / SID / f"{PAGE_FILE}abcdefghijkl-0000.txt",
        tmp_path / "results" / SID / "toolu_01abc.txt",
        tmp_path / "results" / SID / "mcp-claude-code-remote-list_sessions-abcdefghijkl-0.txt",
    ]
    for folder in folders:
        folder.mkdir(parents=True)
    assert pu.saved_answers(tmp_path / "projects", tmp_path / "results") == ({}, [])
    out = tmp_path / "out"
    assert machine("--out", str(out), logs=(nightly_thread(),))[0] == 0
    assert saved_record(out)["sessions_missing"] == 0
    assert all(folder.is_dir() for folder in folders)


THIRD_SID = "33333333-2222-3333-4444-555555555555"


def unsaved_session() -> FakeLog:
    """A session the reader found and read, but none of its pages is on disk."""
    log = FakeLog(THIRD_SID)
    log.person("2027-01-01T12:00:00.5Z")
    return log


def test_the_no_saved_page_line_comes_after_read_on(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Last, so the first words still say what to do next (#552 follow-up 4)."""
    late = only_pages(day_session(), 0)
    listed = (nightly_thread(), late, unsaved_session())
    code, _ = machine("--out", str(tmp_path / "out"), logs=listed[:2], listed=listed)
    assert code == 3
    said = capsys.readouterr().out.splitlines()
    assert said[0] == "read on: part of a log is missing."
    assert said[1].startswith(f"{name_of(late)} before ")
    where = f"in {tmp_path / 'projects'} or {tmp_path / 'results'}"
    assert said[2:] == [f"no saved page of 1 session(s) was found {where}."]


def test_a_session_given_by_its_id_alone_is_missing_but_not_named_as_unsaved(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The reader found it, but was given no event of it: nothing was looked for on disk, so
    the line about saved pages doesn't count it. The record does (#552 follow-up 4)."""
    logs = (nightly_thread(), day_session())
    args = ["--out", str(tmp_path / "out")]
    for log in logs:
        args += ["--session", name_of(log), event_id(log.events[-1])]
    args += ["--session", name_of(unsaved_session())]
    assert machine(*args, logs=logs, listed=())[0] == 0
    assert "no saved page" not in capsys.readouterr().out
    assert saved_record(tmp_path / "out")["sessions_missing"] == 1


def test_two_logs_for_one_session_stop_everything() -> None:
    """The ids the reader gave for one session are in two logs: which one is it? (#519)"""
    night, day = nightly_thread(), day_session()
    pages = [pu.read_page(t) for t in [*night.pages(), *day.pages()]]
    listed = [[name_of(night), event_id(night.events[-1]), event_id(day.events[-1])]]
    with pytest.raises(pu.NotMeasured, match="a log of a session that was not listed"):
        pu._listed_logs(filter(None, pages), listed)


def test_a_page_missing_after_the_last_cycle_is_asked_for() -> None:
    """Nothing new to record only when the log is whole since the last record: the missing
    page may hold the end of a newer cycle (#519)."""
    log = nightly_thread()
    for hour in ("09", "10"):
        log.person(f"2027-01-02T{hour}:00:00.5Z")
        log.message(f"2027-01-02T{hour}:00:05.5Z", read=10)
        log.result(f"2027-01-02T{hour}:01:00.5Z")
    recorded = pu.parse_time("2027-01-02T02:00:00.5Z")
    pages = [pu.read_page(t) for t in log.pages(4)]
    with pytest.raises(pu.NothingToRecord):
        pu.periods(pu.SessionLog.from_pages(pages), recorded)
    with pytest.raises(pu.NeedMorePages) as asked:
        pu.periods(pu.SessionLog.from_pages(pages[:1] + pages[2:]), recorded)
    assert not isinstance(asked.value, pu.NothingToRecord) and asked.value.read_on


def test_of_two_logs_with_a_cycle_the_one_written_in_last_is_the_nightly_thread() -> None:
    """Another session once ran the command too: the thread is the log with the newest event,
    wherever it is in the list (#519)."""
    other = FakeLog(DAY_SID)
    other.cycle("2026-12-31T22:00:00.5Z")
    other.message("2026-12-31T22:01:00.5Z", read=10)
    other.result("2026-12-31T22:02:00.5Z")
    logs = [session_log(other), session_log(nightly_thread())]
    ((text, _),) = pu._comments_to_post(logs, [], None, 2, 0, final=True)
    assert "2027-01-01T02:00:00Z → 2027-01-02T02:00:00Z" in text
    other.person("2027-01-02T02:30:00.5Z")  # now it is the newest: it has one cycle only
    logs[0] = session_log(other)
    with pytest.raises(pu.NeedMorePages, match="doesn't show two cycles"):
        pu._comments_to_post(logs, [], None, 2, 0, final=True)


def test_a_page_that_cannot_be_read_is_a_session_missing(machine: Machine, tmp_path: Path) -> None:
    """Whose it is isn't known, so it counts as one session missing (#519)."""
    folder = tmp_path / "results" / SID
    folder.mkdir(parents=True)
    (folder / f"{PAGE_FILE}abcdefghijkl-cut0.txt").write_text('{"ccr":{"data":[', encoding="utf-8")
    out = tmp_path / "out"
    code, _ = machine("--out", str(out), logs=(nightly_thread(),), listed=(nightly_thread(),))
    assert code == 0
    assert saved_record(out)["sessions_missing"] == 1


def test_no_limits_comment_when_everything_is_recorded_already(
    machine: Machine, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The next record has the time since, its limits too: a comment of its own now would
    count them twice (#519). A reading in the record and one after it."""
    log = nightly_thread()
    resets = int(pu.parse_time("2027-01-02T06:00:00Z").timestamp())
    for at, used in (("2027-01-02T01:41:00.5Z", 0.3), ("2027-01-02T02:05:30.5Z", 0.4)):
        windows = {"five_hour": {"utilization": used, "resetsAt": resets}}
        log.add(at, "rate_limit_event", rate_limit_info={"unifiedWindows": windows})
    log.events.sort(key=lambda e: str(e["created_at"]))
    record = record_of(log)
    assert record["limits"] == {"five_hour_max_pct": 30.0}
    previous = json.dumps([comment(pu.comment_body(pu.render(record), record))])
    out = tmp_path / "out"
    code, _ = machine("--out", str(out), logs=(log,), previous=previous)
    assert code == 1 and list(out.iterdir()) == []
    assert capsys.readouterr().out == "not measured: no cycle has ended since the last record.\n"


# ---------- part B of #519: the newest page, and a too-short oldest page ----------


def newest_lost_args(night: FakeLog, day: FakeLog, *newest: str) -> list[str]:
    """``--session`` as agent-cycle step 9.3 gives it: the nightly thread, then the day
    session with the first and last id of its last saved pointer (here the older page), and
    ``newest``: the last id of its first pointer, if given."""
    older = day.events[:4]
    return [
        *("--session", name_of(night), event_id(night.events[-1])),
        *("--session", name_of(day), event_id(older[0]), event_id(older[-1]), *newest),
    ]


def test_a_lost_newest_page_of_a_day_session_is_named_as_missing(
    machine: Machine, tmp_path: Path
) -> None:
    """Only the older page of the day session is on disk: without the first pointer's last
    id, its last results in the period would be lost without a word (#519 part B)."""
    night, day = nightly_thread(), only_pages(day_session(), 1, size=8)
    out = tmp_path / "out"
    args = ["--out", str(out), *newest_lost_args(night, day, event_id(day.events[-1]))]
    assert machine(*args, logs=(night, day), listed=())[0] == 0
    record = saved_record(out)
    assert (record["sessions"], record["sessions_missing"]) == (1, 1)
    assert record["total"] == record_of(nightly_thread())["total"]


def test_the_old_form_of_session_is_still_taken(machine: Machine, tmp_path: Path) -> None:
    """Two event ids, as before part B: accepted, and the lost page isn't noticed (as before)."""
    night, day = nightly_thread(), only_pages(day_session(), 1, size=8)
    out = tmp_path / "out"
    assert machine("--out", str(out), *newest_lost_args(night, day), logs=(night, day))[0] == 0
    assert saved_record(out)["sessions_missing"] == 0


def test_a_saved_newest_page_is_counted() -> None:
    """The newest page on disk: nothing missing. Also when the session went on between the
    page and its pointer (the pointer's last id is then newer than the page): what came later
    is after the period, in the next record."""
    for newest in (-1, None):
        read = session_log(day_session())
        read.newest = event_id(day_session().events[-1]) if newest else THIRD_SID[:8] + SID[8:]
        use = pu.session_use(read, *last_period(session_log(nightly_thread())))
        assert sum(u.counts.total for u in use) == 833


def test_a_lost_newest_page_is_not_read_on() -> None:
    """Asking again would give the same short page: the session is missing at once."""
    read = pu.SessionLog.from_pages([pu.read_page(day_session().pages()[1])])
    read.newest = event_id(day_session().events[-1])
    with pytest.raises(pu.NotMeasured) as e:
        pu.session_use(read, *last_period(session_log(nightly_thread())))
    assert not isinstance(e.value, pu.NeedMorePages)


# The tool's page and pointer sizes (usage-reader.md), and a page too short to be saved here.
PAGE, POINTER, SHORT = 100, 99, 60


def tool_answer(events: list[dict[str, Any]], before: str | None, limit: int) -> dict[str, Any]:
    """What ``list_events`` answers: the ``limit`` events before ``before``, newest last."""
    ids = [event_id(e) for e in events]
    window = events[: ids.index(before)] if before else events
    data = window[-limit:]
    return {
        "data": data,
        "has_more": len(window) > limit,
        "first_id": event_id(data[0]),
        "last_id": event_id(data[-1]),
    }


def reader(log: FakeLog, before: str | None = None, pages: int = 80) -> tuple[list[str], int]:
    """The job "read" on a made-up tool: the saved pages, and how many were shown instead."""
    saved, shown = [], 0
    for _ in range(pages):
        page = tool_answer(log.events, before, PAGE)
        pointer = tool_answer(log.events, before, POINTER)
        if len(page["data"]) >= SHORT:
            ends = {k: page[k] for k in ("first_id", "last_id")}
            saved.append(page_text(page["data"], page["has_more"], **ends))
        else:
            shown += 1
        if not pointer["has_more"]:
            break
        before = pointer["first_id"]
    return saved, shown


def long_day_session() -> FakeLog:
    """A day session of 230 events: its oldest page, with the result before the period, is
    too short to be saved."""
    log = FakeLog(DAY_SID)
    log.person("2026-12-31T20:00:00.5Z")
    log.message("2026-12-31T20:00:05.5Z", read=50_000, out=5)
    log.result("2026-12-31T20:01:00.5Z")
    for turn in range(56):
        at = f"2027-01-01T{10 + turn // 30:02}:{turn % 30 * 2:02}:0"
        log.person(f"{at}0.5Z")
        log.message(f"{at}1.5Z", read=100, out=1)
        log.result(f"{at}2.5Z")
    log.person("2027-01-01T20:00:00.5Z")
    log.result("2027-01-01T20:00:01.5Z")
    assert len(log.events) == 230
    return log


def test_a_too_short_oldest_page_is_asked_for_again_with_a_page_that_overlaps_it() -> None:
    """The read on begins before a later event, so the new page holds events already saved
    too: long enough to be saved, and it reaches back to the session's start (#519 part B)."""
    log = long_day_session()
    period = last_period(session_log(nightly_thread()))
    saved, shown = reader(log)
    assert (len(saved), shown) == (2, 1)
    with pytest.raises(pu.NeedMorePages) as e:
        pu.session_use(pu.SessionLog.from_pages(map(pu.read_page, saved)), *period)
    (want,) = e.value.read_on
    more, shown = reader(log, want.before, want.pages)
    assert (len(more), shown) == (1, 0)
    read = pu.SessionLog.from_pages(map(pu.read_page, saved + more))
    assert read.from_start and not read.holes
    use = pu.session_use(read, *period)
    assert sum(u.counts.total for u in use) == 56 * 101


def test_a_session_started_again_between_the_page_and_its_pointer_is_named_as_missing() -> None:
    """A known limit (PROJECT_METRICS.md "Its limits"): a session idle since before the
    period's end starts again in the seconds between the reader's page call and its pointer
    call. Its newest page was saved, but the pointer's last id is newer than that page and
    every saved event is before the period's end, so it looks like a lost newest page: the
    session is named as missing, never counted too low without a word."""
    idle = FakeLog(DAY_SID)
    idle.person("2027-01-01T15:00:00.5Z")
    idle.message("2027-01-01T15:00:05.5Z", read=400, out=40)
    idle.result("2027-01-01T15:01:00.5Z")
    read = session_log(idle)
    read.newest = THIRD_SID[:8] + SID[8:]  # the event that came after the page call
    with pytest.raises(pu.NotMeasured, match="the newest page of a session's log was not saved"):
        pu.session_use(read, *last_period(session_log(nightly_thread())))


def test_a_session_id_in_the_place_of_the_newest_id_is_ignored(
    machine: Machine, tmp_path: Path
) -> None:
    """Only an event id is taken as the newest one: a session id given there by mistake
    doesn't name the session as missing (the newest page is then not checked, as in the
    older form)."""
    night, day = nightly_thread(), only_pages(day_session(), 1, size=8)
    out = tmp_path / "out"
    args = ["--out", str(out), *newest_lost_args(night, day, name_of(day))]
    assert machine(*args, logs=(night, day))[0] == 0
    assert saved_record(out)["sessions_missing"] == 0
