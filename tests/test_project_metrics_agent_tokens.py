"""Agent tokens: the usage records, their collector source and the dashboard (#381).

Everything here is synthetic: small transcripts in the shape Claude Code writes them (the
helpers of ``tests/test_night_usage.py``), turned into records by the real
``scripts/night_usage.py`` and posted on a fake GitHub (``tests/fake_github.py``). No real
transcript or record is read. The database tests run on a local throwaway Postgres
(``TEST_DATABASE_URL``) and are skipped without it.
"""

# S608: the SQL here is built from the test's own constants, never from outside input.
# ruff: noqa: S608

import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest

from baby_sleep import tuning
from baby_sleep.project_metrics.agent_tokens import (
    EVENT_LOG,
    KIND_OF_RECORD,
    RECORDS_ISSUE,
    AgentTokensRow,
    AgentTokensSource,
    UsageRecord,
    counted_records,
    label,
    model_label,
    record_from_comment,
)
from baby_sleep.project_metrics.collector import Collector, recompute_window, source_window
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR, DATA_SOURCE_NAME
from baby_sleep.project_metrics.schema import (
    METRICS_SCHEMA,
    apply_schema,
    environment_problems,
    label_value_problems,
    metrics_columns,
    privacy_problems,
)
from tests.fake_github import FakeGitHub
from tests.metrics_db import Logins, dashboard_panels, needs_postgres
from tests.test_night_usage import (
    TokenCounts,
    assistant,
    night_log,
    nu,
    record_of,
    write_jsonl,
)

SESSION_MARKER = "<!-- session-usage v1 -->"

DASHBOARD = DASHBOARDS_DIR / "agent-tokens.json"
TABLE = f"{METRICS_SCHEMA}.agent_tokens"
TODAY = date(2026, 12, 20)
FIRST_DAY, LAST_DAY = recompute_window(TODAY)
OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"
NIGHT_SESSION = "aaaaaaaa-0000-4000-8000-000000000001"
DAY_SESSION = "bbbbbbbb-0000-4000-8000-000000000002"


def session_files(
    root: Path, session: str, main_at: str, agents: dict[str, tuple[str, str, TokenCounts]]
) -> Path:
    """A synthetic session: a main transcript with one opus message (1,000 cache read, 100
    output) at ``main_at``, and one subagent per entry of ``agents``:
    role -> (time, model, token counts). Returns the main transcript's path."""
    main = root / "proj" / f"{session}.jsonl"
    write_jsonl(main, [assistant(f"{session}-main", main_at, OPUS, read=1000, out=100)])
    for number, (role, (at, model, counts)) in enumerate(agents.items()):
        sub = root / "proj" / session / "subagents" / f"agent-a{number}.jsonl"
        write_jsonl(sub, [assistant(f"{session}-{role}", at, model, **counts)])
        meta = {"agentType": role, "description": f"synthetic task of {role}", "model": model}
        sub.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return main


def night_comment(root: Path, since: str, until: str) -> str:
    """The comment the nightly cycle posts for the transcripts under ``root``."""
    messages = nu.read_transcripts(root).messages
    record = nu.summarize(messages, nu.parse_time(since), nu.parse_time(until), 1, 2)
    return str(nu.comment_body(nu.render(record), record))


def session_comment(transcript: Path) -> str:
    """The comment of one interactive session's record."""
    record = nu.session_record(nu.read_session(transcript), transcript.stem)
    return str(nu.comment_body(nu.render_session(record), record))


@pytest.fixture
def night(tmp_path: Path) -> str:
    """A nightly cycle that started on 17 Dec at 23:42 UTC: orchestrator and developer on
    opus, qa on sonnet."""
    session_files(
        tmp_path / "night",
        NIGHT_SESSION,
        "2026-12-17T23:42:10Z",
        {
            "developer": (
                "2026-12-17T23:50:00Z",
                OPUS,
                {"inp": 10, "read": 5000, "write_5m": 400, "out": 300, "thinking": 120},
            ),
            "qa": ("2026-12-18T00:30:00Z", SONNET, {"read": 4000, "out": 100}),
        },
    )
    return night_comment(tmp_path / "night", "2026-12-17T23:42:00Z", "2026-12-18T01:00:00Z")


@pytest.fixture
def interactive(tmp_path: Path) -> str:
    """An interactive session on 18 Dec: orchestrator on opus, a reviewer on sonnet."""
    main = session_files(
        tmp_path / "day",
        DAY_SESSION,
        "2026-12-18T10:00:00Z",
        {"reviewer": ("2026-12-18T10:20:00Z", SONNET, {"read": 3000, "out": 200})},
    )
    return session_comment(main)


def source_for(*comments: str | tuple[str, str]) -> tuple[AgentTokensSource, FakeGitHub]:
    github = FakeGitHub()
    github.issue_comments[RECORDS_ISSUE] = list(comments)
    return AgentTokensSource(github.client()), github


def rows_of(*comments: str | tuple[str, str]) -> list[AgentTokensRow]:
    return source_for(*comments)[0].rows(FIRST_DAY, LAST_DAY)


def keys(rows: list[AgentTokensRow]) -> list[tuple[str, str, str, str, int]]:
    return [(str(r.day), r.session_kind, r.role, r.model, r.total_tokens) for r in rows]


# ---------- records to rows ----------


def test_a_nightly_and_an_interactive_record_give_rows_per_day_kind_role_and_model(
    night: str, interactive: str
) -> None:
    rows = rows_of(night, "a person's note, no record", interactive)
    assert keys(rows) == [
        ("2026-12-17", "nightly", "developer", OPUS, 5710),
        ("2026-12-17", "nightly", "orchestrator", OPUS, 1100),
        ("2026-12-18", "interactive", "orchestrator", OPUS, 1100),
        ("2026-12-18", "interactive", "reviewer", SONNET, 3200),
        # the same cycle, after midnight: on the day the messages were sent (#496)
        ("2026-12-18", "nightly", "qa", SONNET, 4100),
    ]
    developer = rows[0]
    assert developer.model_dump() == {
        "day": date(2026, 12, 17),
        "session_kind": "nightly",
        "role": "developer",
        "model": OPUS,
        "messages": 1,
        "input_tokens": 10,
        "cache_read_tokens": 5000,
        "cache_write_tokens": 400,
        "output_tokens": 300,
        "thinking_tokens": 120,  # part of output, not added to the total
        "total_tokens": 10 + 5000 + 400 + 300,
        # opus list price per million: input 4, cache read 0.20, 5-minute write 5, output 20
        "list_cost_usd": round((10 * 4 + 5000 * 0.2 + 400 * 5 + 300 * 20) / 1e6, 6),
    }


def test_two_sessions_on_one_day_are_summed(interactive: str, tmp_path: Path) -> None:
    other = session_files(tmp_path / "other", "cccccccc-0000-4000-8000-000000000003",
                          "2026-12-18T15:00:00Z", {})  # fmt: skip
    rows = rows_of(interactive, session_comment(other))
    orchestrator = next(r for r in rows if r.role == "orchestrator")
    assert (orchestrator.messages, orchestrator.total_tokens) == (2, 2200)


def test_the_same_session_posted_twice_is_counted_once(interactive: str, tmp_path: Path) -> None:
    """A session that was resumed and ended again posts a second, longer record: only the
    record that ends last is counted."""
    main = session_files(
        tmp_path / "day2",
        DAY_SESSION,
        "2026-12-18T10:00:00Z",
        {
            "reviewer": ("2026-12-18T10:20:00Z", SONNET, {"read": 3000, "out": 200}),
            "developer": ("2026-12-18T16:00:00Z", OPUS, {"read": 500, "out": 50}),
        },
    )
    longer = session_comment(main)
    expected = [
        ("2026-12-18", "interactive", "developer", OPUS, 550),
        ("2026-12-18", "interactive", "orchestrator", OPUS, 1100),
        ("2026-12-18", "interactive", "reviewer", SONNET, 3200),
    ]
    assert keys(rows_of(interactive, longer)) == expected
    assert keys(rows_of(longer, interactive)) == expected  # whatever the order posted
    assert keys(rows_of(interactive, interactive)) == expected[1:]


def test_the_same_night_posted_twice_is_counted_once(night: str) -> None:
    assert rows_of(night, night) == rows_of(night)


def test_a_session_that_ran_a_cycle_is_not_counted_again_as_interactive(
    night: str, tmp_path: Path
) -> None:
    """If a hook also posts the cycle's own session, the cycle's record already counts it."""
    own = session_comment(tmp_path / "night" / "proj" / f"{NIGHT_SESSION}.jsonl")
    assert rows_of(night, own) == rows_of(night)
    assert {r.session_kind for r in rows_of(own)} == {"interactive"}  # alone, it counts


def records(*comments: str) -> list[UsageRecord]:
    found = [record_from_comment(c) for c in comments]
    return [r for r in found if r is not None]


def test_a_cycle_counted_twice_over_different_windows_is_one(tmp_path: Path) -> None:
    """Step 7 run twice with a different ``--since``: two start times, the same session,
    windows that overlap. The record that ends last is the one counted. Two nights of the
    same session that don't overlap are two cycles."""
    session_files(tmp_path, NIGHT_SESSION, "2026-12-17T23:42:10Z", {})
    first = night_comment(tmp_path, "2026-12-17T23:42:00Z", "2026-12-18T01:00:00Z")
    again = night_comment(tmp_path, "2026-12-17T23:30:00Z", "2026-12-18T01:30:00Z")
    for order in ((first, again), (again, first)):
        (row,) = rows_of(*order)
        assert (row.messages, row.total_tokens) == (1, 1100)
        assert counted_records(records(*order)) == records(again)
    next_night = night_comment(tmp_path, "2026-12-18T23:42:00Z", "2026-12-19T01:00:00Z")
    assert len(counted_records(records(first, next_night))) == 2
    # an overlap without a shared session (two machines) is two cycles
    session_files(tmp_path / "b", DAY_SESSION, "2026-12-17T23:50:00Z", {})
    other = night_comment(tmp_path / "b", "2026-12-17T23:45:00Z", "2026-12-18T01:10:00Z")
    assert rows_of(first, other)[0].messages == 2


def test_counts_are_summed_as_whole_numbers() -> None:
    """A day's sum above 2^53, where a float would round the last digit away."""
    top = 10**12  # the most one row may hold
    blocks = [
        record_block(rows=one_row(input=top, output=0) * 200, session=f"{n:016x}")
        for n in range(50)
    ]
    odd = record_block(rows=one_row(input=1, output=0), session="f" * 16)
    (row,) = rows_of(*blocks, odd)
    assert row.input_tokens == row.total_tokens == 10_000 * top + 1 > 2**53
    assert float(row.input_tokens) != row.input_tokens  # a float can't hold it


def without_days(comment: str) -> str:
    """``comment`` as the script wrote it before #496: rows without their day, version 1."""
    before, block = comment.split("```json\n")
    record = json.loads(block.split("\n```")[0])
    record["version"] = 1
    record.pop("source", None)
    for row in record["rows"]:
        del row["day"]
    return f"{before}```json\n{json.dumps(record, indent=1)}\n```\n"


def test_each_message_of_a_long_session_is_counted_on_its_own_day(tmp_path: Path) -> None:
    """A record from before #496 has no days: it still counts, on the day it started."""
    main = session_files(
        tmp_path,
        DAY_SESSION,
        "2026-12-18T23:50:00Z",
        {"developer": ("2026-12-19T02:00:00Z", OPUS, {"read": 500, "out": 50})},
    )
    new = session_comment(main)
    assert keys(rows_of(new)) == [
        ("2026-12-18", "interactive", "orchestrator", OPUS, 1100),
        ("2026-12-19", "interactive", "developer", OPUS, 550),
    ]
    old = without_days(new)
    assert keys(rows_of(old)) == [
        ("2026-12-18", "interactive", "developer", OPUS, 550),
        ("2026-12-18", "interactive", "orchestrator", OPUS, 1100),
    ]
    # posted again by the new script: the record with days replaces it, and counts once
    assert rows_of(old, new) == rows_of(new)


def event_log_night(folder: Path) -> str:
    """The comment of the night of 23 December, counted from a made-up event log."""
    record = record_of(night_log(), folder)
    return str(nu.comment_body(nu.render(record), record))


def test_a_night_from_the_event_log_counts_with_its_unsplit_output(tmp_path: Path) -> None:
    rows = rows_in_january(event_log_night(tmp_path))
    assert {r.session_kind for r in rows} == {"nightly"}
    assert {str(r.day) for r in rows} == {"2026-12-23", "2026-12-24"}
    unsplit = next(r for r in rows if r.role == "not-split-by-agent")
    assert (unsplit.messages, unsplit.output_tokens, unsplit.total_tokens) == (0, 720, 720)
    assert label(nu.NOT_SPLIT) == nu.NOT_SPLIT


def rows_in_january(*comments: str) -> list[AgentTokensRow]:
    return source_for(*comments)[0].rows(date(2026, 12, 1), date(2027, 1, 5))


def test_a_night_from_the_event_log_and_from_transcripts_is_one(tmp_path: Path) -> None:
    """Whatever session each names, and in whatever order they were posted. The record that
    ends last is used: here the event log's, which has the closing result."""
    session_files(tmp_path / "t", NIGHT_SESSION, "2026-12-23T23:43:00Z", {})
    transcripts = night_comment(tmp_path / "t", "2026-12-23T23:42:00Z", "2026-12-24T02:00:00Z")
    from_log = event_log_night(tmp_path / "log")
    alone = rows_in_january(from_log)
    for old in (transcripts, without_days(transcripts)):
        assert rows_in_january(old, from_log) == rows_in_january(from_log, old) == alone
    # another night of the same source of numbers is another cycle
    next_night = night_comment(tmp_path / "t", "2026-12-24T23:42:00Z", "2026-12-25T02:00:00Z")
    assert len(counted_records(records(from_log, next_night))) == 2


def test_a_long_session_posted_late_loses_no_day(tmp_path: Path) -> None:
    """A session of 60 days: every day is in the days its source recomputes, and the days
    before a shorter window are never given in part."""
    first = TODAY - timedelta(days=59)
    main = tmp_path / "proj" / f"{DAY_SESSION}.jsonl"
    days = [first + timedelta(days=n) for n in range(60)]
    write_jsonl(main, [assistant(f"m-{d}", f"{d}T12:00:00Z", OPUS, read=100) for d in days])
    source, _ = source_for(session_comment(main))
    window = source_window(source, FIRST_DAY, LAST_DAY)
    assert window == (TODAY - timedelta(days=tuning.AGENT_TOKENS_RECOMPUTE_DAYS - 1), TODAY)
    assert [r.day for r in source.rows(*window)] == days
    shorter = source.rows(FIRST_DAY, LAST_DAY)
    assert [(r.day, r.total_tokens) for r in shorter] == [(d, 100) for d in days[-35:]]


def test_a_day_with_no_record_has_no_row(night: str, interactive: str) -> None:
    assert {str(r.day) for r in rows_of(night, interactive)} == {"2026-12-17", "2026-12-18"}
    assert rows_of() == []


def test_work_from_before_the_recomputed_days_is_left_out(tmp_path: Path) -> None:
    old = FIRST_DAY - timedelta(days=1)
    main = session_files(tmp_path, DAY_SESSION, f"{old}T12:00:00Z", {})
    assert rows_of(session_comment(main)) == []


def record_block(**changes: Any) -> str:
    """A comment holding a hand-written interactive record, with ``changes`` applied."""
    row = {"role": "orchestrator", "model": OPUS, "messages": 1, "input": 1, "cache_read": 2,
           "cache_write": 3, "output": 4, "thinking": 0, "total": 10, "cost_usd": 0.01}  # fmt: skip
    record: dict[str, Any] = {
        "kind": "session_usage",
        "version": 1,
        "session": "0123456789abcdef",
        "since": "2026-12-18T10:00:00Z",
        "until": "2026-12-18T11:00:00Z",
        "rows": [row],
    }
    record.update(changes)
    return f"{SESSION_MARKER}\nsome words\n```json\n{json.dumps(record)}\n```\n"


def one_row(**changes: Any) -> list[dict[str, Any]]:
    row = {"role": "qa", "model": OPUS, "messages": 1, "input": 1, "cache_read": 0,
           "cache_write": 0, "output": 1, "cost_usd": 0.5}  # fmt: skip
    return [{**row, **changes}]


# The JSON of a good record, to break by hand where json.dumps couldn't write the value.
RECORD_JSON = record_block().split("```json\n")[1].split("\n```")[0]


def fenced(json_text: str) -> str:
    """A comment in a record's form whose block holds ``json_text`` as it is."""
    return f"{SESSION_MARKER}\n```json\n{json_text}\n```\n"


@pytest.mark.parametrize(
    "comment",
    [
        "a person's note about the numbers",
        fenced("{not json at all"),
        fenced('{"kind": "something_else", "rows": []}'),
        fenced('["a", "list"]'),
        record_block().removeprefix(SESSION_MARKER),  # no marker at the start
        record_block(session="not sixteen hex"),
        record_block(kind="night_usage", sessions=["0123456789abcdef"] * 51),
        # extreme values (QA): skipped as malformed, never a failed source
        fenced('{"kind": "session_usage", "n": ' + "9" * 5000 + "}"),
        fenced("[" * 100_000 + "]" * 100_000),
        record_block(since="0001-01-01T00:00:00+14:00"),
        record_block(until="9999-12-31T23:59:59-12:00"),
        record_block(rows=one_row(input=2**63)),
        record_block(rows=one_row(messages=10**12 + 1)),
        record_block(rows=one_row(cost_usd=1e9)),
        fenced(RECORD_JSON.replace("0.01", "1e400")),
        fenced(RECORD_JSON.replace("0.01", "NaN")),
        record_block(rows=one_row() * 2001),
        record_block(rows=one_row(day="2026-12-17")),  # a day the session didn't run on
        record_block(rows=one_row(day="2026-12-19")),
        record_block(rows=one_row(day="someday")),
        record_block(source="x" * 41),
        record_block(rows="none"),
        record_block(rows=[{"role": "qa", "model": OPUS, "messages": -1}]),
        record_block(since="yesterday"),
        record_block(since="2026-12-18T10:00:00"),  # no time zone
        record_block(session=None),  # can't be told from a repeat
        record_block(until="2026-12-17T10:00:00Z"),  # ends before it starts
    ],
)
def test_a_comment_that_is_not_a_record_or_is_malformed_is_skipped(
    comment: str, interactive: str
) -> None:
    """Skipped without failing the run: the good record next to it is still counted."""
    assert rows_of(comment, interactive) == rows_of(interactive)
    assert rows_of(comment) == []


def test_a_comment_with_two_json_blocks_is_not_a_record() -> None:
    """Text that got into a record's comment can't pass for the record: with a second
    block, or anything after the block, the comment is not counted at all."""
    good = record_block()
    block = good[good.index("```json") :]
    assert record_from_comment(good) is not None
    assert record_from_comment(good + block) is None
    assert record_from_comment(good.replace("some words", "words\n```json\n{}\n```")) is None
    assert record_from_comment(good.replace("some words", "words\n```\ncode\n```")) is None
    assert record_from_comment(good + "\nand a line after the block") is None
    assert record_from_comment(good.replace("some words", "```json\nunclosed")) is None
    assert rows_of(good + block) == []


FOOTER = "\n\n\n---\n_Generated by [Claude Code](https://claude.ai/code)_"


@pytest.mark.parametrize(
    "footer",
    [
        FOOTER,
        FOOTER + "\n",
        FOOTER.replace("\n", "\r\n"),
        FOOTER.replace("/code)", "/code/session_01AbC)"),
    ],
)
def test_the_footer_added_to_comments_of_cloud_sessions_is_ignored(footer: str) -> None:
    """The first real record (#344) was posted from a cloud session, which adds a footer:
    the collector skipped it and the dashboard stayed empty."""
    good = record_block()
    assert record_from_comment(good) is not None
    assert record_from_comment(good + footer) == record_from_comment(good)


@pytest.mark.parametrize(
    "after",
    [
        FOOTER + "\nanother line",
        "\na line" + FOOTER,
        FOOTER + FOOTER,
        FOOTER.replace("claude.ai", "example.com"),
        "\n```json\n{}\n```" + FOOTER,
    ],
)
def test_nothing_but_that_footer_may_follow_the_record(after: str) -> None:
    assert record_from_comment(record_block() + after) is None


@needs_postgres
def test_extreme_records_next_to_a_good_one_do_not_fail_the_source(
    admin: psycopg.Connection, interactive: str
) -> None:
    """From QA: each of these used to make the whole source fail (an error from the JSON
    parser, the day arithmetic or the insert). Now only the good records are written, and
    the largest record that is allowed fits the table."""
    top = 10**12
    largest = record_block(
        rows=one_row(messages=top, input=top, cache_read=top, cache_write=top, output=top,
                     thinking=top, cost_usd=100_000) * 2000,
        session="ffffffffffffffff",
    )  # fmt: skip
    extreme = [
        fenced("[" * 100_000 + "]" * 100_000),
        record_block(since="0001-01-01T00:00:00+14:00"),
        record_block(rows=one_row(input=2**63, messages=2**31)),
    ]
    results = Collector(admin, [source_for(*extreme, interactive, largest)[0]]).run(TODAY)
    assert [(r.ok, r.rows) for r in results] == [(True, 3)]
    biggest = f"SELECT max(total_tokens), max(messages), max(list_cost_usd) FROM {TABLE}"
    assert admin.execute(biggest).fetchone() == (2000 * 4 * top, 2000 * top, Decimal(200_000_000))


def test_a_well_formed_hand_written_record_counts() -> None:
    (row,) = rows_of(record_block())
    assert (row.total_tokens, row.list_cost_usd) == (1 + 2 + 3 + 4, 0.01)


def test_only_the_owners_members_and_collaborators_records_count(interactive: str) -> None:
    """The repository is public: a stranger's made-up record is ignored."""
    stranger = (record_block(session="ffffffffffffffff"), "NONE")
    assert rows_of(stranger, interactive) == rows_of(interactive)
    assert len(rows_of((record_block(), "COLLABORATOR"))) == 1


def test_roles_and_models_are_stored_only_as_labels() -> None:
    assert label("developer") == "developer"
    assert label("security-privacy") == "security-privacy"
    assert label("plugin:code-review") == "plugin:code-review"
    assert label("someone@example.com") == "other"
    assert label("two words\nand a line") == "other"
    assert label("0b9c1d2e-1111-4222-8333-444455556666") == "other"
    assert label("x" * 41) == "other"
    assert label("John Smith") == "other"  # no agent role or model id has a space
    assert label("") == "other"
    assert model_label("claude-sonnet-4-5-20250929") == "claude-sonnet-4-5"
    assert model_label(OPUS) == OPUS
    rows = rows_of(
        record_block(
            rows=[
                {
                    "role": "client acme renewal",
                    "model": "claude-opus-4-1-20250805",
                    "messages": 1,
                    "input": 1,
                    "cache_read": 0,
                    "cache_write": 0,
                    "output": 1,
                    "cost_usd": 0,
                },
                {
                    "role": "a@b.co",
                    "model": "claude-opus-4-1-20250805",
                    "messages": 1,
                    "input": 1,
                    "cache_read": 0,
                    "cache_write": 0,
                    "output": 1,
                    "cost_usd": 0,
                },
            ]
        )
    )
    assert [(r.role, r.model, r.messages) for r in rows] == [("other", "claude-opus-4-1", 2)]


def test_the_record_kinds_are_the_ones_the_script_writes() -> None:
    assert set(KIND_OF_RECORD) == {nu.RECORD_KIND, nu.SESSION_RECORD_KIND}
    assert nu.EVENT_LOG == EVENT_LOG


def test_the_collector_reads_only_numbers_and_labels_from_a_record(night: str) -> None:
    """The nightly record also holds task labels (free text): none reaches a row."""
    assert "synthetic task of developer" in night  # the night's own "what each role did"
    record = record_from_comment(night)
    assert record is not None
    assert "synthetic task" not in record.model_dump_json()
    assert "synthetic task" not in json.dumps([r.model_dump(mode="json") for r in rows_of(night)])


def test_counted_records_keeps_the_record_posted_last_of_two_that_end_together() -> None:
    first = record_from_comment(record_block())
    second = record_from_comment(record_block(rows=[]))
    assert first is not None and second is not None
    assert counted_records([first, second]) == [second]


def test_only_comments_since_the_first_recomputed_day_are_asked_for(interactive: str) -> None:
    source, github = source_for(interactive)
    source.rows(FIRST_DAY, LAST_DAY)
    (request,) = github.requests
    assert request.method == "GET"
    assert request.url.path == f"/repos/example/repo/issues/{RECORDS_ISSUE}/comments"
    assert request.url.params["since"] == f"{FIRST_DAY}T00:00:00Z"


# ---------- the table: written by the collector, private, idempotent ----------


def table_rows(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    return conn.execute(f"SELECT * FROM {TABLE} ORDER BY day, session_kind, role, model").fetchall()


@needs_postgres
def test_two_runs_give_the_same_rows_and_a_new_record_is_added(
    admin: psycopg.Connection, night: str, interactive: str
) -> None:
    source, github = source_for(night)
    first = Collector(admin, [source]).run(TODAY)
    rows = table_rows(admin)
    assert [r.rows for r in first] == [3] and len(rows) == 3
    Collector(admin, [source]).run(TODAY)
    assert table_rows(admin) == rows
    github.issue_comments[RECORDS_ISSUE].append(interactive)
    Collector(admin, [source]).run(TODAY)
    assert len(table_rows(admin)) == 5
    assert table_rows(admin)[0] == (
        date(2026, 12, 17), "nightly", "developer", OPUS, 1, 10, 5000, 400, 300, 120, 5710,
        Decimal("0.009040"),
    )  # fmt: skip


@needs_postgres
def test_a_reposted_record_replaces_every_day_of_the_old_one(
    admin: psycopg.Connection, tmp_path: Path
) -> None:
    """The old record put all of a long session on its first day, 45 days ago: when the
    session is posted again with its days, that day gets its own tokens only."""
    start = TODAY - timedelta(days=45)
    main = session_files(
        tmp_path,
        DAY_SESSION,
        f"{start}T12:00:00Z",
        {"developer": (f"{TODAY}T01:00:00Z", OPUS, {"read": 500, "out": 50})},
    )
    new = session_comment(main)
    source, github = source_for(without_days(new))
    per_day = f"SELECT day, sum(total_tokens)::int FROM {TABLE} GROUP BY day ORDER BY day"
    Collector(admin, [source]).run(TODAY)
    assert admin.execute(per_day).fetchall() == [(start, 1650)]
    github.issue_comments[RECORDS_ISSUE].append(new)
    for _ in range(2):
        Collector(admin, [source]).run(TODAY)
        assert admin.execute(per_day).fetchall() == [(start, 1100), (TODAY, 550)]


@needs_postgres
def test_the_new_table_passes_the_privacy_rules(
    admin: psycopg.Connection, night: str, interactive: str
) -> None:
    """Slice 1's privacy test on the new table, and on the values written to it."""
    Collector(admin, [source_for(night, interactive)[0]]).run(TODAY)
    columns = [c for c in metrics_columns(admin) if c.table == "agent_tokens"]
    assert [c.name for c in columns] == list(AgentTokensRow.model_fields)
    assert privacy_problems(metrics_columns(admin)) == []
    assert environment_problems(admin) == []
    assert label_value_problems(admin) == []
    assert {row[1] for row in table_rows(admin)} == {"nightly", "interactive"}


@needs_postgres
@pytest.mark.parametrize(
    ("session_kind", "role", "model"),
    [
        ("weekly", "qa", OPUS),
        ("nightly", "a@b.co", OPUS),
        ("nightly", "two words\nand a line", OPUS),
        ("nightly", "qa", "id-1234567890"),
        ("nightly", "", OPUS),
        ("nightly", "John Smith", OPUS),
        ("nightly", "qa", "a model"),
    ],
)
def test_the_table_refuses_a_label_that_is_not_one(
    admin: psycopg.Connection, session_kind: str, role: str, model: str
) -> None:
    apply_schema(admin)
    with pytest.raises(psycopg.errors.CheckViolation):
        admin.execute(
            f"INSERT INTO {TABLE} VALUES ('2026-12-20', %s, %s, %s, 1, 1, 0, 0, 1, 0, 2, 0)",
            (session_kind, role, model),
        )


@needs_postgres
def test_the_collector_login_writes_and_grafana_reads_the_new_table(
    logins: Logins, night: str
) -> None:
    with logins.connect(logins.collector) as conn:
        results = Collector(conn, [source_for(night)[0]]).run(TODAY)
    assert [r.ok for r in results] == [True]
    with logins.connect(logins.grafana) as conn:
        assert conn.execute(f"SELECT sum(total_tokens) FROM {TABLE}").fetchone() == (10910,)
        with pytest.raises(psycopg.Error):
            conn.execute(f"DELETE FROM {TABLE}")


# ---------- the dashboard file ----------


def dashboard() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DASHBOARD.read_text())
    return data


def panel_sql() -> dict[str, str]:
    return {p["title"]: t["rawSql"] for p in dashboard_panels(dashboard()) for t in p["targets"]}


def test_dashboard_reads_only_its_two_tables_through_the_metrics_data_source() -> None:
    board = dashboard()
    assert (board["uid"], board["title"]) == ("bsp-agent-tokens", "1. Agent tokens")
    assert board["time"] == {"from": "now-30d", "to": "now"}
    assert board["timezone"] == "utc"
    source, kinds = board["templating"]["list"]
    assert source["regex"] == f"/^{DATA_SOURCE_NAME}$/"
    # the nightly / interactive switch
    assert (kinds["name"], kinds["query"]) == ("session_kind", "nightly,interactive")
    assert kinds["multi"] and kinds["includeAll"]
    for panel in dashboard_panels(board):
        assert panel["datasource"]["uid"] == "${metrics_db}"
    for title, sql in panel_sql().items():
        table = "plan_limits" if "limit" in title else "agent_tokens"  # the limits: #497
        assert set(re.findall(r"metrics\.\w+", sql)) == {f"metrics.{table}"}, title


COST_ROW = "Value at API prices (not your bill)"


def test_dashboard_shows_no_money_outside_the_closed_row_at_the_bottom() -> None:
    """Yotam read the cost as his bill (#496): it is in one row, closed when the dashboard
    opens, whose title and every panel say what it is."""
    *shown, row = dashboard()["panels"]
    assert (row["type"], row["title"], row["collapsed"]) == ("row", COST_ROW, True)
    assert all(row["gridPos"]["y"] >= p["gridPos"]["y"] + p["gridPos"]["h"] for p in shown)
    for panel in shown:
        assert "cost" not in json.dumps([panel["title"], panel["targets"]]).lower()
        assert "USD" not in panel["fieldConfig"]["defaults"].get("unit", "")
    assert len(row["panels"]) == 5
    for panel in row["panels"]:
        assert panel["title"].startswith("At API prices"), panel["title"]
        assert "Not your bill" in panel["description"]
        assert "list_cost_usd" in panel["targets"][0]["rawSql"]
    ids = [p["id"] for p in [*shown, row, *row["panels"]]]
    assert len(set(ids)) == len(ids)


def test_dashboard_lines_break_on_a_day_without_a_record() -> None:
    """A gap, not a zero and not a line drawn across the missing days."""
    charts = [
        p
        for p in dashboard_panels(dashboard())
        if p["type"] == "timeseries" and "limit" not in p["title"]
    ]
    assert len(charts) == 6
    for panel in charts:
        custom = panel["fieldConfig"]["defaults"]["custom"]
        assert (custom["drawStyle"], custom["spanNulls"]) == ("line", False), panel["title"]
        assert custom["showPoints"] == "always"  # a single day between two gaps is still seen


def grafana_macros(sql: str, first: date, last: date, kinds: tuple[str, ...]) -> str:
    """Grafana's Postgres macros and the ``session_kind`` variable, as Grafana expands them."""
    return (
        sql.replace("$__timeFilter(day)", f"day BETWEEN '{first}T00:00:00Z' AND '{last}T23:59:59Z'")
        .replace("$__timeFrom()", f"'{first}T00:00:00Z'")
        .replace("$__timeTo()", f"'{last}T23:59:59Z'")
        .replace("$session_kind", ",".join(f"'{k}'" for k in kinds))
    )


KINDS = ("nightly", "interactive")


def at(day: int) -> datetime:
    return datetime(2026, 12, day)


@needs_postgres
def test_dashboard_queries_give_the_expected_numbers(
    admin: psycopg.Connection, night: str, interactive: str, tmp_path: Path
) -> None:
    """Every panel's SQL runs on the real table with synthetic records: nightly on the
    17th, interactive on the 18th, nothing on the 19th, interactive again on the 20th."""
    later = session_files(tmp_path / "later", "dddddddd-0000-4000-8000-000000000004",
                          "2026-12-20T09:00:00Z", {})  # fmt: skip
    Collector(admin, [source_for(night, interactive, session_comment(later))[0]]).run(TODAY)
    first, last = date(2026, 12, 16), TODAY

    def run(kinds: tuple[str, ...]) -> dict[str, list[tuple[Any, ...]]]:
        return {
            title: admin.execute(grafana_macros(sql, first, last, kinds)).fetchall()
            for title, sql in panel_sql().items()
        }

    both = run(("nightly", "interactive"))
    assert both["Total tokens"] == [(10910 + 4300 + 1100,)]
    assert both["Days with a record"] == [(3,)]
    assert both["Tokens per day with a record"][0][0] == pytest.approx(16310 / 3)
    (cost,) = both["At API prices"][0]
    assert cost == pytest.approx(0.01264 + 0.0045 + 0.0022)  # the three records
    assert both["At API prices, per day with a record"][0][0] == pytest.approx(0.01934 / 3)

    by_role = both["Total tokens per day, by agent role"]
    assert [r for r in by_role if r[1] == "orchestrator"] == [
        (at(16), "orchestrator", None),  # before the first record: a gap
        (at(17), "orchestrator", 1100),
        (at(18), "orchestrator", 1100),
        (at(19), "orchestrator", None),  # a day with no record: a gap, not zero
        (at(20), "orchestrator", 1100),
    ]
    # a role that didn't run on a day that has a record: a real zero
    assert [r[2] for r in by_role if r[1] == "developer"] == [None, 5710, 0, None, 0]
    by_model = both["Total tokens per day, by model"]
    assert [r[2] for r in by_model if r[1] == SONNET] == [None, 0, 7300, None, 0]
    assert [r[2] for r in by_model if r[1] == OPUS] == [None, 6810, 1100, None, 1100]
    cost_by_model = both["At API prices per day, by model"]
    assert [r[2] for r in cost_by_model if r[1] == SONNET][2] == pytest.approx(Decimal("0.0037"))
    assert {r[1] for r in both["At API prices per day, by agent role"]} == {
        "developer", "orchestrator", "qa", "reviewer"
    }  # fmt: skip

    # nightly and interactive apart: each its own line, with its own gaps
    by_kind = both["Total tokens per day, nightly and interactive"]
    assert [r[2] for r in by_kind if r[1] == "nightly"] == [None, 6810, 4100, None, None]
    assert [r[2] for r in by_kind if r[1] == "interactive"] == [None, None, 4300, None, 1100]
    assert len(both["At API prices per day, nightly and interactive"]) == 10

    # the switch: nightly only
    nightly = run(("nightly",))
    assert nightly["Total tokens"] == [(10910,)]
    assert nightly["Days with a record"] == [(2,)]
    assert {r[1] for r in nightly["Total tokens per day, by agent role"]} == {
        "developer", "orchestrator", "qa"
    }  # fmt: skip
    only = [r for r in nightly["Total tokens per day, by agent role"] if r[1] == "orchestrator"]
    assert [r[2] for r in only] == [None, 1100, 0, None, None]


@needs_postgres
def test_dashboard_names_the_unsplit_output_in_words(
    admin: psycopg.Connection, tmp_path: Path
) -> None:
    """A night from the event log: the stored label has no spaces, the chart's legend has."""
    Collector(admin, [source_for(event_log_night(tmp_path))[0]]).run(date(2026, 12, 26))
    for title in ("Total tokens per day, by agent role", "At API prices per day, by agent role"):
        sql = grafana_macros(panel_sql()[title], date(2026, 12, 23), date(2026, 12, 25), KINDS)
        rows = admin.execute(sql).fetchall()
        assert {r[1] for r in rows} == {
            "developer", "not split by agent", "orchestrator", "qa", "spec"
        }  # fmt: skip
        unsplit = [r[2] for r in rows if r[1] == "not split by agent"]
        assert unsplit[0] == 0 and unsplit[1] > 0 and unsplit[2] is None
