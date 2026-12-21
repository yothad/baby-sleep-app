"""The staging test database for the project-metrics tests (#379, #380).

Shared by ``test_project_metrics_schema.py`` and ``test_project_metrics_collector.py``;
the two fixtures, ``admin`` and ``logins``, are registered in ``conftest.py`` (imported
under their function names, ``admin_fixture`` and ``logins_fixture``). They run on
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

import psycopg
import pytest
from sqlalchemy.engine import make_url

from baby_sleep.config import Settings
from baby_sleep.project_metrics.logins import (
    COLLECTOR_ROLE,
    GRAFANA_ROLE,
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
