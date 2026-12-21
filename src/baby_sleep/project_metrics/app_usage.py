"""Free-tier use read from the app's own databases (#382, dashboard "3. Usage by service").

Three numbers per UTC day and environment (definitions: ``docs/PROJECT_METRICS.md``,
"Usage by service"):

- **LLM use** (``metrics.llm_usage``): the chatbot's LLM calls and tokens per provider and
  model, from ``llm_calls``;
- **429 refusals** (``metrics.llm_rate_limits``): staging only, from ``chat_traces.error``;
- **database size** (``metrics.database_size``): ``pg_database_size`` at the time of the run.

The counting rules are those of ``uv run baby-sleep usage`` and live in one place,
``services/usage.py`` (``llm_use_by_model``, ``rate_limit_errors``, ``provider_for``,
``postgres_database_size``): this module only calls them once per day.

**How the databases are read.** Each app database has its own read-only login,
``metrics_reader``, apart from the collector's login (``metrics_collector`` owns the
``metrics`` schema Grafana reads, so it never gets a right on an app table). On
**production** that login may read four columns of ``llm_calls`` and nothing else, and
what this module asks of production is totals per day and model: never a row. (The login
itself could read those four columns row by row; only this code keeps to totals. See
``docs/PROJECT_METRICS.md``, "How the app databases are read".) On staging
it may also read ``chat_traces.created_at`` and ``error`` (staging holds no real family).
The SQL that creates the logins: ``reader_production.sql`` and ``reader_staging.sql``.
"""

from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal

import psycopg
from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from baby_sleep.config import Settings
from baby_sleep.project_metrics.agent_tokens import label
from baby_sleep.project_metrics.collector import (
    NotConfiguredError,
    SourceError,
    connection_info,
)
from baby_sleep.services.usage import (
    llm_use_by_model,
    postgres_database_size,
    provider_for,
    rate_limit_errors,
)

Environment = Literal["prod", "dev"]

# The environment variable that holds each app database's read-only connection string
# (the workflow fills them from the secrets METRICS_PROD_READ_DB_URL and
# METRICS_STAGING_READ_DB_URL).
READ_URL_VARIABLES: dict[Environment, str] = {
    "prod": "METRICS_PROD_READ_DATABASE_URL",
    "dev": "METRICS_STAGING_READ_DATABASE_URL",
}


class AppDatabase:
    """One app database (production or staging), read as its ``metrics_reader`` login."""

    def __init__(self, environment: Environment, database_url: str | None) -> None:
        self.environment: Environment = environment
        self._database_url = database_url

    @contextmanager
    def session(self) -> Iterator[Session]:
        """A read-only session, closed (with its one connection) when the block ends.

        Raises ``NotConfiguredError`` when the connection string isn't set. The session
        is read-only whatever the login's own default says, and the connection uses TLS
        for a remote database (``connection_info``).
        """
        if not self._database_url:
            raise NotConfiguredError(f"{READ_URL_VARIABLES[self.environment]} is not set")
        conninfo = connection_info(self._database_url)
        engine = create_engine(
            "postgresql+psycopg://",
            # Supabase's poolers don't support server-side prepared statements (db.py).
            creator=lambda: psycopg.connect(conninfo, prepare_threshold=None),
            poolclass=NullPool,  # one short connection per source, then gone
        )
        try:
            with Session(engine) as session:
                session.connection().exec_driver_sql("SET TRANSACTION READ ONLY")
                yield session
        finally:
            engine.dispose()


class RowsHiddenError(SourceError):
    """Row level security hides a table's rows from the login that is asked to count them."""


def require_visible_rows(db: Session, table: str) -> None:
    """Fail when row level security would hide every row of ``public.<table>`` from us.

    The app's tables have row level security on. A login with the column grant but
    without its policy (never created, or dropped) reads **no row and gets no error**:
    the source would write nothing, replace 35 days with nothing and end green, and the
    dashboard would show a quiet month. So before counting, ask Postgres whether row
    security applies to this login on the table, and if so whether a policy lets it
    read. Every login may ask both (``row_security_active``, the view ``pg_policies``).
    """
    hidden = db.execute(
        text(
            "SELECT row_security_active(CAST(:name AS regclass)) AND NOT EXISTS ("
            " SELECT 1 FROM pg_policies"
            " WHERE schemaname = 'public' AND tablename = :table"
            " AND cmd IN ('SELECT', 'ALL')"
            " AND roles && ARRAY[CAST(current_user AS name), CAST('public' AS name)])"
        ),
        {"name": f"public.{table}", "table": table},
    ).scalar()
    if hidden:
        raise RowsHiddenError(f"no row-level-security policy lets this login read {table}")


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """The first instant of UTC ``day`` and the first instant of the next day."""
    start = datetime.combine(day, time.min, tzinfo=UTC)
    return start, start + timedelta(days=1)


def days_between(first_day: date, last_day: date) -> list[date]:
    return [first_day + timedelta(days=n) for n in range((last_day - first_day).days + 1)]


class _Row(BaseModel):
    model_config = ConfigDict(frozen=True)


class LlmUsageRow(_Row):
    """One row of ``metrics.llm_usage``: one day, environment, provider and model."""

    day: date
    environment: Environment
    provider: str
    model: str
    calls: PositiveInt
    input_tokens: NonNegativeInt
    output_tokens: NonNegativeInt


class LlmUsageSource:
    """LLM calls and tokens of one environment, per UTC day, provider and model."""

    table = "llm_usage"
    row_model = LlmUsageRow
    private_count = True

    def __init__(self, database: AppDatabase, settings: Settings | None = None) -> None:
        self.database = database
        self.name = f"llm use ({database.environment})"
        self.scope = {"environment": database.environment}
        # Which provider served a model: the same rule as ``baby-sleep usage``. Without
        # LLM settings (the workflow has none) the model's name decides.
        self.settings = settings or Settings()

    def rows(self, first_day: date, last_day: date) -> list[LlmUsageRow]:
        """One totals query per day; models with the same label (``other``) are summed."""
        totals: Counter[tuple[date, str, str, str]] = Counter()
        with self.database.session() as db:
            require_visible_rows(db, "llm_calls")
            for day in days_between(first_day, last_day):
                for use in llm_use_by_model(db, *day_bounds(day)):
                    key = (day, label(provider_for(use.model, self.settings)), label(use.model))
                    totals[(*key, "calls")] += use.calls
                    totals[(*key, "input")] += use.input_tokens
                    totals[(*key, "output")] += use.output_tokens
        keys = sorted({key[:3] for key in totals})
        return [
            LlmUsageRow(
                day=day,
                environment=self.database.environment,
                provider=provider,
                model=model,
                calls=totals[(day, provider, model, "calls")],
                input_tokens=totals[(day, provider, model, "input")],
                output_tokens=totals[(day, provider, model, "output")],
            )
            for day, provider, model in keys
        ]


class RateLimitRow(_Row):
    """One row of ``metrics.llm_rate_limits``: one day, environment and provider."""

    day: date
    environment: Environment
    provider: str
    refusals: PositiveInt


class RateLimitSource:
    """HTTP 429 refusals per UTC day and provider. **Staging only** (PRD 0004, #382).

    They can only be counted by reading ``chat_traces.error``, free text in a table that
    holds parents' chat text. Production's login has no right on that table, so this
    source refuses to be built for production rather than fail there every day.
    """

    name = "llm rate limits (dev)"
    table = "llm_rate_limits"
    row_model = RateLimitRow
    private_count = True

    def __init__(self, database: AppDatabase) -> None:
        if database.environment != "dev":
            raise ValueError("429 refusals are read from staging only")
        self.database = database
        self.scope = {"environment": database.environment}

    def rows(self, first_day: date, last_day: date) -> list[RateLimitRow]:
        since, until = day_bounds(first_day)[0], day_bounds(last_day)[1]
        totals: Counter[tuple[date, str]] = Counter()
        with self.database.session() as db:
            require_visible_rows(db, "chat_traces")
            for created_at, counts in rate_limit_errors(db, since, until):
                for provider, refusals in counts.items():
                    # The provider is a free-text setting: held to the label rule.
                    totals[(created_at.astimezone(UTC).date(), label(provider))] += refusals
        return [
            RateLimitRow(day=day, environment="dev", provider=provider, refusals=refusals)
            for (day, provider), refusals in sorted(totals.items())
        ]


class DatabaseSizeRow(_Row):
    """One row of ``metrics.database_size``: one day and environment."""

    day: date
    environment: Environment
    size_bytes: NonNegativeInt


class DatabaseSizeSource:
    """The size of one environment's database now, stored as today's value.

    A size can't be asked for a past day, so only the run's last day is replaced
    (``recompute_days``): earlier days keep the value of their own run, and a day
    without a run has no row.
    """

    table = "database_size"
    row_model = DatabaseSizeRow
    recompute_days = 1
    private_count = True  # always 1 row; kept quiet like the other app-database sources

    def __init__(self, database: AppDatabase) -> None:
        self.database = database
        self.name = f"database size ({database.environment})"
        self.scope = {"environment": database.environment}

    def rows(self, first_day: date, last_day: date) -> list[DatabaseSizeRow]:
        with self.database.session() as db:
            size = postgres_database_size(db)
        return [
            DatabaseSizeRow(day=last_day, environment=self.database.environment, size_bytes=size)
        ]
