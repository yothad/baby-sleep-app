"""Usage by service: the collector's free-tier sources and their logins (#382, PRD 0004).

Everything runs on a local throwaway Postgres (``TEST_DATABASE_URL``) with synthetic
rows, a fake GitHub (``tests/fake_github.py``) and a fake Render (``tests/fake_render.py``):
never the real APIs, never a real database. Without ``TEST_DATABASE_URL`` the database
tests are skipped; the checks of the fakes, the SQL files and the workflow still run.

The app tables get row level security switched on, as the migrations do on Supabase
(``create_all`` alone doesn't): a read-only login then sees no row without a policy,
which is the case the reader SQL has to solve.
"""

# S608: the SQL here is built from the test's own constants, never from outside input.
# ruff: noqa: S608

import json
import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import psycopg
import pytest
import yaml
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from baby_sleep import cli, tuning
from baby_sleep.config import Settings
from baby_sleep.models import Baby, ChatTrace, LLMCall
from baby_sleep.project_metrics import app_usage
from baby_sleep.project_metrics.actions_minutes import ActionsMinutesSource, workflow_label
from baby_sleep.project_metrics.app_usage import (
    AppDatabase,
    DatabaseSizeSource,
    LlmUsageSource,
    RateLimitSource,
)
from baby_sleep.project_metrics.collector import (
    Collector,
    MetricsSource,
    NotConfiguredError,
    replace_days,
)
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR
from baby_sleep.project_metrics.logins import (
    READER_PLACEHOLDER,
    READER_REMOVE_SQL,
    READER_ROLE,
    READER_SQL,
    reader_setup_sql,
)
from baby_sleep.project_metrics.render import (
    RENDER_API,
    RenderBandwidthSource,
    RenderError,
    RenderHoursSource,
)
from baby_sleep.project_metrics.schema import (
    METRICS_SCHEMA,
    environment_problems,
    label_value_problems,
    metrics_columns,
    privacy_problems,
)
from baby_sleep.services.usage import UsageService, postgres_database_size
from tests.fake_github import FakeGitHub, FakeRun
from tests.fake_render import API_KEY, SERVICE_IDS, FakeRender
from tests.metrics_db import Logins, Readers, libpq_url, needs_postgres, role_exists

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "project-metrics.yml"
TODAY = date(2026, 12, 20)
NOW = datetime(2026, 12, 20, 6, 10, tzinfo=UTC)  # when the daily run starts
GROQ, GEMINI = "openai/gpt-oss-120b", "gemini-3.6-flash"
# No LLM settings, as in the workflow: the model's name decides the provider.
NO_LLM_SETTINGS = Settings(
    llm_base_url="",
    llm_model_small="",
    llm_model_large="",
    llm_fallback_base_url="",
    llm_fallback_model="",
)
USAGE_TABLES = (
    "llm_usage",
    "llm_rate_limits",
    "database_size",
    "actions_minutes",
    "render_bandwidth",
    "render_hours",
)


def at(day: date, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def days_ago(n: int) -> date:
    return TODAY - timedelta(days=n)


def add_call(
    db: Session, when: datetime, model: str | None, tokens_in: int, tokens_out: int
) -> None:
    db.add(
        LLMCall(
            created_at=when,
            step="rag" if model else "faq",
            language="en",
            model=model,
            input_tokens=tokens_in,
            output_tokens=tokens_out,
        )
    )


def add_trace(db: Session, when: datetime, error: str | None) -> None:
    baby = Baby(name="Test Baby")
    db.add(baby)
    db.flush()
    db.add(ChatTrace(created_at=when, baby_id=baby.id, question="q", kind="fallback", answer="a",
                     error=error))  # fmt: skip


@pytest.fixture
def app_db(app_tables: sessionmaker[Session]) -> sessionmaker[Session]:
    """The app's tables (row level security on, ``tests/metrics_db.py``) with a few
    synthetic LLM calls: two models of two providers on two days, and answers without a
    model."""
    db_session_factory = app_tables
    with db_session_factory() as db:
        add_call(db, at(days_ago(2), 9), GROQ, 1000, 200)
        add_call(db, at(days_ago(2), 10), GROQ, 500, 100)
        add_call(db, at(days_ago(2), 11), GEMINI, 40, 10)
        add_call(db, at(days_ago(1), 9), GROQ, 3000, 0)
        add_call(db, at(days_ago(1), 9), GEMINI, 7, 3)
        add_call(db, at(days_ago(1), 9), None, 0, 0)  # FAQ answer: no LLM call
        add_call(db, at(days_ago(2), 9), None, 5, 5)  # cache answer: no LLM call
        db.commit()
    return db_session_factory


def staging() -> AppDatabase:
    return AppDatabase("dev", libpq_url())


def llm_source(database: AppDatabase) -> LlmUsageSource:
    return LlmUsageSource(database, NO_LLM_SETTINGS)


def table(conn: psycopg.Connection, name: str) -> list[tuple[Any, ...]]:
    return conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.{name} ORDER BY 1, 2, 3").fetchall()


# ---------- LLM use ----------


@needs_postgres
def test_llm_calls_and_tokens_per_day_provider_and_model(app_db: sessionmaker[Session]) -> None:
    rows = llm_source(staging()).rows(days_ago(34), TODAY)
    assert [tuple(r.model_dump().values()) for r in rows] == [
        (days_ago(2), "dev", "gemini", GEMINI, 1, 40, 10),
        (days_ago(2), "dev", "groq", GROQ, 2, 1500, 300),
        (days_ago(1), "dev", "gemini", GEMINI, 1, 7, 3),
        (days_ago(1), "dev", "groq", GROQ, 1, 3000, 0),
    ]  # rows without a model are nowhere


@needs_postgres
def test_a_call_just_before_and_just_after_midnight_utc_are_on_different_days(
    app_db: sessionmaker[Session],
) -> None:
    with app_db() as db:
        add_call(db, at(days_ago(6), 23, 59), GROQ, 11, 1)
        add_call(db, at(days_ago(5), 0, 1), GROQ, 22, 2)
        db.commit()
    rows = llm_source(staging()).rows(days_ago(6), days_ago(5))
    assert [(r.day, r.calls, r.input_tokens) for r in rows] == [
        (days_ago(6), 1, 11),
        (days_ago(5), 1, 22),
    ]


@needs_postgres
def test_the_collector_counts_a_day_as_the_usage_report_does(
    app_db: sessionmaker[Session],
) -> None:
    """Done when: the collector's LLM numbers for a day equal what ``UsageService``
    reports for the same database and day (they share ``llm_use_by_model``)."""
    day = days_ago(2)
    with app_db() as db:
        report = UsageService(db, NO_LLM_SETTINGS).report(at(day, 23, 59))
    used = {(x.service, x.what): x.used for x in report.lines}
    rows = [r for r in llm_source(staging()).rows(day, day)]
    for provider in ("groq", "gemini"):
        mine = [r for r in rows if r.provider == provider]
        assert sum(r.calls for r in mine) == used[(provider.capitalize(), "calls today")]
        assert (
            sum(r.input_tokens + r.output_tokens for r in mine)
            == used[(provider.capitalize(), "tokens today")]
        )
    assert sum(r.calls for r in rows) == 3


@needs_postgres
def test_a_model_name_that_is_not_a_label_is_counted_as_other(
    app_db: sessionmaker[Session], admin: psycopg.Connection
) -> None:
    with app_db() as db:
        add_call(db, at(TODAY, 1), "someone@example.com model", 5, 5)
        add_call(db, at(TODAY, 2), "x" * 60, 1, 1)
        db.commit()
    results = Collector(admin, [llm_source(staging())]).run(TODAY)
    assert [r.ok for r in results] == [True]
    assert (TODAY, "dev", "other", "other", 2, 6, 6) in table(admin, "llm_usage")
    assert label_value_problems(admin) == []


# ---------- 429 refusals (staging only) ----------

GROQ_429 = 'groq: LLM request failed (429): {"error":{"message":"Rate limit reached"}}'
GEMINI_429 = "gemini: LLM request failed (429): quota exceeded"


@needs_postgres
def test_rate_limit_refusals_per_day_and_provider(app_db: sessionmaker[Session]) -> None:
    with app_db() as db:
        add_trace(db, at(days_ago(1), 23, 59), f"{GROQ_429}; {GEMINI_429}")
        add_trace(db, at(TODAY, 0, 1), GROQ_429)
        add_trace(db, at(TODAY, 3), "groq: LLM request failed (500): server error")
        add_trace(
            db, at(TODAY, 4), f"Somebody's Name: LLM request failed (429): x; retry: {GROQ_429}"
        )
        add_trace(db, at(days_ago(40)), GROQ_429)  # before the window
        db.commit()
    rows = RateLimitSource(staging()).rows(days_ago(34), TODAY)
    assert [tuple(r.model_dump().values()) for r in rows] == [
        (days_ago(1), "dev", "gemini", 1),
        (days_ago(1), "dev", "groq", 1),
        (TODAY, "dev", "groq", 2),
        (TODAY, "dev", "other", 1),  # a provider name that isn't a label
    ]


def test_rate_limits_are_never_read_from_production() -> None:
    with pytest.raises(ValueError, match="staging only"):
        RateLimitSource(AppDatabase("prod", "postgresql://example.invalid/db"))
    names = [type(s).__name__ + str(getattr(s, "scope", "")) for s in cli.metrics_sources()]
    assert "RateLimitSource{'environment': 'dev'}" in names
    assert "RateLimitSource{'environment': 'prod'}" not in names


# ---------- database size ----------


@needs_postgres
def test_database_size_is_one_value_per_day_and_earlier_days_are_kept(
    app_db: sessionmaker[Session], admin: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stored values are compared with what each run measured, never with the size read
    afterwards: a database can shrink in between, when autovacuum cuts empty pages off a
    table or drops Postgres's cache file ``pg_internal.init`` (~160 KB)."""
    measured: list[int] = []

    def measure(db: Session) -> int:
        # The real size, plus 0, 1, 2 bytes so that no two runs measure the same value.
        measured.append(postgres_database_size(db) + len(measured))
        return measured[-1]

    monkeypatch.setattr(app_usage, "postgres_database_size", measure)
    source = DatabaseSizeSource(staging())
    Collector(admin, [source]).run(days_ago(1))
    Collector(admin, [source]).run(TODAY)
    Collector(admin, [source]).run(TODAY)  # a second run today replaces today's value only
    yesterday, _replaced, today = measured
    assert table(admin, "database_size") == [(days_ago(1), "dev", yesterday), (TODAY, "dev", today)]
    # Plausible bytes: an empty Postgres database is about 7 MB, so a size in kB or in pages
    # would be too small; a test database is far below the free plan's 500 MB.
    assert all(1_000_000 < size < tuning.DATABASE_LIMIT_BYTES for size in measured)


# ---------- the read-only logins ----------


@pytest.fixture
def readers(readers: Readers, app_db: sessionmaker[Session]) -> Readers:
    """The two reader logins (``tests/metrics_db.py``), with this file's LLM calls there."""
    return readers


@needs_postgres
def test_the_production_login_runs_the_collectors_queries(
    readers: Readers, admin: psycopg.Connection
) -> None:
    """Done when: a login created from the PR's SQL can run the collector's queries. Row
    level security is on, so this also shows the policy lets it see the rows."""
    production = readers.database("prod")
    results = Collector(admin, [llm_source(production), DatabaseSizeSource(production)]).run(TODAY)
    assert [(r.name, r.ok) for r in results] == [
        ("llm use (prod)", True),
        ("database size (prod)", True),
    ]
    assert [row[:5] for row in table(admin, "llm_usage")] == [
        (days_ago(2), "prod", "gemini", GEMINI, 1),
        (days_ago(2), "prod", "groq", GROQ, 2),
        (days_ago(1), "prod", "gemini", GEMINI, 1),
        (days_ago(1), "prod", "groq", GROQ, 1),
    ]
    assert [row[:2] for row in table(admin, "database_size")] == [(TODAY, "prod")]


REFUSED_ON_PRODUCTION = [
    "SELECT * FROM llm_calls",
    "SELECT id FROM llm_calls",
    "SELECT user_id FROM llm_calls",
    "SELECT baby_id FROM llm_calls",
    "SELECT sources FROM llm_calls",
    "SELECT count(*) FROM users",
    "SELECT email FROM users",
    "SELECT count(*) FROM chat_messages",
    "SELECT count(*) FROM chat_traces",
    "SELECT error FROM chat_traces",
    "SELECT created_at FROM chat_traces",
    "SELECT count(*) FROM babies",
    "SELECT count(*) FROM sleep_sessions",
    "INSERT INTO llm_calls (id, step, language) VALUES (gen_random_uuid(), 'x', 'en')",
    "UPDATE llm_calls SET model = 'x'",
    "DELETE FROM llm_calls",
    "TRUNCATE llm_calls",
    "CREATE TABLE public.leak (x int)",
    "CREATE SCHEMA leak",
    "CREATE VIEW public.leak AS SELECT model FROM llm_calls",
    "ALTER TABLE llm_calls DISABLE ROW LEVEL SECURITY",
]


@needs_postgres
@pytest.mark.parametrize("statement", REFUSED_ON_PRODUCTION)
def test_the_production_login_is_refused_everything_else(readers: Readers, statement: str) -> None:
    with readers.connect(readers.production) as conn:
        # Its sessions start read-only; switching that off must not help it either.
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


@needs_postgres
def test_the_production_login_reads_its_four_columns_and_nothing_of_metrics(
    readers: Readers, admin: psycopg.Connection
) -> None:
    Collector(admin, []).run(TODAY)  # the metrics schema exists
    with readers.connect(readers.production) as conn:
        row = conn.execute(
            "SELECT count(model), sum(input_tokens), sum(output_tokens), max(created_at) "
            "FROM llm_calls WHERE model IS NOT NULL"
        ).fetchone()
        assert row is not None and row[:3] == (5, 4547, 313)
        assert conn.execute("SHOW default_transaction_read_only").fetchone() == ("on",)
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.schema_version")


@needs_postgres
def test_the_staging_login_also_reads_the_429_columns_and_nothing_more(
    readers: Readers, app_db: sessionmaker[Session], admin: psycopg.Connection
) -> None:
    with app_db() as db:
        add_trace(db, at(TODAY, 1), GROQ_429)
        db.commit()
    dev = readers.database("dev")
    results = Collector(
        admin, [llm_source(dev), RateLimitSource(dev), DatabaseSizeSource(dev)]
    ).run(TODAY)
    assert [r.ok for r in results] == [True, True, True]
    assert table(admin, "llm_rate_limits") == [(TODAY, "dev", "groq", 1)]
    with readers.connect(readers.staging) as conn:
        conn.execute("SET default_transaction_read_only = off")  # must not help it
        for statement in (
            "SELECT * FROM chat_traces",
            "SELECT question FROM chat_traces",
            "SELECT answer FROM chat_traces",
            "SELECT baby_id FROM chat_traces",
            "SELECT count(*) FROM users",
            "SELECT count(*) FROM chat_messages",
            "SELECT user_id FROM llm_calls",
            "DELETE FROM chat_traces",
            f"SELECT * FROM {METRICS_SCHEMA}.llm_usage",
            f"CREATE TABLE {METRICS_SCHEMA}.leak (x int)",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_check_query_finds_nothing_beyond_the_granted_columns(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    Collector(admin, []).run(TODAY)
    with readers.connect(f"test_supa_admin_{readers.production[-8:]}") as conn:
        assert readers.beyond_the_list(conn, environment) == []


@needs_postgres
def test_the_check_query_lists_exactly_the_planted_leaks(
    readers: Readers, admin: psycopg.Connection
) -> None:
    role = readers.production
    admin.execute(f"GRANT SELECT (user_id) ON public.llm_calls TO {role}")
    admin.execute(f"GRANT SELECT (created_at) ON public.chat_traces TO {role}")
    admin.execute(f"GRANT DELETE ON public.users TO {role}")
    found = readers.beyond_the_list(admin, "prod")
    assert found == [
        ("public", "chat_traces", "created_at", "SELECT"),
        ("public", "llm_calls", "user_id", "SELECT"),
        ("public", "users", "(any column)", "DELETE"),
    ]


@needs_postgres
def test_without_its_policy_the_source_fails_and_keeps_its_rows(
    readers: Readers, admin: psycopg.Connection
) -> None:
    """Why the SQL adds a policy: with row level security on and no policy, the grant
    alone reads zero rows without any error. The source must not take that for a quiet
    month (write nothing, delete 35 days, end green): it fails and its rows stay."""
    production = readers.database("prod")
    Collector(admin, [llm_source(production)]).run(TODAY)
    before = table(admin, "llm_usage")
    admin.execute(f"DROP POLICY {readers.production}_reads ON public.llm_calls")
    with readers.connect(readers.production) as conn:  # the silent zero this guards against
        assert conn.execute("SELECT count(model) FROM llm_calls").fetchone() == (0,)
    (result,) = Collector(admin, [llm_source(production)]).run(TODAY)
    assert not result.ok
    assert result.error == "no row-level-security policy lets this login read llm_calls"
    assert table(admin, "llm_usage") == before != []


@needs_postgres
def test_staging_429s_also_fail_without_their_policy(
    readers: Readers, admin: psycopg.Connection
) -> None:
    admin.execute(f"DROP POLICY {readers.staging}_reads ON public.chat_traces")
    (result,) = Collector(admin, [RateLimitSource(readers.database("dev"))]).run(TODAY)
    assert result.error == "no row-level-security policy lets this login read chat_traces"


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_removal_sql_works_for_a_creator_that_is_not_a_superuser(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    """Given the logins made by a login that may create logins but isn't a superuser
    (as Supabase's ``postgres``), when that login runs the removal file, then every line
    succeeds, the login can't connect, and no policy or grant of it is left. (``DROP
    OWNED BY`` is refused to such a creator, hence the longer file.)"""
    role = readers.production if environment == "prod" else readers.staging
    owner = f"test_supa_admin_{role[-8:]}"
    removal = READER_REMOVE_SQL[environment].read_text().replace(READER_ROLE, role)  # type: ignore[index]
    with readers.connect(owner) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"DROP OWNED BY {role}")
        for statement in removal[: removal.index("-- CHECK:")].split(";"):
            lines = [x for x in statement.splitlines() if x.strip() and not x.startswith("--")]
            if lines:
                conn.execute("\n".join(lines).encode())
        assert conn.execute(removal[removal.index("-- CHECK:") :].encode()).fetchall() == []
    assert not role_exists(admin, role)
    assert admin.execute(
        "SELECT count(*) FROM pg_policies WHERE policyname = %s", (f"{role}_reads",)
    ).fetchone() == (0,)
    grants = admin.execute(
        "SELECT count(*) FROM information_schema.column_privileges WHERE grantee = %s", (role,)
    ).fetchone()
    assert grants == (0,)
    with pytest.raises(psycopg.OperationalError):
        readers.connect(role)
    # The other environment's login is untouched.
    other = readers.staging if environment == "prod" else readers.production
    assert role_exists(admin, other)


def test_the_removal_sql_closes_the_door_first_and_is_printed_by_the_command() -> None:
    for environment, project in (("prod", "PRODUCTION"), ("dev", "STAGING")):
        sql = READER_REMOVE_SQL[environment].read_text()  # type: ignore[index]
        run = [x for x in sql.splitlines() if x.strip() and not x.startswith("--")]
        # The door closes in a transaction of its own (#383): a later failing line can't
        # undo it, however the SQL editor sends the text.
        assert run[:3] == [
            "BEGIN;",
            "ALTER ROLE metrics_reader NOLOGIN;  -- closes the door at once",
            "COMMIT;",
        ]
        assert "DROP OWNED" not in "\n".join(run) and run.count("BEGIN;") == 1
        assert ("chat_traces" in "\n".join(run[:8])) == (environment == "dev")
        result = CliRunner().invoke(cli.app, ["metrics-reader-sql", environment, "--remove"])
        assert result.exit_code == 0 and result.stdout.strip() == sql.strip()
        assert project in result.stderr and "password" not in result.stderr.lower()


@needs_postgres
def test_a_view_the_collector_creates_in_metrics_cannot_open_public(logins: Logins) -> None:
    """The collector owns ``metrics``, and a view there runs with its rights: it must
    have none on the app's tables, or Grafana could read them through such a view (#382,
    from the security review of #388). The app tables are read by ``metrics_reader``."""
    with logins.connect(logins.collector) as conn:
        # Postgres lets anyone define a view over a table; the rights are checked when the
        # view is read, as the view's owner (the collector), who has none.
        conn.execute(f"CREATE VIEW {METRICS_SCHEMA}.leak AS SELECT * FROM {logins.app_table}")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.leak")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(
                f"CREATE MATERIALIZED VIEW {METRICS_SCHEMA}.leak_kept AS "
                f"SELECT email FROM {logins.app_table}"
            )
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT count(*) FROM {logins.app_table}")
    with logins.connect(logins.grafana) as conn:
        # Grafana may read every table and view of metrics, this one included: refused.
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.leak")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT count(*) FROM {METRICS_SCHEMA}.leak")


def test_the_reader_sql_grants_what_the_issue_lists_and_nothing_else() -> None:
    """The exact grants of both files, read from the SQL itself (the part that runs,
    before the check query)."""

    def statements(environment: str, word: str) -> list[str]:
        sql = READER_SQL[environment].read_text()  # type: ignore[index]
        body = "\n".join(
            line for line in sql[: sql.index("-- CHECK:")].splitlines() if not line.startswith("--")
        )
        return [" ".join(s.split()) for s in body.split(";") if s.strip().startswith(word)]

    usage = "GRANT USAGE ON SCHEMA public TO metrics_reader"
    llm = (
        "GRANT SELECT (created_at, model, input_tokens, output_tokens) "
        "ON public.llm_calls TO metrics_reader"
    )
    assert statements("prod", "GRANT") == [usage, llm]
    assert statements("dev", "GRANT") == [
        usage,
        llm,
        "GRANT SELECT (created_at, error) ON public.chat_traces TO metrics_reader",
    ]
    policy = (
        "CREATE POLICY metrics_reader_reads ON public.{} FOR SELECT TO metrics_reader USING ({})"
    )
    # #443: no row of llm_calls without a model (an answer given without an LLM).
    llm_policy = policy.format("llm_calls", "model IS NOT NULL")
    assert statements("prod", "CREATE POLICY") == [llm_policy]
    assert statements("dev", "CREATE POLICY") == [llm_policy, policy.format("chat_traces", "true")]
    for environment in ("prod", "dev"):
        (role,) = statements(environment, "CREATE ROLE")
        for word in ("NOSUPERUSER", "NOCREATEDB", "NOCREATEROLE", "NOINHERIT", "NOBYPASSRLS"):
            assert word in role
        assert statements(environment, "CREATE") == [
            role,
            *statements(environment, "CREATE POLICY"),
        ]


def test_reader_sql_command_keeps_the_password_out_of_the_sql() -> None:
    result = CliRunner().invoke(cli.app, ["metrics-reader-sql", "prod"])
    assert result.exit_code == 0
    password = result.stderr.split("(PRODUCTION): ")[1].split()[0]
    assert len(password) == 32 and password not in result.stdout
    assert READER_PLACEHOLDER not in result.stdout and "SCRAM-SHA-256$" in result.stdout
    assert "chat_traces" not in result.stdout.split("-- CHECK:")[0].split("BEGIN;")[1]
    staging_sql = CliRunner().invoke(cli.app, ["metrics-reader-sql", "dev"])
    assert "STAGING project's SQL editor" in staging_sql.stderr
    with pytest.raises(ValueError, match="verifier"):
        reader_setup_sql("prod", verifier="a-plain-password")


# ---------- GitHub Actions minutes ----------


@pytest.fixture
def github() -> FakeGitHub:
    fake = FakeGitHub()
    fake.runs = [
        FakeRun(".github/workflows/ci.yml", at(days_ago(1), 8), minutes=6.5),
        FakeRun(".github/workflows/ci.yml", at(days_ago(1), 9), minutes=3.5, queued_seconds=90),
        FakeRun(".github/workflows/ci.yml", at(days_ago(1), 23, 59), minutes=10),
        FakeRun(".github/workflows/project-metrics.yml", at(TODAY, 0, 1), minutes=2.25),
        FakeRun(".github/workflows/ci.yml", at(TODAY, 6), minutes=4, status="in_progress"),
        FakeRun(None, at(TODAY, 5), minutes=1),  # a workflow without a file
        FakeRun(".github/workflows/ci.yml", at(days_ago(40)), minutes=99),  # before the window
    ]
    return fake


def test_actions_minutes_per_day_and_workflow(github: FakeGitHub) -> None:
    rows = ActionsMinutesSource(github.client()).rows(days_ago(34), TODAY)
    assert [tuple(r.model_dump().values()) for r in rows] == [
        (days_ago(1), "ci.yml", 3, Decimal("20.00")),  # the run at 23:59 is on its own day
        (TODAY, "other", 1, Decimal("1.00")),
        (TODAY, "project-metrics.yml", 1, Decimal("2.25")),
    ]  # the run still going isn't counted yet; time waiting to start isn't run time
    assert all(r.method == "GET" for r in github.requests)
    assert len(github.requests) >= 35  # asked day by day


def test_a_workflow_is_named_by_its_file_never_its_display_name() -> None:
    assert workflow_label(".github/workflows/demo-refresh.yml") == "demo-refresh.yml"
    assert workflow_label("dynamic/dependabot/dependabot-updates") == "dependabot-updates"
    assert workflow_label(".github/workflows/someone@example.com.yml") == "other"
    assert workflow_label(None) == "other"


# ---------- Render ----------


@pytest.fixture
def render() -> FakeRender:
    fake = FakeRender()
    prod, dev = SERVICE_IDS["prod"], SERVICE_IDS["dev"]
    fake.bandwidth = {
        prod: [(at(days_ago(1), 10), 1.5), (at(days_ago(1), 23), 0.25), (at(TODAY, 1), 2.0)],
        dev: [(at(days_ago(1), 12), 0.125)],
    }
    # Prod ran 2 hours yesterday and 15 minutes today; staging was awake twice for 15
    # minutes yesterday (a new instance each time), else asleep.
    fake.cpu = {
        prod: {"aaaaa": samples(at(days_ago(1), 8), 120) + samples(at(TODAY, 0), 15)},
        dev: {
            "bbbbb": samples(at(days_ago(1), 8), 15),
            "ccccc": samples(at(days_ago(1), 11), 15),
        },
    }
    return fake


def samples(start: datetime, count: int, step_seconds: int = 60) -> list[datetime]:
    """The CPU samples of an instance that runs from ``start`` for ``count`` steps.

    As Render stamps them: each at the **end** of its step, so the first is one step
    after ``start``.
    """
    return [start + timedelta(seconds=step_seconds * (i + 1)) for i in range(count)]


def render_hours(render: FakeRender, sample_seconds: int = 60) -> list[tuple[Any, ...]]:
    """The rows of "render hours" for the week that ends TODAY, as tuples."""
    source = RenderHoursSource(render.client(), now=lambda: NOW, sample_seconds=sample_seconds)
    return [tuple(row.model_dump().values()) for row in source.rows(days_ago(6), TODAY)]


def test_render_bandwidth_and_hours_per_day(render: FakeRender) -> None:
    client = render.client()
    bandwidth = RenderBandwidthSource(client, now=lambda: NOW).rows(days_ago(6), TODAY)
    assert [tuple(r.model_dump().values()) for r in bandwidth] == [
        (days_ago(1), "dev", Decimal("0.125")),
        (days_ago(1), "prod", Decimal("1.750")),
        (TODAY, "prod", Decimal("2.000")),
    ]
    assert render_hours(render) == [
        (days_ago(1), "dev", Decimal("0.50")),
        (days_ago(1), "prod", Decimal("2.00")),
        (TODAY, "prod", Decimal("0.25")),
    ]


def test_render_hours_fail_when_the_points_are_not_the_sample_length_apart(
    render: FakeRender,
) -> None:
    """If Render ignored the sample length asked for and sent a point an hour, counting
    each as a minute would show a sixtieth of the real hours with a green run."""
    prod, start = SERVICE_IDS["prod"], at(days_ago(1), 8)
    render.cpu = {prod: {"aaaaa": samples(start, 4, step_seconds=3600)}}
    with pytest.raises(RenderError, match="comes every 3600 s, not the 60 s asked for"):
        render_hours(render)
    # Asked for hourly samples, the same points are 4 hours.
    assert render_hours(render, sample_seconds=3600) == [(days_ago(1), "prod", Decimal("4.00"))]
    # Points closer together would count too much.
    render.cpu = {prod: {"aaaaa": samples(start, 4, step_seconds=30)}}
    with pytest.raises(RenderError, match="comes every 30 s, not the 60 s asked for"):
        render_hours(render)
    # Each series is judged by itself: a right one doesn't hide a wrong one.
    render.cpu = {prod: {"aaaaa": samples(start, 60), "bbbbb": samples(start, 4, 3600)}}
    with pytest.raises(RenderError, match="comes every 3600 s"):
        render_hours(render)
    # A few missing points (here 15 minutes) are fine: the others are a step apart.
    render.cpu = {prod: {"aaaaa": [at(days_ago(1), 8, m) for m in (1, 2, 3, 18, 19, 20)]}}
    assert render_hours(render) == [(days_ago(1), "prod", Decimal("0.10"))]
    # One point alone says nothing about the step: counted as asked.
    render.cpu = {prod: {"aaaaa": samples(start, 1)}}
    assert render_hours(render) == [(days_ago(1), "prod", Decimal("0.02"))]


def test_render_hours_count_a_sample_on_the_day_it_describes(render: FakeRender) -> None:
    """Render stamps a sample at the end of its minute, so the one at exactly 00:00 is the
    last minute of the day before, and a service that never slept has 24.00 hours a day."""
    prod = SERVICE_IDS["prod"]
    render.cpu = {prod: {"aaaaa": samples(at(days_ago(2), 23, 30), 30)}}  # stops at 24:00
    assert render_hours(render) == [(days_ago(2), "prod", Decimal("0.50"))]
    render.cpu = {prod: {"aaaaa": samples(at(days_ago(1), 23, 30), 31)}}  # a minute into today
    assert render_hours(render) == [
        (days_ago(1), "prod", Decimal("0.50")),
        (TODAY, "prod", Decimal("0.02")),
    ]


def test_render_hours_at_the_edges_of_the_window(render: FakeRender) -> None:
    """Every day from the first to the last asked for is whole: the sample at the very
    start describes the day before (not asked for), the one at the very end the last day."""
    prod = SERVICE_IDS["prod"]
    render.cpu = {prod: {"aaaaa": samples(at(days_ago(5), 0), 5 * 1440)}}  # always on
    rows = RenderHoursSource(render.client(), now=lambda: NOW).rows(days_ago(3), days_ago(1))
    assert [(r.day, r.hours) for r in rows] == [(days_ago(n), Decimal("24.00")) for n in (3, 2, 1)]


def test_render_hours_add_up_instances_that_run_at_once(render: FakeRender) -> None:
    """During a deploy the old and the new instance may overlap: each one's time counts.
    The same sample sent twice for one instance counts once."""
    prod, start = SERVICE_IDS["prod"], at(days_ago(1), 8)
    render.cpu = {prod: {
        "aaaaa": samples(start, 60),
        "bbbbb": samples(start + timedelta(minutes=50), 60),  # 10 minutes of overlap
    }}  # fmt: skip
    assert render_hours(render) == [(days_ago(1), "prod", Decimal("2.00"))]
    render.cpu = {prod: {"aaaaa": samples(start, 60) * 2}}
    assert render_hours(render) == [(days_ago(1), "prod", Decimal("1.00"))]


@needs_postgres
def test_more_than_25_render_hours_in_a_day_keep_the_earlier_rows(
    admin: psycopg.Connection, render: FakeRender
) -> None:
    """25 hours (an hour of overlap) is stored; more is refused by the table (documented
    as ``CheckViolation``), and the rows of the run before stay."""
    prod, day = SERVICE_IDS["prod"], at(days_ago(1), 0)
    source = RenderHoursSource(render.client(), now=lambda: NOW)
    render.cpu = {prod: {"aaaaa": samples(day, 1440), "bbbbb": samples(day, 60)}}
    (result,) = Collector(admin, [source]).run(TODAY)
    assert result.ok
    before = table(admin, "render_hours")
    assert before == [(days_ago(1), "prod", Decimal("25.00"))]
    render.cpu = {prod: {"aaaaa": samples(day, 1440), "bbbbb": samples(day, 61)}}
    (result,) = Collector(admin, [source]).run(TODAY)
    assert result.error == "CheckViolation"
    assert table(admin, "render_hours") == before


def test_render_hours_without_samples_have_no_row(render: FakeRender) -> None:
    render.cpu = {}
    assert render_hours(render) == []


@pytest.mark.parametrize("labels", [{}, {"instance": ""}])
def test_render_hours_fail_when_a_series_does_not_name_its_instance(
    render: FakeRender, labels: dict[str, str]
) -> None:
    """Without names, instances that ran at once would be counted as one."""
    render.instance_labels = labels
    with pytest.raises(RenderError, match="a CPU series without its instance"):
        render_hours(render)


def test_render_is_only_read_and_the_key_goes_to_render_only(render: FakeRender) -> None:
    client = render.client()
    RenderBandwidthSource(client, now=lambda: NOW).rows(days_ago(6), TODAY)
    RenderHoursSource(client, now=lambda: NOW).rows(days_ago(6), TODAY)
    assert len(render.requests) == 4  # two metrics for two services
    for request in render.requests:
        assert request.method == "GET"
        assert str(request.url).startswith(f"{RENDER_API}/")
        assert request.headers["Authorization"] == f"Bearer {API_KEY}"
        assert request.url.params.get("endTime", "2026-12-20T06:10:00Z") == "2026-12-20T06:10:00Z"


@pytest.mark.parametrize(
    ("unit", "megabytes"),
    [("GB", "1750.000"), ("bytes", "0.000"), ("kb", "0.002"), ("mb", "1.750")],
)
def test_render_bandwidth_is_stored_in_megabytes(
    render: FakeRender, unit: str, megabytes: str
) -> None:
    render.bandwidth_unit = unit
    rows = RenderBandwidthSource(render.client(), now=lambda: NOW).rows(days_ago(1), days_ago(1))
    assert rows[1].megabytes == Decimal(megabytes)


def test_render_errors_name_the_request_only(render: FakeRender) -> None:
    source = RenderBandwidthSource(render.client(), now=lambda: NOW)
    render.bandwidth_unit = "furlongs per <script>"
    with pytest.raises(RenderError, match=r"unknown unit \(other\)"):
        source.rows(days_ago(6), TODAY)
    render.fail_with = 401
    with pytest.raises(RenderError) as failure:
        RenderHoursSource(render.client(), now=lambda: NOW).rows(days_ago(6), TODAY)
    assert str(failure.value) == "Render: GET /metrics/cpu: 401"
    assert "srv-" not in str(failure.value) and API_KEY not in str(failure.value)


def test_render_needs_both_service_ids_and_checks_their_shape(render: FakeRender) -> None:
    """The services aren't looked up by name: that needs a key that can also read their
    environment variables. Their ids are settings, checked before anything is sent."""
    render.service_ids["dev"] = None
    with pytest.raises(NotConfiguredError, match="RENDER_STAGING_SERVICE_ID is not set"):
        RenderHoursSource(render.client(), now=lambda: NOW).rows(days_ago(6), TODAY)
    render.service_ids["dev"] = "srv-x&resource=other"
    with pytest.raises(RenderError, match="RENDER_STAGING_SERVICE_ID doesn't look like"):
        RenderBandwidthSource(render.client(), now=lambda: NOW).rows(days_ago(6), TODAY)
    assert render.requests == []


def test_without_a_key_render_is_never_called(render: FakeRender) -> None:
    with pytest.raises(NotConfiguredError, match="RENDER_API_KEY is not set"):
        RenderHoursSource(render.client(api_key=None)).rows(days_ago(6), TODAY)
    assert render.requests == []


# ---------- the whole run ----------


def every_source(
    github: FakeGitHub, render: FakeRender, production: AppDatabase, dev: AppDatabase
) -> list[MetricsSource]:
    client = render.client()
    return [
        llm_source(dev),
        RateLimitSource(dev),
        DatabaseSizeSource(dev),
        llm_source(production),
        DatabaseSizeSource(production),
        ActionsMinutesSource(github.client()),
        RenderBandwidthSource(client, now=lambda: NOW),
        RenderHoursSource(client, now=lambda: NOW),
    ]


def snapshot(conn: psycopg.Connection) -> dict[str, list[tuple[Any, ...]]]:
    """Every usage table's rows; a database's size only as "there is a value"."""
    rows = {name: table(conn, name) for name in USAGE_TABLES}
    rows["database_size"] = [(day, env, size > 0) for day, env, size in rows["database_size"]]
    return rows


@needs_postgres
def test_two_runs_give_identical_rows(
    readers: Readers, app_db: sessionmaker[Session], admin: psycopg.Connection,
    github: FakeGitHub, render: FakeRender,
) -> None:  # fmt: skip
    with app_db() as db:
        add_trace(db, at(TODAY, 1), GROQ_429)
        db.commit()
    sources = every_source(github, render, readers.database("prod"), readers.database("dev"))
    assert all(r.ok and not r.skipped for r in Collector(admin, sources).run(TODAY))
    first = snapshot(admin)
    assert all(r.ok for r in Collector(admin, sources).run(TODAY))
    assert snapshot(admin) == first
    assert {name: len(rows) for name, rows in first.items()} == {
        "llm_usage": 8,  # 4 per environment
        "llm_rate_limits": 1,
        "database_size": 2,
        "actions_minutes": 3,
        "render_bandwidth": 3,
        "render_hours": 3,
    }


@needs_postgres
def test_the_new_tables_pass_the_privacy_rules(
    readers: Readers, admin: psycopg.Connection, github: FakeGitHub, render: FakeRender
) -> None:
    """Slice 1's privacy test on the new tables, with rows in them."""
    sources = every_source(github, render, readers.database("prod"), readers.database("dev"))
    Collector(admin, sources).run(TODAY)
    columns = metrics_columns(admin)
    assert set(USAGE_TABLES) <= {c.table for c in columns}
    assert privacy_problems(columns) == []
    assert label_value_problems(admin) == []
    assert environment_problems(admin) == []


@needs_postgres
@pytest.mark.parametrize(
    "production_url", ["postgresql://reader:pa55word@127.0.0.1:1/postgres", None]
)
def test_production_unreachable_or_unset_keeps_its_rows_and_writes_the_others(
    readers: Readers, admin: psycopg.Connection, github: FakeGitHub, render: FakeRender,
    production_url: str | None,
) -> None:  # fmt: skip
    """Done when: production unreachable (or its secret missing): staging, GitHub and
    Render rows are still written, production's earlier rows stay, the run ends red."""
    good = every_source(github, render, readers.database("prod"), readers.database("dev"))
    Collector(admin, good).run(days_ago(1))
    before = snapshot(admin)

    broken = every_source(
        github, render, AppDatabase("prod", production_url), readers.database("dev")
    )
    results = {r.name: r for r in Collector(admin, broken).run(TODAY)}
    failed = sorted(name for name, r in results.items() if not r.ok)
    assert failed == ["database size (prod)", "llm use (prod)"]
    expected = "OperationalError" if production_url else "METRICS_PROD_READ_DATABASE_URL is not set"
    assert results["llm use (prod)"].error == expected
    assert "pa55word" not in str(results)

    after = snapshot(admin)
    prod_rows = [r for r in after["llm_usage"] if r[1] == "prod"]
    assert prod_rows == [r for r in before["llm_usage"] if r[1] == "prod"] and prod_rows
    assert [r for r in after["database_size"] if r[1] == "prod"] == [(days_ago(1), "prod", True)]
    # The others were written for today's run.
    assert (TODAY, "dev", True) in after["database_size"]
    assert [r for r in after["llm_usage"] if r[1] == "dev"]
    assert (TODAY, "project-metrics.yml", 1, Decimal("2.25")) in after["actions_minutes"]
    assert (TODAY, "prod", Decimal("2.000")) in after["render_bandwidth"]


@needs_postgres
def test_render_without_a_key_is_skipped_and_its_earlier_rows_stay(
    admin: psycopg.Connection, render: FakeRender
) -> None:
    Collector(admin, [RenderBandwidthSource(render.client(), now=lambda: NOW)]).run(TODAY)
    before = table(admin, "render_bandwidth")
    (result,) = Collector(admin, [RenderBandwidthSource(render.client(api_key=None))]).run(TODAY)
    assert result.ok and result.skipped == "RENDER_API_KEY is not set" and result.rows is None
    assert table(admin, "render_bandwidth") == before != []


@needs_postgres
def test_render_days_older_than_its_short_window_are_kept(
    admin: psycopg.Connection, render: FakeRender
) -> None:
    """Render keeps a short history, so only the last days are replaced: an older day
    that Render no longer returns keeps its row."""
    source = RenderBandwidthSource(render.client(), now=lambda: NOW)
    Collector(admin, [source]).run(TODAY)
    later = TODAY + timedelta(days=tuning.RENDER_RECOMPUTE_DAYS + 3)
    render.bandwidth = {}
    Collector(admin, [RenderBandwidthSource(render.client(), now=lambda: at(later))]).run(later)
    assert len(table(admin, "render_bandwidth")) == 3


@needs_postgres
def test_days_render_no_longer_returns_keep_their_stored_rows(
    admin: psycopg.Connection, render: FakeRender
) -> None:
    """If Render keeps fewer days than the 7 the collector recomputes, the older days of
    the window come back empty. They must keep what an earlier run stored: otherwise
    the dashboard could never hold more than Render's own history."""
    prod = SERVICE_IDS["prod"]
    render.bandwidth = {prod: [(at(days_ago(n)), float(n)) for n in (5, 3, 1)]}
    source = RenderBandwidthSource(render.client(), now=lambda: NOW)
    Collector(admin, [source]).run(TODAY)
    assert [row[0] for row in table(admin, "render_bandwidth")] == [
        days_ago(5), days_ago(3), days_ago(1)
    ]  # fmt: skip

    # Now Render only has the last two days, with a new value for yesterday.
    render.bandwidth = {prod: [(at(days_ago(1)), 9.0)]}
    (result,) = Collector(admin, [source]).run(TODAY)
    assert result.ok and result.rows == 1
    assert table(admin, "render_bandwidth") == [
        (days_ago(5), "prod", Decimal("5.000")),  # kept: before Render's first answer
        (days_ago(3), "prod", Decimal("3.000")),
        (days_ago(1), "prod", Decimal("9.000")),  # replaced
    ]

    # A day inside what Render still returns, now without a value, is replaced by nothing.
    render.bandwidth = {prod: [(at(days_ago(3)), 3.5), (at(TODAY, 1), 0.5)]}
    Collector(admin, [source]).run(TODAY)
    assert [(day, value) for day, _, value in table(admin, "render_bandwidth")] == [
        (days_ago(5), Decimal("5.000")), (days_ago(3), Decimal("3.500")), (TODAY, Decimal("0.500"))
    ]  # fmt: skip

    # Render answers with nothing at all: nothing is deleted.
    render.bandwidth = {}
    (result,) = Collector(admin, [source]).run(TODAY)
    assert result.ok and result.rows == 0
    assert len(table(admin, "render_bandwidth")) == 3


@needs_postgres
def test_a_source_only_replaces_its_own_environment(
    app_db: sessionmaker[Session], admin: psycopg.Connection
) -> None:
    dev, prod = llm_source(staging()), llm_source(AppDatabase("prod", libpq_url()))
    Collector(admin, [dev, prod]).run(TODAY)
    with app_db() as db:
        db.query(LLMCall).delete()
        db.commit()
    Collector(admin, [dev]).run(TODAY)  # staging now has no call; production wasn't asked
    assert {row[1] for row in table(admin, "llm_usage")} == {"prod"}
    row = prod.row_model(day=TODAY, environment="dev", provider="groq", model="m", calls=1,
                         input_tokens=0, output_tokens=0)  # fmt: skip
    with pytest.raises(ValueError, match="outside the source's own rows"):
        replace_days(admin, prod, TODAY, TODAY, [row])


# ---------- the command and the workflow ----------


@needs_postgres
def test_command_prints_row_counts_only_and_fails_without_the_production_secret(
    readers: Readers, admin: psycopg.Connection, github: FakeGitHub,
    render: FakeRender, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    # ``readers``: the counting functions of #383 exist, as in a project where the reader
    # SQL was run (the connection strings here are still the test database's own).
    monkeypatch.setattr(cli, "github_transport", github.transport)
    monkeypatch.setattr(cli, "render_transport", render.transport)
    monkeypatch.setattr(cli, "metrics_today", lambda: TODAY)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/repo")
    monkeypatch.setenv("METRICS_DATABASE_URL", libpq_url())
    monkeypatch.setenv("METRICS_STAGING_READ_DATABASE_URL", libpq_url())
    monkeypatch.setenv("METRICS_PROD_READ_DATABASE_URL", libpq_url())
    monkeypatch.delenv("RENDER_API_KEY", raising=False)
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 0, result.output
    # A source that reads an app database prints no number: how many rows production
    # has says on how many days its chatbot was used, and the log is public.
    assert result.output.splitlines()[4:] == [
        "llm use (dev): written",
        "llm rate limits (dev): written",
        "database size (dev): written",
        "user interaction (dev): written",
        "chat answers (dev): written",
        "llm use (prod): written",
        "database size (prod): written",
        "user interaction (prod): written",
        "chat answers (prod): written",
        "actions minutes: 3 rows written",
        "render bandwidth: skipped (RENDER_API_KEY is not set)",
        "render hours: skipped (RENDER_API_KEY is not set)",
    ]
    for secret_or_row in ("postgres:", "gpt-oss", "gemini", "ci.yml"):
        assert secret_or_row not in result.output

    monkeypatch.setenv("RENDER_API_KEY", API_KEY)
    monkeypatch.setenv("RENDER_PRODUCTION_SERVICE_ID", SERVICE_IDS["prod"])
    monkeypatch.setenv("RENDER_STAGING_SERVICE_ID", SERVICE_IDS["dev"])
    monkeypatch.delenv("METRICS_PROD_READ_DATABASE_URL")
    result = CliRunner().invoke(cli.app, ["collect-metrics"])
    assert result.exit_code == 1
    assert (
        "llm use (prod): FAILED, earlier rows kept (METRICS_PROD_READ_DATABASE_URL is not set)"
        in result.output
    )
    assert "render hours: 3 rows written" in result.output
    assert API_KEY not in result.output
    assert len([r for r in table(admin, "llm_usage") if r[1] == "prod"]) == 4


@needs_postgres
def test_dry_run_is_refused_in_github_actions(
    readers: Readers, github: FakeGitHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Given ``GITHUB_ACTIONS=true`` and the production string set, when ``collect-metrics
    --dry-run`` runs, then the output holds no row of ``llm use (prod)``: a dry run
    prints rows, and a workflow's log is public."""
    monkeypatch.setattr(cli, "github_transport", github.transport)
    monkeypatch.setattr(cli, "metrics_today", lambda: TODAY)
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/repo")
    monkeypatch.setenv("METRICS_PROD_READ_DATABASE_URL", libpq_url())
    monkeypatch.delenv("METRICS_STAGING_READ_DATABASE_URL", raising=False)
    monkeypatch.delenv("RENDER_API_KEY", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    local = CliRunner().invoke(cli.app, ["collect-metrics", "--dry-run"])
    assert local.exit_code == 0 and "gpt-oss" in local.output  # on a laptop it prints rows

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    asked = len(github.requests)
    result = CliRunner().invoke(cli.app, ["collect-metrics", "--dry-run"])
    assert result.exit_code == 1
    assert result.output.strip() == "--dry-run prints rows: it is refused in GitHub Actions."
    assert len(github.requests) == asked  # nothing was even read


def test_workflow_gives_each_secret_to_the_collect_step_only() -> None:
    text = WORKFLOW.read_text()
    workflow = yaml.safe_load(text)
    (job,) = workflow["jobs"].values()
    (step,) = [s for s in job["steps"] if "secrets." in json.dumps(s.get("env", {}))]
    assert step["env"] == {
        "METRICS_DATABASE_URL": "${{ secrets.METRICS_COLLECTOR_DB_URL }}",
        "METRICS_STAGING_READ_DATABASE_URL": "${{ secrets.METRICS_STAGING_READ_DB_URL }}",
        "METRICS_PROD_READ_DATABASE_URL": "${{ secrets.METRICS_PROD_READ_DB_URL }}",
        "RENDER_API_KEY": "${{ secrets.RENDER_API_KEY }}",
        "RENDER_PRODUCTION_SERVICE_ID": "${{ secrets.RENDER_PRODUCTION_SERVICE_ID }}",
        "RENDER_STAGING_SERVICE_ID": "${{ secrets.RENDER_STAGING_SERVICE_ID }}",
        "GITHUB_TOKEN": "${{ github.token }}",
    }
    assert text.count("${{ secrets.") == 6  # no secret anywhere else
    assert "baby-sleep collect-metrics" in step["run"]
    # A dry run prints rows and the log is public: no step runs one.
    assert not any("--dry-run" in step.get("run", "") for step in job["steps"])
    assert "env" not in job and "env" not in workflow
    assert workflow["permissions"]["actions"] == "read"


# ---------- the dashboard file ----------

DASHBOARD = DASHBOARDS_DIR / "usage-by-service.json"


def dashboard() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DASHBOARD.read_text())
    return data


def panels() -> dict[str, dict[str, Any]]:
    return {p["title"]: p for p in dashboard()["panels"]}


def panel_sql(title: str) -> str:
    (target,) = panels()[title]["targets"]
    sql: str = target["rawSql"]
    return sql


def test_dashboard_reads_only_the_usage_tables_for_30_days_in_utc() -> None:
    board = dashboard()
    assert (board["uid"], board["title"]) == ("bsp-usage-by-service", "3. Usage by service")
    assert board["time"] == {"from": "now-30d", "to": "now"}
    assert board["timezone"] == "utc"
    read = set()
    for title in panels():
        tables = set(re.findall(r"metrics\.(\w+)", panel_sql(title)))
        assert tables and tables <= set(USAGE_TABLES), title
        read |= tables
    assert read == set(USAGE_TABLES)
    # Supabase egress isn't collected: the screen links to the usage pages instead.
    assert [link["title"] for link in board["links"]] == [
        "Supabase usage (egress)",
        "Render usage",
        "GitHub Actions billing",
    ]
    assert all(link["url"].startswith("https://") for link in board["links"])


def test_every_limit_on_the_dashboard_comes_from_tuning() -> None:
    """Done when: every limit drawn on the screen comes from ``tuning.py``. The file holds
    plain numbers (Grafana can't read Python), so this compares each one."""
    near = round(tuning.NEAR_LIMIT_SHARE * 100)
    megabytes = tuning.DATABASE_LIMIT_BYTES // 1_000_000
    minutes, hours = tuning.GITHUB_ACTIONS_MINUTES_PER_MONTH, tuning.RENDER_FREE_HOURS_PER_MONTH
    assert tuning.GEMINI_TOKENS_PER_DAY is None  # no line for Gemini's tokens; see the panel

    # A limit a panel divides by, in its SQL.
    divides_by = {
        "Database size, prod": [f"/ {tuning.DATABASE_LIMIT_BYTES},"],
        "Database size, dev": [f"/ {tuning.DATABASE_LIMIT_BYTES},"],
        "Actions run time this month": [f"/ {minutes},"],
        "Render hours this month": [f"/ {hours},"],
        "LLM calls per day, share of the free daily limit": [
            f"WHEN 'groq' THEN {tuning.GROQ_REQUESTS_PER_DAY} ",
            f"WHEN 'gemini' THEN {tuning.GEMINI_REQUESTS_PER_DAY} END",
        ],
        "LLM tokens per day, share of the free daily limit": [f"/ {tuning.GROQ_TOKENS_PER_DAY},"],
    }
    # A limit a panel draws as lines: (near, over).
    lines = {
        **dict.fromkeys(divides_by, (near, 100)),
        "Database size per day": (megabytes * near // 100, megabytes),
        "GitHub Actions run time, running total of the month": (minutes * near // 100, minutes),
        "Render running hours, running total of the month": (hours * near // 100, hours),
    }
    for title, panel in panels().items():
        sql = panel_sql(title)
        for part in divides_by.get(title, []):
            assert part in sql, title
        if title not in divides_by:
            # No other panel's SQL holds a number of its own (but the MB of a size).
            assert re.findall(r"\b\d{2,}\b", sql.replace("1000000.0", "")) == [], title
        thresholds = panel["fieldConfig"]["defaults"].get("thresholds")
        drawn = tuple(step["value"] for step in thresholds["steps"][1:]) if thresholds else None
        assert drawn == lines.get(title), title


def grafana_macros(sql: str, first: date, last: date) -> str:
    """Grafana's Postgres macro, as Grafana expands it for the time range."""
    return sql.replace(
        "$__timeFilter(day)", f"day BETWEEN '{first}T00:00:00Z' AND '{last}T23:59:59Z'"
    )


@needs_postgres
def test_dashboard_queries_give_the_expected_numbers(
    readers: Readers, app_db: sessionmaker[Session], admin: psycopg.Connection,
    github: FakeGitHub, render: FakeRender,
) -> None:  # fmt: skip
    """Every panel's SQL runs on the real tables with synthetic rows."""
    with app_db() as db:
        add_trace(db, at(days_ago(1), 1), f"{GROQ_429}; {GROQ_429}")
        db.commit()
    sources = every_source(github, render, readers.database("prod"), readers.database("dev"))
    Collector(admin, sources).run(TODAY)
    # "This month" on the screen is the month of the database's clock; the synthetic rows
    # are in December 2026, so the month's totals are asked as of TODAY.
    month = "date_trunc('month', (now() AT TIME ZONE 'utc'))::date"
    results = {
        title: admin.execute(
            grafana_macros(panel_sql(title), days_ago(29), TODAY).replace(month, "'2026-12-01'")
        ).fetchall()
        for title in panels()
    }
    day1, day2 = (datetime.combine(days_ago(n), datetime.min.time()) for n in (2, 1))
    today = datetime.combine(TODAY, datetime.min.time())
    assert results["LLM calls per day, share of the free daily limit"] == [
        (day1, "dev gemini", Decimal("0.4")),  # 1 of 250
        (day1, "dev groq", Decimal("0.2")),  # 2 of 1,000
        (day1, "prod gemini", Decimal("0.4")),
        (day1, "prod groq", Decimal("0.2")),
        (day2, "dev gemini", Decimal("0.4")),
        (day2, "dev groq", Decimal("0.1")),
        (day2, "prod gemini", Decimal("0.4")),
        (day2, "prod groq", Decimal("0.1")),
    ]
    assert results["LLM tokens per day, share of the free daily limit"][:2] == [
        (day1, "dev groq", Decimal("0.9")),  # 1,800 of 200,000
        (day1, "prod groq", Decimal("0.9")),
    ]
    assert results["LLM calls per day, by environment and model"][:2] == [
        (day1, f"dev {GEMINI}", 1),
        (day1, f"dev {GROQ}", 2),
    ]
    assert results["LLM tokens per day, by environment and model"][1] == (day1, f"dev {GROQ}", 1800)
    assert results["Rate-limit refusals (429) per day, dev only"] == [(day2, "dev groq", 2)]
    assert [row[:2] for row in results["Database size per day"]] == [
        (today, "dev"),
        (today, "prod"),
    ]
    ((share,),) = results["Database size, prod"]
    assert 0 < share < 100
    assert results["GitHub Actions run time per day, by workflow"] == [
        (day2, "ci.yml", Decimal("20.00")),
        (today, "other", Decimal("1.00")),
        (today, "project-metrics.yml", Decimal("2.25")),
    ]
    assert results["GitHub Actions run time, running total of the month"] == [
        (day2, "all workflows", Decimal("20.00")),
        (today, "all workflows", Decimal("23.25")),
    ]
    assert results["Actions run time this month"] == [(Decimal("1.2"),)]  # 23.25 of 2,000
    assert results["Render running hours per day"] == [
        (day2, "dev", Decimal("0.50")),
        (day2, "prod", Decimal("2.00")),
        (today, "prod", Decimal("0.25")),
    ]
    assert results["Render running hours, running total of the month"] == [
        (day2, "prod and dev", Decimal("2.50")),
        (today, "prod and dev", Decimal("2.75")),
    ]
    assert results["Render hours this month"] == [(Decimal("0.4"),)]  # 2.75 of 750
    assert results["Render bandwidth per day"][0] == (day2, "dev", Decimal("0.125"))


@needs_postgres
def test_render_stat_shows_no_data_when_render_is_not_collected(admin: psycopg.Connection) -> None:
    """Without a key the month's hours aren't "0%" (which would look fine): no row."""
    Collector(admin, []).run(TODAY)
    assert admin.execute(panel_sql("Render hours this month")).fetchall() == []
    assert panels()["Render hours this month"]["fieldConfig"]["defaults"]["noValue"]
