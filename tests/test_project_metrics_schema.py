"""The ``metrics`` schema on staging and its two logins (#379, PRD 0004 slice 1).

These run on Postgres only (``TEST_DATABASE_URL``, a local throwaway database, like CI's):
the schema, the logins and their rights are Postgres features with no SQLite equivalent.
Without ``TEST_DATABASE_URL`` they are skipped, except the pure checks at the bottom.

Logins (roles) are shared by the whole Postgres server, not one database, so each test
gives the two logins a unique suffix and drops them afterwards: parallel workers
(``pytest -n auto``) never see each other's logins.
"""

# S608: the SQL here is built from the test's own constants and random login names, never
# from outside input.
# ruff: noqa: S608

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import psycopg
import pytest
from sqlalchemy.engine import make_url
from typer.testing import CliRunner

from baby_sleep import cli
from baby_sleep.config import Settings
from baby_sleep.project_metrics.logins import (
    COLLECTOR_ROLE,
    GRAFANA_ROLE,
    LOGINS_SQL,
    scram_sha256_verifier,
    staging_setup_sql,
)
from baby_sleep.project_metrics.schema import (
    METRICS_SCHEMA,
    SCHEMA_SQL,
    Column,
    apply_schema,
    metrics_columns,
    privacy_problems,
)

PG_URL = os.environ.get("TEST_DATABASE_URL")
needs_postgres = pytest.mark.skipif(not PG_URL, reason="needs TEST_DATABASE_URL (Postgres)")


def _libpq_url(user: str | None = None, password: str | None = None) -> str:
    """The test database's URL in the form psycopg takes, optionally as another login."""
    assert PG_URL
    url = make_url(Settings(database_url=PG_URL).database_url).set(drivername="postgresql")
    # Only ever a local database: these tests create logins and drop schemas.
    assert url.host in ("localhost", "127.0.0.1", "::1"), url.host
    if user is not None:
        url = url.set(username=user, password=password)
    return url.render_as_string(hide_password=False)


@pytest.fixture
def admin() -> Iterator[psycopg.Connection]:
    """A superuser connection to a test database with no ``metrics`` schema."""
    with psycopg.connect(_libpq_url(), autocommit=True) as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {METRICS_SCHEMA} CASCADE")
        yield conn
        conn.execute(f"DROP SCHEMA IF EXISTS {METRICS_SCHEMA} CASCADE")


@dataclass
class Logins:
    """The three logins of a test, with their passwords."""

    supabase_admin: str
    collector: str
    grafana: str
    app_table: str
    password: str = "test-only-password"  # a local throwaway database

    def connect(self, role: str) -> psycopg.Connection:
        return psycopg.connect(_libpq_url(role, self.password), autocommit=True)


@pytest.fixture
def logins(admin: psycopg.Connection) -> Iterator[Logins]:
    """The staging setup run as Yotam would run it, under test-only login names.

    Supabase's ``postgres`` login isn't a superuser: it may create logins and schemas, not
    much more. ``supabase_admin`` here has the same rights, so the setup is tested with the
    rights it will really have. The setup SQL is the one the PR gives Yotam, with the
    login names given a suffix (see the module docstring).
    """
    suffix = uuid.uuid4().hex[:8]
    names = Logins(
        supabase_admin=f"test_supa_admin_{suffix}",
        collector=f"{COLLECTOR_ROLE}_{suffix}",
        grafana=f"{GRAFANA_ROLE}_{suffix}",
        app_table=f"public.app_table_{suffix}",
    )
    db = admin.info.dbname
    admin.execute(
        f"CREATE ROLE {names.supabase_admin} LOGIN CREATEROLE PASSWORD '{names.password}'"
    )
    admin.execute(f'GRANT CREATE ON DATABASE "{db}" TO {names.supabase_admin}')
    # An app table in public, like the real ones, owned by the admin.
    admin.execute(f"CREATE TABLE {names.app_table} (id int, email text)")
    admin.execute(f"ALTER TABLE {names.app_table} OWNER TO {names.supabase_admin}")

    verifier = scram_sha256_verifier(names.password)
    sql = (
        staging_setup_sql(collector_verifier=verifier, grafana_verifier=verifier)
        .replace(COLLECTOR_ROLE, names.collector)
        .replace(GRAFANA_ROLE, names.grafana)
    )
    try:
        with names.connect(names.supabase_admin) as conn:
            conn.execute(sql)
        yield names
    finally:
        admin.execute(f"DROP SCHEMA IF EXISTS {METRICS_SCHEMA} CASCADE")
        admin.execute(f"DROP TABLE IF EXISTS {names.app_table}")
        for role in (names.collector, names.grafana, names.supabase_admin):
            if _role_exists(admin, role):
                admin.execute(f"DROP OWNED BY {role}")  # its rights, default rights included
                admin.execute(f"DROP ROLE {role}")


def _role_exists(conn: psycopg.Connection, role: str) -> bool:
    return conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None


def _snapshot(
    conn: psycopg.Connection,
) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]]]:
    """Every column of the ``metrics`` schema and the schema version rows, for comparing."""
    columns = conn.execute(
        "SELECT table_name, column_name, data_type, character_maximum_length, is_nullable "
        "FROM information_schema.columns WHERE table_schema = %s ORDER BY 1, 2",
        (METRICS_SCHEMA,),
    ).fetchall()
    rows = conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.schema_version ORDER BY 1").fetchall()
    return columns, rows


# ---------- the schema file ----------


@needs_postgres
def test_schema_file_applied_twice_leaves_the_same_schema(admin: psycopg.Connection) -> None:
    """Done when 1: "create if missing", so the collector can apply it on every run."""
    apply_schema(admin)
    first = _snapshot(admin)
    apply_schema(admin)  # no error the second time
    assert _snapshot(admin) == first
    assert first[0], "the schema file created no table"
    assert len(first[1]) == 1, "the schema version row is written once"


@needs_postgres
def test_schema_file_never_touches_other_schemas(admin: psycopg.Connection) -> None:
    """The file only creates things in ``metrics``: nothing new in public (PRD answer 6a)."""

    def public_tables() -> list[tuple[object, ...]]:
        return admin.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
        ).fetchall()

    before = public_tables()
    apply_schema(admin)
    assert public_tables() == before


# ---------- the privacy test (later slices' tables pass through it too) ----------


@needs_postgres
def test_every_metrics_column_is_a_day_an_environment_a_label_or_a_number(
    admin: psycopg.Connection,
) -> None:
    """Done when 3: no column in ``metrics`` can hold a person or free text."""
    apply_schema(admin)
    columns = metrics_columns(admin)
    assert columns, "no column found: the test would pass on nothing"
    assert privacy_problems(columns) == []


@needs_postgres
def test_the_privacy_test_catches_a_bad_column_in_the_database(admin: psycopg.Connection) -> None:
    """The same check fails as soon as a table with a person's column is added."""
    apply_schema(admin)
    admin.execute(f"CREATE TABLE {METRICS_SCHEMA}.bad (day date, user_id integer)")
    problems = privacy_problems(metrics_columns(admin))
    assert problems == ["metrics.bad.user_id: the name suggests a person or free text (user)"]


@needs_postgres
def test_the_privacy_test_reads_materialized_views_and_every_kind_of_column(
    admin: psycopg.Connection,
) -> None:
    """Every column is read from Postgres's catalog, so a materialized view (which
    ``information_schema`` leaves out) and a varchar's size are both seen."""
    apply_schema(admin)
    admin.execute(
        f"CREATE MATERIALIZED VIEW {METRICS_SCHEMA}.mv AS "
        "SELECT 1 AS parent_id, 'x'::text AS summary, 'y'::varchar(40) AS provider"
    )
    columns = {c.name: c for c in metrics_columns(admin) if c.table == "mv"}
    assert columns["provider"].data_type == "character varying"
    assert columns["provider"].max_length == 40
    assert privacy_problems(list(columns.values())) == [
        "metrics.mv.parent_id: the name suggests a person or free text (parent)",
        "metrics.mv.summary: type text is not a day, a label or a number",
    ]


# ---------- the two logins ----------


@needs_postgres
def test_grafana_login_reads_metrics_only_and_never_writes(logins: Logins) -> None:
    """Done when 2: select in ``metrics``; refused on ``public``; refused any write."""
    app_table = logins.app_table
    with logins.connect(logins.grafana) as conn:
        version = conn.execute(f"SELECT max(version) FROM {METRICS_SCHEMA}.schema_version")
        assert version.fetchone() == (1,)
        refused = [
            f"SELECT * FROM {app_table}",
            f"INSERT INTO {METRICS_SCHEMA}.schema_version (version) VALUES (99)",
            f"DELETE FROM {METRICS_SCHEMA}.schema_version",
            f"CREATE TABLE {METRICS_SCHEMA}.mine (day date)",
            "CREATE TABLE public.mine (day date)",
            f"INSERT INTO {app_table} VALUES (1, 'a@example.com')",
        ]
        for statement in refused:
            with pytest.raises(psycopg.Error):
                conn.execute(statement)


@needs_postgres
def test_grafana_login_sees_tables_the_collector_adds_later(logins: Logins) -> None:
    """Slices 2-5 add tables as the collector: Grafana can read them with no new grant."""
    with logins.connect(logins.collector) as conn:
        conn.execute(f"CREATE TABLE {METRICS_SCHEMA}.later (day date, n integer)")
        conn.execute(f"INSERT INTO {METRICS_SCHEMA}.later VALUES ('2026-12-20', 3)")
    with logins.connect(logins.grafana) as conn:
        assert conn.execute(f"SELECT n FROM {METRICS_SCHEMA}.later").fetchone() == (3,)


@needs_postgres
def test_collector_login_writes_metrics_and_is_refused_on_public(logins: Logins) -> None:
    """Done when 2: the collector creates and writes in ``metrics``; nothing in public."""
    app_table = logins.app_table
    with logins.connect(logins.collector) as conn:
        apply_schema(conn)  # the collector applies the schema file on every run (slice 2)
        conn.execute(f"CREATE TABLE IF NOT EXISTS {METRICS_SCHEMA}.counts (day date, n int)")
        conn.execute(f"INSERT INTO {METRICS_SCHEMA}.counts VALUES ('2026-12-20', 1)")
        conn.execute(f"DELETE FROM {METRICS_SCHEMA}.counts")
        for statement in (
            f"SELECT * FROM {app_table}",
            "CREATE TABLE public.mine (day date)",
            "CREATE SCHEMA other",
        ):
            with pytest.raises(psycopg.Error):
                conn.execute(statement)


@needs_postgres
def test_setup_check_query_finds_nothing_outside_metrics(logins: Logins) -> None:
    """The last query of the setup lists what either login could reach outside ``metrics``.

    Yotam runs it after the setup and expects no rows; here it must return none too.
    """
    with logins.connect(logins.supabase_admin) as conn:
        assert conn.execute(_check_query(logins)).fetchall() == []


def _check_query(logins: Logins) -> str:
    """The setup's last query (the check), for this test's login names."""
    sql = LOGINS_SQL.read_text(encoding="utf-8")
    check = sql[sql.index("-- CHECK") :]
    return check.replace(COLLECTOR_ROLE, logins.collector).replace(GRAFANA_ROLE, logins.grafana)


@needs_postgres
def test_setup_check_query_lists_exactly_the_planted_leaks(
    admin: psycopg.Connection, logins: Logins
) -> None:
    """The check is Yotam's only proof on real Supabase, whose own grants can't be
    reproduced here, so it must report each kind of leak, and nothing else."""
    db = admin.info.dbname
    column_table = f"{logins.app_table}_cols"
    admin.execute(f"CREATE TABLE {column_table} (id int, email text)")
    admin.execute(f"GRANT SELECT ON {logins.app_table} TO PUBLIC")  # both logins, via PUBLIC
    admin.execute(f"GRANT INSERT ON {METRICS_SCHEMA}.schema_version TO {logins.grafana}")
    admin.execute(f"GRANT CREATE ON SCHEMA public TO {logins.collector}")
    admin.execute(f'GRANT CREATE ON DATABASE "{db}" TO {logins.grafana}')
    admin.execute(f"GRANT SELECT (id) ON {column_table} TO {logins.collector}")  # one column
    try:
        with logins.connect(logins.supabase_admin) as conn:
            rows = conn.execute(_check_query(logins)).fetchall()
    finally:
        admin.execute(f"DROP TABLE {column_table}")
        admin.execute(f"REVOKE CREATE ON SCHEMA public FROM {logins.collector}")
    app = logins.app_table.removeprefix("public.")
    assert sorted(rows) == sorted(
        [
            (logins.collector, "public", app, "SELECT"),
            (logins.grafana, "public", app, "SELECT"),
            (logins.grafana, "metrics", "schema_version", "INSERT"),
            (logins.collector, "public", "(any new table)", "CREATE"),
            (logins.grafana, db, "(any new schema)", "CREATE"),
            (logins.collector, "public", column_table.removeprefix("public."), "SELECT"),
        ]
    )


@needs_postgres
def test_a_login_with_no_rights_cannot_reach_metrics(
    admin: psycopg.Connection, logins: Logins
) -> None:
    """Nobody but the two logins gets a right on ``metrics``: a bare login stands in for
    Supabase's ``anon`` and ``authenticated`` (and PUBLIC)."""
    outsider = f"test_outsider_{uuid.uuid4().hex[:8]}"
    admin.execute(f"CREATE ROLE {outsider} LOGIN PASSWORD '{logins.password}'")
    try:
        usage = admin.execute(
            "SELECT has_schema_privilege(%s, %s, 'USAGE')", (outsider, METRICS_SCHEMA)
        ).fetchone()
        assert usage == (False,)
        with logins.connect(outsider) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.schema_version")
    finally:
        admin.execute(f"DROP ROLE {outsider}")


@needs_postgres
def test_scram_verifier_lets_the_login_sign_in(admin: psycopg.Connection) -> None:
    """The verifier the setup command prints is accepted by Postgres for that password."""
    role = f"test_scram_{uuid.uuid4().hex[:8]}"
    admin.execute(f"CREATE ROLE {role} LOGIN PASSWORD '{scram_sha256_verifier('s3cret-pw')}'")
    try:
        with psycopg.connect(_libpq_url(role, "s3cret-pw")) as conn:
            assert conn.execute("SELECT current_user").fetchone() == (role,)
        with pytest.raises(psycopg.OperationalError):
            psycopg.connect(_libpq_url(role, "wrong-pw")).close()
    finally:
        admin.execute(f"DROP ROLE {role}")


# ---------- pure checks (no database) ----------


def test_privacy_rules_accept_days_environments_labels_and_numbers() -> None:
    columns = [
        Column("metrics", "t", "day", "date", None),
        Column("metrics", "t", "environment", "character varying", 4),
        Column("metrics", "t", "provider", "character varying", 40),
        Column("metrics", "t", "calls", "integer", None),
        Column("metrics", "t", "tokens", "bigint", None),
        Column("metrics", "t", "input_tokens", "bigint", None),
        Column("metrics", "t", "cost_usd", "numeric", None),
    ]
    assert privacy_problems(columns) == []


@pytest.mark.parametrize(
    ("column", "problem"),
    [
        (Column("metrics", "t", "baby_id", "integer", None), "name suggests"),
        (Column("metrics", "t", "parent_email", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "display_name", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "answer_content", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "notes", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "body_text", "integer", None), "name suggests"),
        (Column("metrics", "t", "Users", "integer", None), "name suggests"),
        (Column("metrics", "t", "summary", "text", None), "type text"),
        (Column("metrics", "t", "label", "character varying", 200), "longer than"),
        (Column("metrics", "t", "label", "character varying", None), "longer than"),
        (Column("metrics", "t", "at", "timestamp with time zone", None), "type timestamp"),
        (Column("metrics", "t", "who", "uuid", None), "type uuid"),
        (Column("metrics", "t", "raw", "jsonb", None), "type jsonb"),
        (Column("metrics", "t", "id", "integer", None), "an id"),
        (Column("metrics", "t", "session_id", "bigint", None), "an id"),
        (Column("metrics", "t", "parent_count", "integer", None), "name suggests"),
        (Column("metrics", "t", "person", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "consultants", "integer", None), "name suggests"),
        (Column("metrics", "t", "member_kind", "character varying", 20), "name suggests"),
        (Column("metrics", "t", "family", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "account_kind", "character varying", 20), "name suggests"),
        (Column("metrics", "t", "phone", "character varying", 20), "name suggests"),
        (Column("metrics", "t", "token_kind", "character varying", 20), "name suggests"),
        (Column("metrics", "t", "access_token", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "tokens_of_user", "integer", None), "name suggests"),
        (Column("metrics", "t", "tokens", "character varying", 40), "name suggests"),
        (Column("metrics", "t", "birth_day", "date", None), "only as the column 'day'"),
    ],
)
def test_privacy_rules_refuse_people_and_free_text(column: Column, problem: str) -> None:
    problems = privacy_problems([column])
    assert len(problems) == 1
    assert problem in problems[0]


def test_setup_sql_has_no_password_placeholder_left_and_no_plain_password() -> None:
    """The setup SQL carries the verifiers only: a plain password never reaches staging."""
    sql = staging_setup_sql(
        collector_verifier=scram_sha256_verifier("collector-pw"),
        grafana_verifier=scram_sha256_verifier("grafana-pw"),
    )
    assert "password-verifier>" not in sql
    assert "collector-pw" not in sql
    assert "grafana-pw" not in sql
    assert sql.count("SCRAM-SHA-256$4096:") == 2


def test_setup_sql_refuses_something_that_is_not_a_verifier() -> None:
    with pytest.raises(ValueError, match="SCRAM"):
        staging_setup_sql(collector_verifier="plain-password", grafana_verifier="x")


def test_schema_file_does_not_create_the_schema_unconditionally() -> None:
    """``CREATE SCHEMA IF NOT EXISTS`` is refused for the collector even when the schema
    exists (Postgres checks the right to create first), so the file creates it only when
    it is missing. A regression here breaks every collector run on staging."""
    sql = SCHEMA_SQL.read_text(encoding="utf-8")
    code = "\n".join(line for line in sql.splitlines() if not line.lstrip().startswith("--"))
    assert "CREATE SCHEMA IF NOT EXISTS" not in code.upper()


def test_cli_prints_passwords_apart_from_the_sql() -> None:
    """``metrics-staging-sql``: the passwords go to stderr only, the SQL to stdout only,
    and the SQL holds their verifiers, never the passwords themselves."""
    result = CliRunner().invoke(cli.app, ["metrics-staging-sql"])
    assert result.exit_code == 0, result.output
    passwords = [
        line.split(":", 1)[1].strip()
        for line in result.stderr.splitlines()
        if line.strip().startswith((COLLECTOR_ROLE, GRAFANA_ROLE))
    ]
    assert len(passwords) == 2
    assert all(len(p) == 32 for p in passwords)
    assert result.stdout.startswith("-- Staging setup")
    for password in passwords:
        assert password not in result.stdout
    assert result.stdout.count("SCRAM-SHA-256$4096:") == 2
