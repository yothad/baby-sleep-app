"""Grafana's login must see every row the collector stores (#436).

On 22 Dec 2026 row level security was on for nine tables of staging's ``metrics`` schema
with no policy: ``metrics_grafana`` read 0 rows without an error, and the daily job was
green. These run on Postgres only (``TEST_DATABASE_URL``), with the staging logins and
their real rights (``tests/metrics_db.py``).
"""

# S608: the SQL here is built from the test's own constants and random login names, never
# from outside input.
# ruff: noqa: S608

import uuid
from datetime import date
from functools import partial

import psycopg
import pytest
from typer.testing import CliRunner

from baby_sleep import cli
from baby_sleep.project_metrics.code_changes import CodeChangeRow
from baby_sleep.project_metrics.grafana_access import grafana_read_problem
from baby_sleep.project_metrics.schema import METRICS_SCHEMA, apply_schema, metrics_columns
from tests.metrics_db import Logins, libpq_url, needs_postgres, role_exists

pytestmark = needs_postgres

TODAY = date(2026, 12, 20)

# What Yotam may have run by hand on staging, as ``postgres`` (the SQL of issue #436).
SQL_RUN_BY_HAND = """
DO $$
DECLARE t record;
BEGIN
  FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'metrics' LOOP
    EXECUTE format('DROP POLICY IF EXISTS metrics_grafana_reads ON metrics.%I', t.tablename);
    EXECUTE format('CREATE POLICY metrics_grafana_reads ON metrics.%I FOR SELECT
                    TO metrics_grafana USING (true)', t.tablename);
  END LOOP;
END $$;
"""


def tables(conn: psycopg.Connection) -> list[str]:
    return sorted({column.table for column in metrics_columns(conn)})


def fill_and_hide(admin: psycopg.Connection, logins: Logins) -> None:
    """Every table as the collector makes it, plus one row in two of them, then row level
    security switched on for all with no policy, as it was found on staging. (Since #443
    the setup SQL gives each table Grafana's policy, and ``schema.sql`` switches row level
    security on: the policies are dropped to get back to that state.)"""
    with logins.connect(logins.collector) as conn:
        apply_schema(conn)
        conn.execute(
            f"INSERT INTO {METRICS_SCHEMA}.code_changes VALUES (%s, 'bug', 'no', 2, 0, 0, 0, 0)",
            (TODAY,),
        )
    for table in tables(admin):
        admin.execute(f"ALTER TABLE {METRICS_SCHEMA}.{table} ENABLE ROW LEVEL SECURITY")
    for _, on_table, policy in policies(admin):
        admin.execute(f"DROP POLICY {policy} ON {on_table}")


def row_counts(conn: psycopg.Connection, names: list[str]) -> dict[str, int]:
    counts = {}
    for name in names:
        row = conn.execute(f"SELECT count(*) FROM {METRICS_SCHEMA}.{name}").fetchone()
        assert row is not None
        counts[name] = row[0]
    return counts


def policies(conn: psycopg.Connection) -> list[tuple[object, ...]]:
    return conn.execute(
        "SELECT p.oid, p.polrelid::regclass::text, p.polname FROM pg_policy p "
        "JOIN pg_class c ON c.oid = p.polrelid "
        "WHERE c.relnamespace = %s::regnamespace ORDER BY 2, 3",
        (METRICS_SCHEMA,),
    ).fetchall()


def test_grafana_reads_every_row_and_writes_none_with_row_level_security_on(
    admin: psycopg.Connection, logins: Logins
) -> None:
    fill_and_hide(admin, logins)
    names = tables(admin)
    stored = row_counts(admin, names)
    assert stored["code_changes"] == 1 and stored["schema_version"] > 0
    with logins.connect(logins.grafana) as grafana:
        assert set(row_counts(grafana, names).values()) == {0}  # the bug: no row, no error

    with logins.connect(logins.collector) as conn:
        assert grafana_read_problem(conn, logins.grafana) is None

    with logins.connect(logins.grafana) as grafana:
        assert row_counts(grafana, names) == stored
        grafana.execute("SET default_transaction_read_only = off")
        for name in names:
            for statement in (
                f"INSERT INTO {METRICS_SCHEMA}.{name} DEFAULT VALUES",
                f"UPDATE {METRICS_SCHEMA}.{name} SET day = day",
                f"DELETE FROM {METRICS_SCHEMA}.{name}",
            ):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    grafana.execute(statement)


def test_a_new_table_gets_the_policy_and_a_second_run_changes_nothing(
    admin: psycopg.Connection, logins: Logins
) -> None:
    """Whichever version added the table, and before row level security is switched on."""
    with logins.connect(logins.collector) as conn:
        assert grafana_read_problem(conn, logins.grafana) is None
        conn.execute(f"CREATE TABLE {METRICS_SCHEMA}.later (day date, n integer)")
        conn.execute(f"INSERT INTO {METRICS_SCHEMA}.later VALUES (%s, 3)", (TODAY,))
        assert grafana_read_problem(conn, logins.grafana) is None
        made = policies(admin)
        assert [row[1] for row in made] == [f"{METRICS_SCHEMA}.{t}" for t in tables(admin)]
        assert grafana_read_problem(conn, logins.grafana) is None
        assert policies(admin) == made  # the same policies, not new ones
    admin.execute(f"ALTER TABLE {METRICS_SCHEMA}.later ENABLE ROW LEVEL SECURITY")
    with logins.connect(logins.grafana) as grafana:
        assert row_counts(grafana, ["later"]) == {"later": 1}


def test_policies_made_by_hand_are_accepted(admin: psycopg.Connection, logins: Logins) -> None:
    fill_and_hide(admin, logins)
    with logins.connect(logins.supabase_admin) as conn:
        conn.execute(SQL_RUN_BY_HAND.replace("metrics_grafana USING", f"{logins.grafana} USING"))
    by_hand = policies(admin)
    assert len(by_hand) == len(tables(admin))
    with logins.connect(logins.collector) as conn:
        assert grafana_read_problem(conn, logins.grafana) is None
    assert policies(admin) == by_hand


@pytest.mark.parametrize(
    "clause",
    [
        "FOR SELECT TO CURRENT_USER USING (true)",
        "FOR SELECT USING (false)",
        "FOR DELETE USING (true)",
        "AS RESTRICTIVE FOR SELECT USING (true)",
    ],
)
def test_a_policy_of_that_name_that_shows_grafana_nothing_is_replaced(
    admin: psycopg.Connection, logins: Logins, clause: str
) -> None:
    fill_and_hide(admin, logins)
    admin.execute(f"CREATE POLICY metrics_grafana_reads ON {METRICS_SCHEMA}.code_changes {clause}")
    with logins.connect(logins.collector) as conn:
        assert grafana_read_problem(conn, logins.grafana) is None
    with logins.connect(logins.grafana) as grafana:
        assert row_counts(grafana, ["code_changes"]) == {"code_changes": 1}


def test_a_hidden_table_the_collector_cannot_repair_is_named(
    admin: psycopg.Connection, logins: Logins
) -> None:
    """A table someone else owns: the collector can't add a policy to it, so it says so,
    and still repairs its own tables. With row level security off, nothing is hidden."""
    fill_and_hide(admin, logins)
    admin.execute(f"CREATE TABLE {METRICS_SCHEMA}.a_foreign (day date)")
    admin.execute(f"GRANT SELECT ON {METRICS_SCHEMA}.a_foreign TO {logins.grafana}")
    with logins.connect(logins.collector) as conn:
        assert grafana_read_problem(conn, logins.grafana) is None  # row level security off
        admin.execute(f"ALTER TABLE {METRICS_SCHEMA}.a_foreign ENABLE ROW LEVEL SECURITY")
        problem = grafana_read_problem(conn, logins.grafana)
        assert problem is not None
        assert "metrics.a_foreign" in problem and "code_changes" not in problem
        admin.execute(f"CREATE POLICY anyone ON {METRICS_SCHEMA}.a_foreign USING (true)")
        assert grafana_read_problem(conn, logins.grafana) is None  # a policy for PUBLIC counts


def test_a_table_grafana_has_no_select_right_on_is_named(
    admin: psycopg.Connection, logins: Logins
) -> None:
    """The collector only reports it: a right that was taken away is a person's to give back."""
    fill_and_hide(admin, logins)
    admin.execute(f"REVOKE SELECT ON {METRICS_SCHEMA}.code_changes FROM {logins.grafana}")
    with logins.connect(logins.collector) as conn:
        assert grafana_read_problem(conn, logins.grafana) == (
            "Grafana has no SELECT right on 'metrics.code_changes'; "
            "see docs/SETUP.md, Empty dashboards"
        )
        admin.execute(f"GRANT SELECT ON {METRICS_SCHEMA}.code_changes TO {logins.grafana}")
        assert grafana_read_problem(conn, logins.grafana) is None


def test_a_table_name_cannot_start_a_line_in_the_public_log(
    admin: psycopg.Connection, logins: Logins
) -> None:
    """GitHub Actions obeys a log line that starts with ``::error::``."""
    admin.execute(f'CREATE TABLE {METRICS_SCHEMA}."x\n::error::y\r::z" (day date)')
    admin.execute(f'ALTER TABLE {METRICS_SCHEMA}."x\n::error::y\r::z" ENABLE ROW LEVEL SECURITY')
    with logins.connect(logins.collector) as conn:
        problem = grafana_read_problem(conn, logins.grafana)
    assert problem is not None and "::error::y" in problem
    assert len(problem.splitlines()) == 1


def test_a_table_that_cannot_be_changed_is_named_and_the_ones_after_it_are_repaired(
    admin: psycopg.Connection, logins: Logins
) -> None:
    fill_and_hide(admin, logins)
    first, *others = tables(admin)
    with logins.connect(logins.collector) as conn, logins.connect(logins.grafana) as reader:
        conn.execute("SET lock_timeout = '100ms'")
        with reader.transaction():
            reader.execute(f"SELECT FROM {METRICS_SCHEMA}.{first}")  # holds a lock on it
            problem = grafana_read_problem(conn, logins.grafana)
        assert problem is not None
        assert f"the policy of 'metrics.{first}' failed (LockNotAvailable)" in problem
        assert {row[1] for row in policies(admin)} == {f"{METRICS_SCHEMA}.{t}" for t in others}
        assert grafana_read_problem(conn, logins.grafana) is None  # the next run


def test_a_database_without_grafanas_login_has_nothing_to_check(admin: psycopg.Connection) -> None:
    """A local database: no such login, so no policy can name it and nobody is misled."""
    apply_schema(admin)
    admin.execute(f"ALTER TABLE {METRICS_SCHEMA}.code_changes ENABLE ROW LEVEL SECURITY")
    assert not role_exists(admin, "metrics_grafana_nobody")
    assert grafana_read_problem(admin, "metrics_grafana_nobody") is None
    assert policies(admin) == []


def test_a_check_that_cannot_run_is_a_problem_not_a_crash(logins: Logins) -> None:
    conn = logins.connect(logins.collector)
    conn.close()
    assert grafana_read_problem(conn, logins.grafana) == "the check failed (OperationalError)"


class OneRow:
    """A source with one synthetic row."""

    name = "one row"
    table = "code_changes"
    row_model = CodeChangeRow

    def rows(self, first_day: date, last_day: date) -> list[CodeChangeRow]:
        return [CodeChangeRow(day=last_day, kind="bug", from_prd="no", prs=1, review_rounds=0,
                              reviewed_prs=0, qa_rounds=0, qa_prs=0)]  # fmt: skip


def test_the_command_is_red_when_grafana_sees_less_and_keeps_the_days_rows(
    admin: psycopg.Connection, logins: Logins, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("METRICS_DATABASE_URL", libpq_url(logins.collector, logins.password))
    monkeypatch.setattr(cli, "metrics_today", lambda: TODAY)
    monkeypatch.setattr(cli, "metrics_sources", lambda: [OneRow()])
    monkeypatch.setattr(
        cli, "grafana_read_problem", partial(grafana_read_problem, grafana_role=logins.grafana)
    )
    green = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert green.exit_code == 0, green.output
    assert green.output == "one row: 1 rows written\n"

    admin.execute(f"DELETE FROM {METRICS_SCHEMA}.code_changes")
    admin.execute(f"CREATE TABLE {METRICS_SCHEMA}.a_foreign (day date)")
    admin.execute(f"ALTER TABLE {METRICS_SCHEMA}.a_foreign ENABLE ROW LEVEL SECURITY")
    red = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert red.exit_code == 1
    assert "one row: 1 rows written" in red.output
    assert "dashboards: FAILED, the rows above are kept (" in red.output
    assert "metrics.a_foreign" in red.output
    assert logins.password not in red.output
    with logins.connect(logins.grafana) as grafana:
        assert row_counts(grafana, ["code_changes"]) == {"code_changes": 1}


def test_after_one_run_grafana_reads_every_row_of_every_table_with_row_level_security_on(
    admin: psycopg.Connection, logins: Logins, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#443 Done when 3: ``schema.sql`` switches row level security on for every table, and
    the same run adds Grafana's policies, so the run is green and Grafana sees every row."""
    monkeypatch.setenv("METRICS_DATABASE_URL", libpq_url(logins.collector, logins.password))
    monkeypatch.setattr(cli, "metrics_today", lambda: TODAY)
    monkeypatch.setattr(cli, "metrics_sources", lambda: [OneRow()])
    monkeypatch.setattr(
        cli, "grafana_read_problem", partial(grafana_read_problem, grafana_role=logins.grafana)
    )
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 0, result.output

    names = tables(admin)
    switched_on = admin.execute(
        "SELECT relname FROM pg_class WHERE relnamespace = %s::regnamespace "
        "AND relkind = 'r' AND relrowsecurity ORDER BY 1",
        (METRICS_SCHEMA,),
    ).fetchall()
    assert [row[0] for row in switched_on] == names
    stored = row_counts(admin, names)
    assert stored["code_changes"] == 1 and stored["schema_version"] > 0
    with logins.connect(logins.grafana) as grafana:
        assert row_counts(grafana, names) == stored


def test_another_login_given_a_table_by_mistake_reads_no_row(
    admin: psycopg.Connection, logins: Logins, monkeypatch: pytest.MonkeyPatch
) -> None:
    """#443 security review: the reason row level security is on in ``metrics``. A third
    login given ``USAGE`` on the schema and ``SELECT`` on a table by mistake has no policy,
    so after a run it reads no row (and gets no error), while Grafana reads them all."""
    monkeypatch.setenv("METRICS_DATABASE_URL", libpq_url(logins.collector, logins.password))
    monkeypatch.setattr(cli, "metrics_today", lambda: TODAY)
    monkeypatch.setattr(cli, "metrics_sources", lambda: [OneRow()])
    monkeypatch.setattr(
        cli, "grafana_read_problem", partial(grafana_read_problem, grafana_role=logins.grafana)
    )
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 0, result.output

    other = f"test_other_{uuid.uuid4().hex[:8]}"
    admin.execute(f"CREATE ROLE {other} LOGIN PASSWORD '{logins.password}'")
    try:
        admin.execute(f"GRANT USAGE ON SCHEMA {METRICS_SCHEMA} TO {other}")
        admin.execute(f"GRANT SELECT ON {METRICS_SCHEMA}.code_changes TO {other}")
        with logins.connect(other) as conn:
            assert row_counts(conn, ["code_changes"]) == {"code_changes": 0}
        with logins.connect(logins.grafana) as grafana:
            assert row_counts(grafana, ["code_changes"]) == {"code_changes": 1}
    finally:
        admin.execute(f"DROP OWNED BY {other}")
        admin.execute(f"DROP ROLE {other}")
