"""The staging test database for the project-metrics tests (#379, #380).

Shared by the ``test_project_metrics_*.py`` files; the fixtures (``admin``, ``logins``,
and since #383 ``app_tables`` and ``readers``) are registered in ``conftest.py``
(imported under their function names, such as ``admin_fixture``). They run on
Postgres only (``TEST_DATABASE_URL``, a local throwaway database): the ``metrics`` schema
and its logins are Postgres features with no SQLite equivalent.

Logins (roles) are shared by the whole Postgres server, not one database, so each test
gives the logins a unique suffix and drops them afterwards: parallel workers
(``pytest -n auto``) never see each other's logins.
"""

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import psycopg
import pytest
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.config import Settings
from baby_sleep.models import Base
from baby_sleep.project_metrics.app_interaction import COUNTS_SCHEMA
from baby_sleep.project_metrics.app_usage import AppDatabase
from baby_sleep.project_metrics.logins import (
    COLLECTOR_ROLE,
    GRAFANA_ROLE,
    READER_ROLE,
    reader_check_sql,
    reader_setup_sql,
    scram_sha256_verifier,
    staging_setup_sql,
)
from baby_sleep.project_metrics.schema import METRICS_SCHEMA

PG_URL = os.environ.get("TEST_DATABASE_URL")
needs_postgres = pytest.mark.skipif(not PG_URL, reason="needs TEST_DATABASE_URL (Postgres)")


def libpq_url(user: str | None = None, password: str | None = None) -> str:
    """The test database's URL in the form psycopg takes, optionally as another login."""
    # Read now, not at import: conftest.py imports this module before pytest_configure
    # gives each parallel worker its own database in TEST_DATABASE_URL.
    pg_url = os.environ.get("TEST_DATABASE_URL")
    assert pg_url
    url = make_url(Settings(database_url=pg_url).database_url).set(drivername="postgresql")
    # Only ever a local database: these tests create logins and drop schemas.
    assert url.host in ("localhost", "127.0.0.1", "::1"), url.host
    if user is not None:
        url = url.set(username=user, password=password)
    return url.render_as_string(hide_password=False)


@pytest.fixture(name="admin")
def admin_fixture() -> Iterator[psycopg.Connection]:
    """A superuser connection to a test database with no ``metrics`` schema."""
    with psycopg.connect(libpq_url(), autocommit=True) as conn:
        conn.execute(f"DROP SCHEMA IF EXISTS {METRICS_SCHEMA} CASCADE")
        # As in a real database (and on Supabase), every login may look inside `public`;
        # what it can read there is decided table by table. Set here so that the login
        # tests don't depend on what an earlier test of this worker did to the schema
        # (a `public` recreated by CREATE SCHEMA has no such right, and then "refused on
        # public" would pass for the wrong reason, and a granted read would fail).
        conn.execute("GRANT USAGE ON SCHEMA public TO PUBLIC")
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
        return psycopg.connect(libpq_url(role, self.password), autocommit=True)


@pytest.fixture(name="logins")
def logins_fixture(admin: psycopg.Connection) -> Iterator[Logins]:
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
            if role_exists(admin, role):
                admin.execute(f"DROP OWNED BY {role}")  # its rights, default rights included
                admin.execute(f"DROP ROLE {role}")


def role_exists(conn: psycopg.Connection, role: str) -> bool:
    return conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (role,)).fetchone() is not None


# ---------- the app's tables and their read-only logins (#382, #383) ----------


@pytest.fixture(name="app_tables")
def app_tables_fixture(
    db_session_factory: sessionmaker[Session], admin: psycopg.Connection
) -> sessionmaker[Session]:
    """The app's tables in the test database, empty, with row level security on.

    The migrations switch it on on Supabase (``create_all`` alone doesn't): a read-only
    login then sees no row without a policy, which is the case the reader SQL has to solve.
    """
    admin.execute(f"DROP SCHEMA IF EXISTS {COUNTS_SCHEMA} CASCADE")  # none left by a test
    for table in Base.metadata.tables:
        admin.execute(f'ALTER TABLE public."{table}" ENABLE ROW LEVEL SECURITY')
        admin.execute(f'ALTER TABLE public."{table}" NO FORCE ROW LEVEL SECURITY')
    return db_session_factory


@dataclass
class Readers:
    """The two ``metrics_reader`` logins, made from the PR's SQL under test-only names.

    ``owner`` is the login that ran the SQL: it owns the app's tables and may create
    logins, without being a superuser (as Supabase's ``postgres``).
    """

    production: str
    staging: str
    owner: str = ""
    password: str = "test-only-password"  # a local throwaway database

    def connect(self, role: str) -> psycopg.Connection:
        return psycopg.connect(libpq_url(role, self.password), autocommit=True)

    def role(self, environment: str) -> str:
        return self.production if environment == "prod" else self.staging

    def database(self, environment: str) -> AppDatabase:
        url = libpq_url(self.role(environment), self.password)
        return AppDatabase(environment, url)  # type: ignore[arg-type]

    def check_query(self, environment: str) -> str:
        sql = reader_check_sql(environment)  # type: ignore[arg-type]
        return sql.replace(READER_ROLE, self.role(environment))

    def beyond_the_list(self, conn: psycopg.Connection, environment: str) -> list[tuple[Any, ...]]:
        """The check query's rows for one login. Production and staging are one database
        here, so the other test login may call the counting functions too
        (``share_counting_functions``); the rows that name it are left out."""
        other = self.staging if environment == "prod" else self.production
        rows = conn.execute(self.check_query(environment)).fetchall()
        return [row for row in rows if row[2] != other]


def reader_names(admin: psycopg.Connection) -> Readers:
    """New test-only names, and the owner login created with the app's tables made its own."""
    suffix = uuid.uuid4().hex[:8]
    names = Readers(
        production=f"{READER_ROLE}_prd_{suffix}",
        staging=f"{READER_ROLE}_stg_{suffix}",
        owner=f"test_supa_admin_{suffix}",
    )
    admin.execute(f"CREATE ROLE {names.owner} LOGIN CREATEROLE PASSWORD '{names.password}'")
    # Supabase's ``postgres`` may create schemas too (the counting functions' one, #383).
    admin.execute(f'GRANT CREATE ON DATABASE "{admin.info.dbname}" TO {names.owner}')
    for name in Base.metadata.tables:
        admin.execute(f'ALTER TABLE public."{name}" OWNER TO {names.owner}')
    return names


def share_counting_functions(admin: psycopg.Connection, names: Readers) -> None:
    """Let both test logins call the counting functions (#383).

    Each project has its own ``metrics_counts`` schema; here the two logins share one
    database, and running the second file's SQL replaced the functions and with them the
    first login's right to call them.
    """
    for role in (names.production, names.staging):
        admin.execute(f"GRANT USAGE ON SCHEMA {COUNTS_SCHEMA} TO {role}")
        admin.execute(f"GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA {COUNTS_SCHEMA} TO {role}")


def drop_readers(admin: psycopg.Connection, names: Readers) -> None:
    """Take the test logins away again, with their rights, policies and functions."""
    admin.execute(f"DROP SCHEMA IF EXISTS {COUNTS_SCHEMA} CASCADE")
    admin.execute(f"REASSIGN OWNED BY {names.owner} TO CURRENT_USER")
    for role in (names.production, names.staging, names.owner):
        if role_exists(admin, role):
            admin.execute(f"DROP OWNED BY {role}")  # its rights and its policies
            admin.execute(f"DROP ROLE {role}")


@pytest.fixture(name="readers")
def readers_fixture(
    app_tables: sessionmaker[Session], admin: psycopg.Connection
) -> Iterator[Readers]:
    """Both reader SQL files run as Yotam would run them: by a login with Supabase's
    ``postgres`` rights (it owns the app's tables and may create logins; no superuser).

    Production and staging are one local database here, so the two logins get different
    names; their rights are those of their own file.
    """
    names = reader_names(admin)
    verifier = scram_sha256_verifier(names.password)
    try:
        with names.connect(names.owner) as conn:
            for environment in ("prod", "dev"):
                sql = reader_setup_sql(environment, verifier=verifier)
                conn.execute(sql.replace(READER_ROLE, names.role(environment)).encode())
        share_counting_functions(admin, names)
        yield names
    finally:
        drop_readers(admin, names)


def dashboard_panels(board: dict[str, Any]) -> list[dict[str, Any]]:
    """A dashboard's panels in order, those inside a closed row included (a row itself reads
    nothing, so it is left out)."""
    found: list[dict[str, Any]] = []
    for panel in board["panels"]:
        found += panel["panels"] if panel["type"] == "row" else [panel]
    return found
