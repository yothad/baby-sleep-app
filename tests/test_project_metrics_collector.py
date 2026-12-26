"""The daily collector, its workflow and the Code changes dashboard (#380, PRD 0004).

The collector's tests run on a local throwaway Postgres (``TEST_DATABASE_URL``) with a
fake GitHub (``tests/fake_github.py``): synthetic PRs, never the real API. Without
``TEST_DATABASE_URL`` they are skipped, except the checks of the workflow file, the
dashboard file and the connection options at the bottom.
"""

# S608: the SQL here is built from the test's own constants, never from outside input.
# ruff: noqa: S608

import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from pydantic import BaseModel
from typer.testing import CliRunner

from baby_sleep import cli, tuning
from baby_sleep.project_metrics import collector as collector_module
from baby_sleep.project_metrics.app_usage import READ_URL_VARIABLES
from baby_sleep.project_metrics.code_changes import CodeChangeRow, CodeChangesSource
from baby_sleep.project_metrics.collector import Collector, MetricsSource, recompute_window
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR, DATA_SOURCE_NAME
from baby_sleep.project_metrics.schema import (
    METRICS_SCHEMA,
    SCHEMA_SQL,
    SCHEMA_VERSION,
    apply_schema,
    environment_problems,
    label_value_problem,
    label_value_problems,
    metrics_columns,
    privacy_problems,
)
from tests.fake_github import FakeGitHub, FakePR
from tests.metrics_db import Logins, Readers, libpq_url, needs_postgres

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "project-metrics.yml"
DASHBOARD = DASHBOARDS_DIR / "code-changes.json"
SECRET = "METRICS_COLLECTOR_DB_URL"

TODAY = date(2026, 12, 20)
TABLE = f"{METRICS_SCHEMA}.code_changes"


def merged(day: date, hour: int = 12) -> datetime:
    return datetime(day.year, day.month, day.day, hour, tzinfo=UTC)


@pytest.fixture
def github() -> FakeGitHub:
    """A few synthetic PRs over the last days, one with review and QA rounds."""
    fake = FakeGitHub()
    fake.prs = [
        FakePR(1, "fix(log): a", merged(TODAY - timedelta(days=3)),
               comments=["Review: approve", "QA: passed"]),
        FakePR(2, "feat(ui): b", merged(TODAY - timedelta(days=2))),
        FakePR(3, "chore: c", merged(TODAY - timedelta(days=2))),
    ]  # fmt: skip
    return fake


def table_rows(conn: psycopg.Connection) -> list[tuple[Any, ...]]:
    return conn.execute(f"SELECT * FROM {TABLE} ORDER BY day, kind, from_prd").fetchall()


class BrokenSource:
    """A source whose rows can't all be written (two rows with the same key)."""

    name = "broken"
    table = "code_changes"
    row_model = CodeChangeRow

    def rows(self, first_day: date, last_day: date) -> Sequence[BaseModel]:
        row = CodeChangeRow(day=last_day, kind="bug", from_prd="no", prs=1, review_rounds=0,
                            reviewed_prs=0, qa_rounds=0, qa_prs=0)  # fmt: skip
        return [row, row]


# ---------- writing: idempotent, fills missed days, all or nothing ----------


@needs_postgres
def test_two_runs_give_the_same_rows(admin: psycopg.Connection, github: FakeGitHub) -> None:
    collector = Collector(admin, [CodeChangesSource(github.client())])
    first = collector.run(TODAY)
    rows = table_rows(admin)
    second = collector.run(TODAY)
    assert table_rows(admin) == rows
    assert [r.rows for r in first] == [r.rows for r in second] == [3]
    assert len(rows) == 3


@needs_postgres
def test_a_missed_day_is_filled_by_the_next_run(
    admin: psycopg.Connection, github: FakeGitHub
) -> None:
    """Run on day D; no run on D+1; the run on D+2 writes D+1's PRs too."""
    Collector(admin, [CodeChangesSource(github.client())]).run(TODAY)
    skipped = TODAY + timedelta(days=1)
    github.prs.append(FakePR(4, "fix: on the skipped day", merged(skipped)))
    Collector(admin, [CodeChangesSource(github.client())]).run(TODAY + timedelta(days=2))
    days = [row[0] for row in table_rows(admin)]
    assert skipped in days


@needs_postgres
def test_days_before_the_window_are_kept(admin: psycopg.Connection, github: FakeGitHub) -> None:
    """Only the recomputed days are replaced; older history stays as it was."""
    apply_schema(admin)
    first_day, _ = recompute_window(TODAY)
    old_day = first_day - timedelta(days=1)
    admin.execute(f"INSERT INTO {TABLE} VALUES (%s, 'chore', 'no', 4, 0, 0, 0, 0)", (old_day,))
    Collector(admin, [CodeChangesSource(github.client())]).run(TODAY)
    assert (old_day, "chore", "no", 4, 0, 0, 0, 0) in table_rows(admin)
    assert recompute_window(TODAY) == (TODAY - timedelta(days=34), TODAY)
    assert tuning.METRICS_RECOMPUTE_DAYS == 35


@needs_postgres
def test_when_github_fails_the_earlier_rows_stay_and_the_run_fails(
    admin: psycopg.Connection, github: FakeGitHub
) -> None:
    Collector(admin, [CodeChangesSource(github.client())]).run(TODAY)
    before = table_rows(admin)
    github.fail_with = 403
    results = Collector(admin, [CodeChangesSource(github.client())]).run(TODAY)
    assert table_rows(admin) == before
    assert [(r.ok, r.error) for r in results] == [
        (False, "GitHub: GET /repos/example/repo/pulls: 403")
    ]


@needs_postgres
def test_a_source_that_fails_while_writing_leaves_nothing_half_written(
    admin: psycopg.Connection, github: FakeGitHub
) -> None:
    """The delete and the inserts are one transaction: a failed insert undoes the delete.

    The broken source runs last, so nothing writes the table after it: without the
    transaction its delete would leave the table empty. The good source before it is
    still written.
    """
    good = CodeChangesSource(github.client())
    Collector(admin, [good]).run(TODAY)
    before = table_rows(admin)
    assert before
    sources: list[MetricsSource] = [good, BrokenSource()]
    results = Collector(admin, sources).run(TODAY)
    assert table_rows(admin) == before
    assert [(r.name, r.ok, r.error) for r in results] == [
        ("code changes", True, None),
        ("broken", False, "UniqueViolation"),  # the type only: never a row or a URL
    ]


# ---------- privacy: the new table passes slice 1's rules, and so do its values ----------


@needs_postgres
def test_the_new_table_passes_the_privacy_rules(
    admin: psycopg.Connection, github: FakeGitHub
) -> None:
    Collector(admin, [CodeChangesSource(github.client())]).run(TODAY)
    tables = {c.table for c in metrics_columns(admin)}
    assert "code_changes" in tables
    assert privacy_problems(metrics_columns(admin)) == []
    assert environment_problems(admin) == []
    assert label_value_problems(admin) == []  # the values written, not only the names
    assert {row[1] for row in table_rows(admin)} <= {"bug", "feature", "chore", "analysis"}
    assert {row[2] for row in table_rows(admin)} <= {"yes", "no"}


@needs_postgres
def test_label_columns_refuse_any_value_outside_their_list(admin: psycopg.Connection) -> None:
    """The database itself holds the labels to their fixed lists (CHECK constraints)."""
    apply_schema(admin)
    for kind, from_prd in (("a@b.co", "no"), ("bug", "may")):
        with pytest.raises(psycopg.errors.CheckViolation):
            admin.execute(
                f"INSERT INTO {TABLE} VALUES ('2026-12-20', %s, %s, 1, 0, 0, 0, 0)",
                (kind, from_prd),
            )


@needs_postgres
def test_the_label_value_check_catches_an_email_or_a_uuid(admin: psycopg.Connection) -> None:
    apply_schema(admin)
    admin.execute(f"CREATE TABLE {METRICS_SCHEMA}.bad (day date, model varchar(40), n int)")
    admin.execute(
        f"INSERT INTO {METRICS_SCHEMA}.bad VALUES ('2026-12-20', 'a@example.com', 1),"
        "('2026-12-20', '0b9c1d2e-1111-4222-8333-444455556666', 1), ('2026-12-20', 'gpt-4o', 1)"
    )
    assert label_value_problems(admin) == [
        "metrics.bad.model: a stored value looks like a UUID",
        "metrics.bad.model: a stored value has characters a label from a fixed list never has",
    ]


@pytest.mark.parametrize(
    "value", ["bug", "claude-opus-4", "openai/gpt-oss-120b", "gemini-2.0-flash", "CI"]
)
def test_ordinary_labels_pass_the_value_check(value: str) -> None:
    assert label_value_problem(value) is None


@pytest.mark.parametrize("value", ["a@b.co", "two words\nline", "+972501234567", " bug", ""])
def test_people_and_free_text_fail_the_value_check(value: str) -> None:
    assert label_value_problem(value) is not None


@needs_postgres
def test_an_environment_column_needs_a_prod_or_dev_check(admin: psycopg.Connection) -> None:
    """From the review of #388: every table with ``environment`` holds it to prod/dev."""
    apply_schema(admin)
    admin.execute(f"CREATE TABLE {METRICS_SCHEMA}.loose (day date, environment varchar(4))")
    admin.execute(
        f"CREATE TABLE {METRICS_SCHEMA}.strict (day date, environment varchar(4) "
        "CHECK (environment IN ('prod', 'dev')))"
    )
    admin.execute(
        f"CREATE TABLE {METRICS_SCHEMA}.wider (day date, environment varchar(4) "
        "CHECK (environment IN ('prod', 'dev', 'test')))"
    )
    assert environment_problems(admin) == [
        "metrics.loose.environment: needs CHECK (environment IN ('prod', 'dev'))",
        "metrics.wider.environment: needs CHECK (environment IN ('prod', 'dev'))",
    ]


# ---------- the logins: the collector writes, Grafana reads ----------


@needs_postgres
def test_the_collector_login_runs_and_grafana_reads_the_new_table(
    logins: Logins, github: FakeGitHub
) -> None:
    """As on staging: the collector applies schema version 2 and writes as itself."""
    with logins.connect(logins.collector) as conn:
        results = Collector(conn, [CodeChangesSource(github.client())]).run(TODAY)
    assert [r.ok for r in results] == [True]
    with logins.connect(logins.grafana) as conn:
        assert conn.execute(f"SELECT sum(prs) FROM {TABLE}").fetchone() == (3,)
        assert conn.execute(f"SELECT max(version) FROM {METRICS_SCHEMA}.schema_version")
        with pytest.raises(psycopg.Error):
            conn.execute(f"DELETE FROM {TABLE}")


def test_schema_version_constant_matches_the_schema_file() -> None:
    versions = re.findall(r"VALUES \((\d+)\) ON CONFLICT", SCHEMA_SQL.read_text())
    assert [int(v) for v in versions] == list(range(1, SCHEMA_VERSION + 1))


# ---------- the command ----------


@pytest.fixture
def fake_github_cli(github: FakeGitHub, monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    """The command's GitHub calls go to the fake; its date is TODAY."""
    monkeypatch.setattr(cli, "github_transport", github.transport)
    monkeypatch.setattr(cli, "metrics_today", lambda: TODAY)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/repo")
    monkeypatch.setenv("GITHUB_TOKEN", "test-token-value")
    # The usage-by-service sources (#382) have their own tests
    # (test_project_metrics_usage.py); here they are left without their settings.
    for name in (*READ_URL_VARIABLES.values(), "RENDER_API_KEY"):  # no key: Render skipped
        monkeypatch.delenv(name, raising=False)
    return github


def test_command_without_the_secret_fails_and_changes_nothing(
    fake_github_cli: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("METRICS_DATABASE_URL", raising=False)
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 1
    assert "METRICS_DATABASE_URL is not set" in result.output
    assert fake_github_cli.requests == []  # nothing was even read


@needs_postgres
def test_command_writes_and_prints_row_counts_only(
    readers: Readers,
    admin: psycopg.Connection,
    fake_github_cli: FakeGitHub,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_github_cli.prs[0].title = "fix(log): Secret Title Marker"
    monkeypatch.setenv("METRICS_DATABASE_URL", libpq_url())
    # Since #382 the run also reads the two app databases (here: the test database, with
    # the app's tables and, since #383, the counting functions that ``readers`` created);
    # without them it ends red.
    for name in READ_URL_VARIABLES.values():
        monkeypatch.setenv(name, libpq_url())
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 0, result.output
    # No usage record on the fake's records issue: the agent tokens source writes nothing.
    assert result.output.split("\n")[:3] == [
        "code changes: 3 rows written",
        "agent tokens: 0 rows written",
        "plan limits: 0 rows written",
    ]
    assert len(table_rows(admin)) == 3


@needs_postgres
def test_command_fails_when_a_source_fails_and_prints_no_secret(
    admin: psycopg.Connection, fake_github_cli: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_github_cli.fail_with = 401
    monkeypatch.setenv("METRICS_DATABASE_URL", libpq_url())
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 1
    assert "code changes: FAILED, earlier rows kept (GitHub: GET" in result.output
    assert "test-token-value" not in result.output
    assert "postgres:" not in result.output  # no part of the connection string


def test_command_with_an_unreachable_database_names_no_url(
    fake_github_cli: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "postgresql://metrics_collector:pa55word@127.0.0.1:1/postgres"
    monkeypatch.setenv("METRICS_DATABASE_URL", url)
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 1
    assert "The metrics database failed (OperationalError)" in result.output
    assert "pa55word" not in result.output and "127.0.0.1" not in result.output


def test_command_names_only_the_type_of_any_other_error(
    fake_github_cli: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Not only database errors: any error's message may quote the connection string."""
    marker = "postgresql://metrics_collector:SECRET-MARKER@pooler.example.com/postgres"

    def broken_connect(database_url: str) -> None:
        raise RuntimeError(f"could not use {marker}")

    monkeypatch.setattr(cli, "connect", broken_connect)
    monkeypatch.setenv("METRICS_DATABASE_URL", marker)
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 1
    assert "The collector stopped (RuntimeError): nothing was collected." in result.output
    assert "SECRET-MARKER" not in result.output


def test_tracebacks_never_show_local_variables() -> None:
    """A traceback in a public log must not print a command's locals (a connection
    string, a token): set on the app, not left to Typer's default."""
    assert cli.app.pretty_exceptions_show_locals is False


def test_dry_run_prints_rows_without_a_database(
    fake_github_cli: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("METRICS_DATABASE_URL", raising=False)
    # CI sets it, and a dry run is refused there (its rows would be in a public log).
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    result = CliRunner().invoke(cli.app, ["collect-metrics", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "code changes: 3 rows" in result.output
    assert "2026-12-17  bug  no  1  1  1  1  1" in result.output


@pytest.mark.parametrize(
    ("url", "sslmode"),
    [
        ("postgresql://u:p@aws-0-eu-central-1.pooler.supabase.com:5432/postgres", "require"),
        ("postgresql://u:p@db.example.com/postgres?sslmode=verify-full", "verify-full"),
        ("postgresql+psycopg://u:p@db.example.com/postgres", "require"),
        ("postgresql://u:p@localhost:5432/test_db", None),
    ],
)
def test_a_remote_database_is_reached_with_tls_by_default(
    url: str, sslmode: str | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    def fake_connect(conninfo: str, **kwargs: Any) -> None:
        seen.update(psycopg.conninfo.conninfo_to_dict(conninfo), **kwargs)

    monkeypatch.setattr(psycopg, "connect", fake_connect)  # the module the collector uses
    collector_module.connect(url)
    assert seen.get("sslmode") == sslmode
    assert seen["autocommit"] is True


# ---------- the workflow file ----------


def load_workflow() -> dict[Any, Any]:
    data: dict[Any, Any] = yaml.safe_load(WORKFLOW.read_text())
    return data


def test_workflow_runs_daily_and_by_hand_with_a_timeout() -> None:
    workflow = load_workflow()
    triggers = workflow.get("on", workflow.get(True))  # YAML reads a bare `on` as True
    assert triggers is not None
    assert triggers["schedule"] == [{"cron": "10 6 * * *"}]  # 06:10 UTC
    assert "workflow_dispatch" in triggers
    (job,) = workflow["jobs"].values()
    assert job["timeout-minutes"] == 10
    assert workflow["concurrency"]["group"] == "project-metrics"


def test_workflow_permissions_are_read_only() -> None:
    assert load_workflow()["permissions"] == {
        "contents": "read",
        "pull-requests": "read",
        "issues": "read",
        "actions": "read",
    }


def test_workflow_gives_the_secret_to_one_step_only() -> None:
    """The collector's secret; the three of #382 go to the same step and no other
    (``test_workflow_gives_each_secret_to_the_collect_step_only``)."""
    text = WORKFLOW.read_text()
    assert text.count(f"secrets.{SECRET}") == 1
    (job,) = load_workflow()["jobs"].values()
    with_secret = [s for s in job["steps"] if "secrets." in json.dumps(s.get("env", {}))]
    assert len(with_secret) == 1 and SECRET in json.dumps(with_secret[0]["env"])
    assert "baby-sleep collect-metrics" in with_secret[0]["run"]
    assert "env" not in job and "env" not in load_workflow()


# ---------- the dashboard file ----------


def dashboard() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DASHBOARD.read_text())
    return data


def panel_sql() -> dict[str, str]:
    return {p["title"]: t["rawSql"] for p in dashboard()["panels"] for t in p["targets"]}


def test_dashboard_reads_only_code_changes_through_the_metrics_data_source() -> None:
    board = dashboard()
    assert board["time"] == {"from": "now-30d", "to": "now"}
    assert board["timezone"] == "utc"
    (variable,) = board["templating"]["list"]
    assert variable["regex"] == f"/^{DATA_SOURCE_NAME}$/"
    for panel in board["panels"]:
        assert panel["datasource"]["uid"] == "${metrics_db}"
    for title, sql in panel_sql().items():
        assert re.findall(r"metrics\.\w+", sql) == ["metrics.code_changes"], title


def grafana_macros(sql: str, first: date, last: date) -> str:
    """Grafana's Postgres macros, as Grafana expands them for the time range."""
    return sql.replace(
        "$__timeFilter(day)", f"day BETWEEN '{first}T00:00:00Z' AND '{last}T23:59:59Z'"
    )


@needs_postgres
def test_dashboard_queries_give_the_expected_numbers(
    admin: psycopg.Connection, github: FakeGitHub
) -> None:
    """Every panel's SQL runs on the real table with synthetic rows (Done when: screen 2
    shows counts, average rounds, with and without a PRD)."""
    github.prs.append(
        FakePR(4, "fix(log): d", merged(TODAY - timedelta(days=3)),
               comments=["Review: changes requested (round 1)", "Review: approve",
                         "QA: failed", "QA: passed"]),
    )  # fmt: skip
    Collector(admin, [CodeChangesSource(github.client())]).run(TODAY)
    first, last = TODAY - timedelta(days=29), TODAY
    results = {
        title: admin.execute(grafana_macros(sql, first, last)).fetchall()
        for title, sql in panel_sql().items()
    }
    assert results["PRs merged into dev"] == [(4,)]
    assert results["Review rounds per PR"] == [(1.5,)]  # 3 rounds over 2 reviewed PRs
    assert results["QA rounds per PR"] == [(1.5,)]
    assert results["From a PRD"] == [(0.0,)]
    day17, day18 = (
        datetime.combine(TODAY - timedelta(days=d), datetime.min.time()) for d in (3, 2)
    )
    assert results["PRs merged per day, by kind"] == [
        (day17, "bug", 2), (day18, "chore", 1), (day18, "feature", 1)
    ]  # fmt: skip
    assert results["Average rounds per PR, per day"] == [(day17, 1.5, 1.5), (day18, None, None)]
    assert results["PRs per day, with and without a PRD"] == [
        (day17, "without a PRD", 2), (day18, "without a PRD", 2)
    ]  # fmt: skip
