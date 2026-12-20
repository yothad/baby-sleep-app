"""The daily collector: gather each source's daily counts and write them to ``metrics``.

Run every day by the scheduled workflow ``.github/workflows/project-metrics.yml``
(``uv run baby-sleep collect-metrics``, #380), on the **staging** database only, as the
``metrics_collector`` login. Each run:

1. applies ``schema.sql`` ("create if missing"), so a new slice's table appears by itself;
2. for each source, reads its rows for the last ``tuning.METRICS_RECOMPUTE_DAYS`` UTC days
   (today included), then, in **one transaction per source**, deletes that source's rows
   for those days and inserts the new ones. So a second run gives the same rows, a missed
   day is filled by the next run, and a source that fails keeps its earlier rows whole;
3. reports each source's row count, or that it failed, and fails as a whole when any
   source did, after the others are written.

What it prints (the repository is public, so its Actions logs are too): each source's
name and row count, or the kind of error. Never a row, a URL or a secret.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict, make_conninfo
from pydantic import BaseModel

from baby_sleep import tuning
from baby_sleep.project_metrics.github import GitHubError
from baby_sleep.project_metrics.schema import METRICS_SCHEMA, apply_schema


class MetricsSource(Protocol):
    """One source of daily rows, written to one table of ``metrics``.

    ``row_model`` is the Pydantic model of a row: its fields are the table's columns, in
    order, and one of them is ``day``. ``rows`` returns the rows for the days from
    ``first_day`` to ``last_day`` (UTC, both included), and raises if the source fails.
    """

    # Read-only (properties), so a source may declare them as plain class attributes.
    @property
    def name(self) -> str: ...  # for the log, such as "code changes"

    @property
    def table(self) -> str: ...  # its table in ``metrics``

    @property
    def row_model(self) -> type[BaseModel]: ...

    def rows(self, first_day: date, last_day: date) -> Sequence[BaseModel]: ...


@dataclass(frozen=True)
class SourceResult:
    """What happened to one source: how many rows were written, or why it failed."""

    name: str
    rows: int | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


# Hosts where an unencrypted connection is fine: a test database on this machine.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def connect(database_url: str) -> psycopg.Connection:
    """An autocommit connection to the metrics database (staging, as ``metrics_collector``).

    ``database_url`` is a libpq URL (``postgresql://user:password@host:5432/postgres``);
    the SQLAlchemy form ``postgresql+psycopg://`` is accepted too. Unless the URL says
    otherwise, a remote database is reached with TLS required (``sslmode=require``), so
    the password and the counts never cross the network in clear text.
    """
    url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    options = conninfo_to_dict(url)
    extra: dict[str, str | int] = {
        "application_name": "baby-sleep-metrics-collector",
        "connect_timeout": 30,
    }
    host = str(options.get("host") or "localhost")  # no host: this machine's socket
    if "sslmode" not in options and host not in LOCAL_HOSTS and not host.startswith("/"):
        extra["sslmode"] = "require"
    return psycopg.connect(make_conninfo(url, **extra), autocommit=True)


def recompute_window(today: date, days: int = tuning.METRICS_RECOMPUTE_DAYS) -> tuple[date, date]:
    """The first and last UTC day a run recomputes: ``days`` days ending with ``today``."""
    return today - timedelta(days=days - 1), today


def safe_error(error: Exception) -> str:
    """A short description of a source's failure that is safe for a public log.

    GitHub's errors are our own messages (a request path and a status code). Anything
    else is named by its type only: a database or library message might quote a
    connection string or a row.
    """
    if isinstance(error, GitHubError):
        return f"GitHub: {error}"
    return type(error).__name__


def replace_days(
    conn: psycopg.Connection,
    source: MetricsSource,
    first_day: date,
    last_day: date,
    rows: Sequence[BaseModel],
) -> None:
    """Replace ``source``'s rows from ``first_day`` to ``last_day`` with ``rows``, at once.

    One transaction: either the old rows of those days are all replaced, or (on any
    error) none is touched. Table and column names come from the source's code, never
    from outside, and are quoted as identifiers all the same.
    """
    columns = list(source.row_model.model_fields)
    table = sql.Identifier(METRICS_SCHEMA, source.table)
    delete = sql.SQL("DELETE FROM {table} WHERE day BETWEEN %s AND %s").format(table=table)
    insert = sql.SQL("INSERT INTO {table} ({columns}) VALUES ({values})").format(
        table=table,
        columns=sql.SQL(", ").join(map(sql.Identifier, columns)),
        values=sql.SQL(", ").join(sql.Placeholder() * len(columns)),
    )
    values = [row.model_dump() for row in rows]
    for value in values:
        if not first_day <= value["day"] <= last_day:
            # A row outside the days being replaced would never be replaced again.
            raise ValueError(f"{source.name}: a row is outside the days being replaced")
    with conn.transaction():
        conn.execute(delete, (first_day, last_day))
        with conn.cursor() as cursor:
            cursor.executemany(insert, [tuple(v[c] for c in columns) for v in values])


class Collector:
    """Runs every source once and writes its rows (module docstring for the rules)."""

    def __init__(self, conn: psycopg.Connection, sources: Sequence[MetricsSource]) -> None:
        self.conn = conn
        self.sources = sources

    def run(self, today: date) -> list[SourceResult]:
        """Apply the schema, then recompute each source; one result per source.

        A source that raises is rolled back and reported; the others still run. An error
        while applying the schema stops the whole run (raised to the caller).
        """
        with self.conn.transaction():
            apply_schema(self.conn)
        first_day, last_day = recompute_window(today)
        results = []
        for source in self.sources:
            try:
                rows = source.rows(first_day, last_day)
                replace_days(self.conn, source, first_day, last_day, rows)
            except Exception as e:  # one source's failure must not stop the others
                results.append(SourceResult(source.name, error=safe_error(e)))
            else:
                results.append(SourceResult(source.name, rows=len(rows)))
        return results
