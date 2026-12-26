"""Plan limits: the readings in the usage records, their table and the panels (#497).

Everything here is synthetic: a made-up event log (``tests/test_night_usage.py``) turned
into a record by the real script, and records written by hand. The database tests run on a
local throwaway Postgres (``TEST_DATABASE_URL``) and are skipped without it.
"""

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest

from baby_sleep.project_metrics.agent_tokens import RECORDS_ISSUE, record_from_comment
from baby_sleep.project_metrics.collector import Collector
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR
from baby_sleep.project_metrics.plan_limits import (
    MAX_USED_PCT,
    WINDOW_LENGTH,
    PlanLimitsRow,
    PlanLimitsSource,
)
from baby_sleep.project_metrics.schema import (
    environment_problems,
    label_value_problems,
    metrics_columns,
    privacy_problems,
)
from tests.fake_github import FakeGitHub
from tests.metrics_db import Logins, dashboard_panels, needs_postgres
from tests.test_night_usage import log_with_limits, nu, record_of

TODAY = date(2026, 12, 30)
FIRST = date(2026, 12, 1)
FIVE, WEEK = "five_hour", "seven_day"


def reading(at: str, window: str, used: Any, resets_at: str) -> dict[str, Any]:
    return {"at": at, "window": window, "used_pct": used, "resets_at": resets_at}


def comment(folder: Path, *limits: Any) -> str:
    """A good night's record with these readings in place of its own."""
    record = record_of(log_with_limits(), folder)
    text = nu.render(record)
    record["limits"] = list(limits)
    return str(nu.comment_body(text, record))


def source_for(*comments: str | tuple[str, str]) -> PlanLimitsSource:
    github = FakeGitHub()
    github.issue_comments[RECORDS_ISSUE] = list(comments)
    return PlanLimitsSource(github.client())


def values(rows: list[PlanLimitsRow]) -> list[tuple[str, str, int, float, int]]:
    return [
        (str(r.day), r.limit_window, r.read_minute, r.used_pct, r.minutes_to_reset) for r in rows
    ]


def test_the_script_and_the_collector_know_the_same_windows() -> None:
    assert WINDOW_LENGTH == nu.LIMIT_WINDOWS
    assert MAX_USED_PCT == nu.MAX_USED_PCT


def test_a_record_of_the_script_gives_one_row_per_reading(tmp_path: Path) -> None:
    record = record_of(log_with_limits(), tmp_path)
    body = str(nu.comment_body(nu.render(record), record))
    week = (4 * 24 + 7) * 60  # from 24 Dec 14:00 to 28 Dec 21:00
    expected = [
        ("2026-12-24", FIVE, 840, 1.0, 270),
        ("2026-12-24", WEEK, 840, 12.0, week),
        ("2026-12-24", FIVE, 845, 7.5, 265),
        ("2026-12-24", WEEK, 845, 12.0, week - 5),
    ]
    assert values(source_for(body).rows(FIRST, TODAY)) == expected
    # posted twice, or in two records: once
    assert values(source_for(body, body).rows(FIRST, TODAY)) == expected
    assert source_for(body).rows(date(2026, 12, 25), TODAY) == []
    assert source_for((body, "NONE")).rows(FIRST, TODAY) == []  # not by someone who may post


def test_an_odd_reading_is_skipped_and_never_costs_the_record(tmp_path: Path) -> None:
    good = reading("2026-12-24T10:00:30Z", WEEK, 12, "2026-12-28T21:00:00Z")
    odd = [
        "text",
        None,
        {},
        {**good, "window": "monthly"},
        {**good, "used_pct": -1},
        {**good, "used_pct": 1200},
        {**good, "used_pct": float("nan")},
        {**good, "resets_at": "2026-12-24T10:00:00Z"},  # already reset
        {**good, "resets_at": "2027-02-01T00:00:00Z"},  # not a week
        {**good, "at": "2026-12-24T10:00:30"},  # no time zone
    ]
    body = comment(tmp_path, *odd, good)
    record = record_from_comment(body)
    assert record is not None and record.rows
    assert values(source_for(body).rows(FIRST, TODAY)) == [
        ("2026-12-24", WEEK, 600, 12.0, (4 * 24 + 11) * 60)
    ]


# ---------- the table ----------


@needs_postgres
def test_the_table_passes_the_privacy_rules_and_only_grafana_reads_it(
    logins: Logins, tmp_path: Path, admin: psycopg.Connection
) -> None:
    body = comment(tmp_path, reading("2026-12-24T10:00:00Z", WEEK, 12, "2026-12-28T21:00:00Z"))
    with logins.connect(logins.collector) as conn:
        for _ in range(2):  # a second run gives the same rows
            assert [r.ok for r in Collector(conn, [source_for(body)]).run(TODAY)] == [True]
        columns = [c.name for c in metrics_columns(conn) if c.table == "plan_limits"]
        assert columns == list(PlanLimitsRow.model_fields)
        assert privacy_problems(metrics_columns(conn)) == []
        assert environment_problems(conn) == []
        assert label_value_problems(conn) == []
    with logins.connect(logins.grafana) as conn:
        assert conn.execute("SELECT count(*) FROM metrics.plan_limits").fetchone() == (1,)
        with pytest.raises(psycopg.Error):
            conn.execute("DELETE FROM metrics.plan_limits")


# ---------- the dashboard ----------

NOW = "now() AT TIME ZONE 'utc'"
WEEKLY, NEWEST = "Weekly limit used, newest reading", "Newest reading of each limit"
OVER_TIME, HIGHEST = "Weekly limit used over time", "Highest 5-hour limit use per day"


def panels() -> list[dict[str, Any]]:
    board = json.loads((DASHBOARDS_DIR / "agent-tokens.json").read_text())
    return dashboard_panels(board)


def test_the_limits_are_at_the_top_of_the_dashboard() -> None:
    assert [p["title"] for p in panels()[:4]] == [WEEKLY, NEWEST, OVER_TIME, HIGHEST]
    others = min(p["gridPos"]["y"] for p in panels()[4:])
    for panel in panels()[:4]:
        assert panel["gridPos"]["y"] + panel["gridPos"]["h"] <= others
        assert "Claude's own usage page" in panel["description"]  # where the live number is


@needs_postgres
def test_the_panels_never_show_a_reading_of_a_window_that_has_reset_as_current(
    admin: psycopg.Connection, tmp_path: Path
) -> None:
    old, new = "2026-12-21T21:00:00Z", "2026-12-28T21:00:00Z"
    body = comment(
        tmp_path,
        reading("2026-12-21T20:00:00Z", WEEK, 60, old),
        reading("2026-12-22T01:00:00Z", WEEK, 5, new),
        reading("2026-12-24T01:00:00Z", WEEK, 13, new),
        reading("2026-12-22T01:00:00Z", FIVE, 47, "2026-12-22T02:00:00Z"),
        reading("2026-12-22T02:30:00Z", FIVE, 3, "2026-12-22T07:00:00Z"),
        reading("2026-12-24T01:00:00Z", FIVE, 9, "2026-12-24T03:30:00Z"),
    )
    assert [r.ok for r in Collector(admin, [source_for(body)]).run(TODAY)] == [True]
    sql = {p["title"]: p["targets"][0]["rawSql"] for p in panels()[:4]}

    def run(title: str, now: str) -> list[tuple[Any, ...]]:
        query = sql[title].replace(NOW, f"timestamp '{now}'")
        query = query.replace("$__timeFilter(day)", "day BETWEEN '2026-12-01' AND '2026-12-31'")
        assert "now()" not in query and "$" not in query
        return admin.execute(query).fetchall()

    # while the week runs: its newest reading; the 5-hour window of 01:00 is over by 12:00
    assert run(WEEKLY, "2026-12-24 12:00") == [(13.0,)]
    assert run(NEWEST, "2026-12-24 12:00") == [
        ("Weekly", "13%", "Thu 24 Dec 01:00", "Mon 28 Dec 21:00", "Current window"),
        ("5-hour", "-", "Thu 24 Dec 01:00", "Thu 24 Dec 03:30", "Reset since then: not current"),
    ]
    # after the reset, with no newer reading: no number
    assert run(WEEKLY, "2026-12-28 21:00") == [(None,)]
    assert run(NEWEST, "2026-12-29 09:00")[0][1:] == (
        "-", "Thu 24 Dec 01:00", "Mon 28 Dec 21:00", "Reset since then: not current"
    )  # fmt: skip

    used = "weekly limit used"
    assert run(OVER_TIME, "2026-12-24 12:00") == [
        (datetime(2026, 12, 21, 20), used, 60.0),
        (datetime(2026, 12, 21, 20, 59, 59), used, None),  # the line breaks at the reset
        (datetime(2026, 12, 21, 21), "reset", 0.0),
        (datetime(2026, 12, 22, 1), used, 5.0),
        (datetime(2026, 12, 24, 1), used, 13.0),
    ]
    assert run(HIGHEST, "2026-12-24 12:00") == [
        (datetime(2026, 12, 22), "highest 5-hour use", 47.0),
        (datetime(2026, 12, 24), "highest 5-hour use", 9.0),
    ]


@needs_postgres
def test_the_panels_are_empty_without_readings(admin: psycopg.Connection) -> None:
    assert [r.ok for r in Collector(admin, [source_for()]).run(TODAY)] == [True]
    for panel in panels()[:4]:
        query = panel["targets"][0]["rawSql"].replace("$__timeFilter(day)", "true")
        assert admin.execute(query).fetchall() == []
