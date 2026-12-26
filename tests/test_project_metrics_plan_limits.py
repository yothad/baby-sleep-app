"""Plan limits: the readings in the usage records, their table and the panels (#497).

Everything here is made up, the percentages and the day the week resets too: event logs (the
helpers of ``tests/test_period_usage.py``) turned into records by the real script, and
records written by hand. The database tests run on a local throwaway Postgres
(``TEST_DATABASE_URL``) and are skipped without it.
"""

import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import psycopg
import pytest

from baby_sleep.project_metrics.agent_tokens import (
    RECORDS_ISSUE,
    AgentTokensSource,
    record_from_comment,
)
from baby_sleep.project_metrics.collector import Collector
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR
from baby_sleep.project_metrics.grafana_access import grafana_read_problem
from baby_sleep.project_metrics.plan_limits import (
    LIMITS_MARKERS,
    MAX_USED_PCT,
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
from tests.test_period_usage import (
    DAY_SID,
    NOW,
    FakeLog,
    Machine,
    day_session,
    left,
    machine,  # noqa: F401 (a fixture)
    nightly_thread,
    odd_total,
    pu,
    record_of,
)
from tests.test_session_usage import MARKER_TEXT

FIRST, TODAY = date(2026, 12, 1), date(2027, 1, 12)
WEEK_END = "2027-01-06T09:00:00Z"  # a made-up Wednesday at 11:00 in Israel


def limited(log: FakeLog, at: str, weekly: Any = None, five: Any = None, **more: Any) -> FakeLog:
    """``log`` with one reading of the limits put in its place in time."""
    windows = {
        "seven_day": {"utilization": weekly, "resetsAt": stamp(WEEK_END)},
        "five_hour": {"utilization": five, "resetsAt": stamp(at) + 4 * 3600},
        "a_limit_without_a_name": {"utilization": 0.99, "resetsAt": stamp(WEEK_END)},
        **more,
    }
    info = {"unifiedWindows": windows, "note": MARKER_TEXT}
    log.add(at, "rate_limit_event", rate_limit_info=info)
    log.events.sort(key=lambda e: str(e["created_at"]))
    return log


def stamp(at: str) -> int:
    return int(pu.parse_time(at).timestamp())


def limits_of(*logs: FakeLog) -> Any:
    return record_of(*logs)["limits"]


# ---------- what the script puts in the record ----------


def test_the_record_has_the_last_weekly_reading_and_the_highest_5_hour_one() -> None:
    """From all sessions' logs. Of the times, only the hour of the weekly one and the date
    its week resets: the 5-hour ones would say when Yotam works."""
    night = limited(nightly_thread(), "2027-01-01T12:34:56.5Z", weekly=0.31, five=0.629)
    night = limited(night, "2027-01-02T01:41:12.5Z", weekly=0.29, five=0.05)
    day = limited(day_session(), "2027-01-01T15:00:20.5Z", weekly=0.5, five=0.4)
    day = limited(day, "2027-01-02T02:10:00.5Z", weekly=0.9, five=0.9)  # the next period
    record = record_of(night, day)
    assert record["limits"] == {
        "weekly_used_pct": 29.0,
        "weekly_read_hour": "2027-01-02T01:00:00Z",
        "weekly_resets_on": "2027-01-06",
        "five_hour_max_pct": 62.9,
    }
    text = pu.comment_body(pu.render(record), record)
    assert (
        "29% of the weekly limit used, read on 02 Jan at about 01:00 UTC (it resets on "
        "2027-01-06); highest use of the 5-hour limit: 62.9%." in text
    )
    for private in ("12:34", "01:41", "16:34", "15:00", "99", MARKER_TEXT):
        assert private not in text, private
    assert limits_of(nightly_thread()) is None  # a log without readings
    assert "The Claude plan" not in pu.render(record_of(nightly_thread()))


@pytest.mark.parametrize(
    ("utilization", "used"),
    [
        (0, 0.0),
        (1, 100.0),
        (0.996, 99.6),
        (0.9999, 99.9),  # never rounded up to "all of it"
        (0.29, 29.0),
        (1.2, 120.0),
        (1.7, 150.0),  # not dropped: an older, lower one would then look current
        (10**400, 150.0),
        (-0.1, None),
        (float("nan"), None),
        (float("inf"), None),
        ("0.5", None),
        (True, None),
        (None, None),
        ([0.5], None),
    ],
)
def test_a_percentage_is_rounded_down_and_an_odd_one_skipped(utilization: Any, used: Any) -> None:
    log = limited(nightly_thread(), "2027-01-01T12:00:00.5Z", weekly=utilization)
    found = limits_of(log)
    assert (found and found["weekly_used_pct"]) == used


def test_a_reading_that_cannot_be_right_is_skipped_and_the_tokens_still_count() -> None:
    whole = record_of(nightly_thread())
    good = limited(nightly_thread(), "2027-01-01T12:00:00.5Z", weekly=0.2)
    for resets in (stamp("2027-01-01T11:00:00Z"), stamp("2027-02-01T00:00:00Z"), 10**30, "x", None):
        week = {"utilization": 0.7, "resetsAt": resets}
        log = limited(good, "2027-01-01T13:00:00.5Z", seven_day=week, five_hour="odd")
        record = record_of(log)
        assert record["limits"]["weekly_used_pct"] == 20.0
        assert record["total"] == whole["total"]


def test_the_limits_are_kept_when_the_tokens_cannot_be_counted(
    machine: Machine,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A comment of its own, which leaves the period open for the next run to count."""
    log = limited(nightly_thread(), "2027-01-02T01:41:12.5Z", weekly=0.44, five=0.3)
    odd_total(log, "12")
    out = tmp_path / "out"
    code, root = machine("--out", str(out), logs=(log,))
    assert code == 1 and left(root) == []
    printed = capsys.readouterr().out
    assert printed.startswith("not measured: ") and "The plan's limits are kept." in printed
    (path,) = out.iterdir()
    body = path.read_text(encoding="utf-8")
    assert MARKER_TEXT not in body
    assert values(rows_of(body)) == [("2026-12-31", 44.0, 49, 6, 30.0)]
    assert record_from_comment(body) is None  # not a token record
    assert pu.earlier_periods(json.dumps([posted(body)]), NOW) == []
    # nor with a page of the nightly thread missing, whatever the other sessions say
    log = limited(nightly_thread(), "2027-01-02T01:41:12.5Z", weekly=0.44, five=0.3)
    pages = log.pages(4)
    log.pages = lambda: pages[:1] + pages[2:]  # type: ignore[assignment, misc]
    code, _ = machine("--out", str(out), "--final", logs=(log, day_session()))
    assert code == 1 and [f.name for f in out.iterdir()] == ["period-limits.md"]
    assert values(rows_of((out / "period-limits.md").read_text(encoding="utf-8")))[0][1] == 44.0
    # nothing to say: no comment
    spoiled = odd_total(nightly_thread(), "12")
    assert machine("--out", str(out), logs=(spoiled,))[0] == 1
    assert list(out.iterdir()) == []


def posted(body: str) -> dict[str, Any]:
    return {"body": body, "author_association": "OWNER"}


# ---------- the collector ----------


def comment(limits: Any, marker: str = pu.MARKER, **changes: Any) -> str:
    """A period's record from 1 January 04:00 to 2 January 04:00 in Israel, with ``limits``."""
    record = {**record_of(nightly_thread()), "limits": limits, **changes}
    return str(pu.comment_body(f"{marker}\nwords", record))


def reading(weekly: Any = 40.5, five: Any = 12.0, **changes: Any) -> dict[str, Any]:
    return {
        "weekly_used_pct": weekly,
        "weekly_read_hour": "2027-01-02T01:00:00Z",
        "weekly_resets_on": "2027-01-06",
        "five_hour_max_pct": five,
        **changes,
    }


def source_for(*comments: str | tuple[str, str]) -> PlanLimitsSource:
    github = FakeGitHub()
    github.issue_comments[RECORDS_ISSUE] = list(comments)
    return PlanLimitsSource(github.client())


def rows_of(*comments: str | tuple[str, str]) -> list[PlanLimitsRow]:
    return source_for(*comments).rows(FIRST, TODAY)


def values(rows: list[PlanLimitsRow]) -> list[tuple[Any, ...]]:
    return [(str(r.day), *list(r.model_dump().values())[1:]) for r in rows]


GOOD = ("2027-01-01", 40.5, 25, 5, 12.0)


def test_a_record_gives_one_row_on_the_day_of_its_tokens() -> None:
    assert values(rows_of(comment(reading()))) == [GOOD]
    assert rows_of((comment(reading()), "NONE")) == []  # not by someone who may post
    assert source_for(comment(reading())).rows(FIRST, date(2027, 1, 1)) == []  # ends tomorrow
    assert LIMITS_MARKERS == (pu.MARKER, pu.LIMITS_MARKER)
    assert MAX_USED_PCT == pu.MAX_USED_PCT


def test_of_two_records_of_one_day_the_one_that_ends_last_counts() -> None:
    first, again = comment(reading()), comment(reading(41.0))
    assert values(rows_of(first, again))[0][1] == 41.0  # posted again
    later = comment(reading(50.0), pu.LIMITS_MARKER, kind="plan_limits",
                    until="2027-01-02T03:00:00Z")  # fmt: skip
    assert values(rows_of(later, first))[0][1] == 50.0


@pytest.mark.parametrize(
    "limits",
    [
        None,
        "text",
        [],
        ["x"] * 6000,
        {},
        {"weekly_used_pct": 5},
        reading(-1, "x"),
        reading(151.0, None),
        reading("40", -3),
        reading(True, float("nan")),
        reading(five=None, weekly_read_hour="2027-01-05T00:00:00Z"),  # after the record
        reading(five=None, weekly_read_hour="2026-12-30T00:00:00Z"),  # before it
        reading(five=None, weekly_read_hour="2027-01-02T01:00:00"),  # no time zone
        reading(five=None, weekly_resets_on="2026-12-30"),
        reading(five=None, weekly_resets_on="2027-03-01"),
    ],
)
def test_odd_limits_are_skipped_and_never_cost_the_records_tokens(limits: Any) -> None:
    body = comment(limits)
    assert rows_of(body) == []
    record = record_from_comment(body)
    assert record is not None and len(record.rows) == 5


def test_a_good_part_counts_beside_an_odd_one() -> None:
    assert values(rows_of(comment(reading(weekly=None)))) == [("2027-01-01", None, None, None, 12)]
    assert values(rows_of(comment(reading(five="x")))) == [("2027-01-01", 40.5, 25, 5, None)]


# ---------- the table ----------


@needs_postgres
def test_the_table_is_behind_row_level_security_and_both_logins_still_work(
    logins: Logins,
) -> None:
    """The collector owns the table, so it writes all the same; Grafana's login reads
    through the policy that the same run adds, from the first run on."""
    source = source_for(comment(reading()))
    with logins.connect(logins.collector) as conn:
        for _ in range(2):  # a second run gives the same rows
            assert [r.ok for r in Collector(conn, [source]).run(TODAY)] == [True]
            assert grafana_read_problem(conn, logins.grafana) is None  # as collect-metrics does
        security = "SELECT relrowsecurity FROM pg_class WHERE oid = 'metrics.plan_limits'::regclass"
        assert conn.execute(security).fetchone() == (True,)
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

NOW_SQL = "now() AT TIME ZONE 'Asia/Jerusalem'"
WEEKLY, NEWEST = "Weekly limit used, newest reading", "Newest reading of the weekly limit"
PER_DAY, HIGHEST = "Weekly limit used per day", "Highest 5-hour limit use per day"


def panels() -> list[dict[str, Any]]:
    board = json.loads((DASHBOARDS_DIR / "agent-tokens.json").read_text())
    return dashboard_panels(board)


def test_the_limits_are_at_the_top_of_the_dashboard() -> None:
    assert [p["title"] for p in panels()[:4]] == [WEEKLY, NEWEST, PER_DAY, HIGHEST]
    others = min(p["gridPos"]["y"] for p in panels()[4:])
    for panel in panels()[:4]:
        assert panel["gridPos"]["y"] + panel["gridPos"]["h"] <= others
        assert "Claude's own usage page" in panel["description"]  # where the live number is
    # true before the first reading, and after a reset
    assert panels()[0]["fieldConfig"]["defaults"]["noValue"] == "No current reading"


@needs_postgres
def test_the_panels_never_show_a_week_that_is_over_as_current(admin: psycopg.Connection) -> None:
    before = comment(
        reading(99.6, 88.0, weekly_read_hour="2027-01-01T01:00:00Z"),
        since="2026-12-31T02:00:00Z", until="2027-01-01T02:00:00Z",
    )  # fmt: skip
    empty = comment(None, since="2027-01-02T02:00:00Z", until="2027-01-03T02:00:00Z")
    sources = [source_for(before, comment(reading()), empty)]
    assert [r.ok for r in Collector(admin, sources).run(TODAY)] == [True]
    sql = {p["title"]: p["targets"][0]["rawSql"] for p in panels()[:4]}

    def run(title: str, now: str = "2027-01-03 12:00") -> list[tuple[Any, ...]]:
        query = sql[title].replace(NOW_SQL, f"timestamp '{now}'")
        query = query.replace("$__timeFilter(day)", "day BETWEEN '2026-12-01' AND '2027-01-31'")
        assert "now()" not in query and "$" not in query
        return admin.execute(query).fetchall()

    # the newest reading, also when the newest day has none
    assert run(WEEKLY) == [(40.5,)]
    assert run(NEWEST) == [("40.5%", "Sat 02 Jan 01:00", "Wed 06 Jan", "Current week")]
    # on the day of the reset the hour isn't known: it shows, and says so
    assert run(WEEKLY, "2027-01-06 23:00") == [(40.5,)]
    assert run(NEWEST, "2027-01-06 08:00")[0][3] == "Resets today: may be lower by now"
    # after it, with no newer reading: no number
    assert run(WEEKLY, "2027-01-07 00:00") == [(None,)]
    assert run(NEWEST, "2027-01-07 00:00") == [
        ("-", "Sat 02 Jan 01:00", "Wed 06 Jan", "Reset since then: not current")
    ]
    days = [datetime(2026, 12, 31), datetime(2027, 1, 1)]
    assert run(PER_DAY) == [(days[0], 99.6), (days[1], 40.5)]
    assert run(HIGHEST) == [(days[0], 88.0), (days[1], 12.0)]


@needs_postgres
def test_the_panels_are_empty_without_readings(admin: psycopg.Connection) -> None:
    assert [r.ok for r in Collector(admin, [source_for()]).run(TODAY)] == [True]
    for panel in panels()[:4]:
        query = panel["targets"][0]["rawSql"].replace("$__timeFilter(day)", "true")
        assert admin.execute(query).fetchall() == []


def test_the_tokens_of_a_record_with_limits_are_counted_as_before() -> None:
    """The two sources read the same comments, each its own part."""
    log = limited(nightly_thread(), "2027-01-02T01:41:12.5Z", weekly=0.44, five=0.3)
    record = record_of(log)
    github = FakeGitHub()
    github.issue_comments[RECORDS_ISSUE] = [pu.comment_body(pu.render(record), record)]
    rows = AgentTokensSource(github.client()).rows(FIRST, TODAY)
    assert sum(r.total_tokens for r in rows) == record["total"]["total"]
    assert DAY_SID not in json.dumps(record)
