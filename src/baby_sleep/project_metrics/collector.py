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

The command then makes sure Grafana's login can read every table (``grafana_access``, #436).

Since #382 several sources may share a table, each owning the rows of one environment
(its ``scope``): production's source replaces only ``prod`` rows, so when production
can't be reached its earlier rows stay and staging's are still written. A source may
also recompute fewer days than the others (``recompute_days``).

What it prints (the repository is public, so its Actions logs are too): each source's
name and row count, or the kind of error. Never a row, a URL or a secret. For a source
that reads an app database not even the row count (#382): it would tell on how many days
the chatbot was used.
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

    A source that also has ``read_stored(conn)`` is given the metrics database before its
    ``rows``: it may take over what earlier runs found out (the tokens per task, #510).

    Five optional attributes, read with their defaults when a source doesn't have them
    (``source_scope``, ``source_window``, ``is_optional``, ``has_private_count``,
    ``replaced_window``):

    - ``scope``: column → value that every row of this source has, such as
      ``{"environment": "prod"}``. Only the rows with those values are replaced, so two
      sources can share a table. Default: none (the source owns the whole table).
    - ``recompute_days``: replace the last that many days instead of the run's window: 1
      for a number that can only be read "now" (a database's size), a few for a service
      that keeps a short history, many for one whose old days can still change (the agent
      tokens). Default: the run's window.
    - ``optional``: True when the source may be left unconfigured; it is then reported
      as skipped, not failed (``NotConfiguredError``). Default: False.
    - ``keep_days_before_first_row``: True for a service that may keep a shorter history
      than the window (Render): the days before the first day it returned a row for are
      left as stored, and when it returned no row at all nothing is replaced. Default:
      False (a day the source returns nothing for is replaced with nothing).
    - ``private_count``: True when even the number of rows says something that must not
      be in the public log (a source that reads an app database: its row count is the
      number of days and models with chatbot use). Default: False.
    """

    # Read-only (properties), so a source may declare them as plain class attributes.
    @property
    def name(self) -> str: ...  # for the log, such as "code changes"

    @property
    def table(self) -> str: ...  # its table in ``metrics``

    @property
    def row_model(self) -> type[BaseModel]: ...

    def rows(self, first_day: date, last_day: date) -> Sequence[BaseModel]: ...


class SourceError(Exception):
    """A source failed in a way we describe ourselves.

    The message is our own words (which setting is missing, which request got which
    status code), so it is safe for the public log: never a URL, a key or a row.
    """


class NotConfiguredError(SourceError):
    """The source's secret or setting isn't there, so nothing was asked of it."""


@dataclass(frozen=True)
class SourceResult:
    """What happened to one source: rows written, why it failed, or why it was skipped."""

    name: str
    rows: int | None = None
    error: str | None = None
    skipped: str | None = None
    # True: the log says "written" without the number (``private_count`` of the source).
    private_count: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None


# Hosts where an unencrypted connection is fine: a test database on this machine.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def connection_info(database_url: str) -> str:
    """``database_url`` as the connection string every collector connection uses.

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
    return make_conninfo(url, **extra)


def connect(database_url: str) -> psycopg.Connection:
    """An autocommit connection to the metrics database (staging, as ``metrics_collector``).

    The URL's forms and the TLS rule: ``connection_info``.
    """
    return psycopg.connect(connection_info(database_url), autocommit=True)


def recompute_window(today: date, days: int = tuning.METRICS_RECOMPUTE_DAYS) -> tuple[date, date]:
    """The first and last UTC day a run recomputes: ``days`` days ending with ``today``."""
    return today - timedelta(days=days - 1), today


def safe_error(error: Exception) -> str:
    """A short description of a source's failure that is safe for a public log.

    GitHub's errors are our own messages (a request path and a status code), and so is
    a ``SourceError``. Anything else is named by its type only: a database or library
    message might quote a connection string or a row.
    """
    if isinstance(error, GitHubError):
        return f"GitHub: {error}"
    if isinstance(error, SourceError):
        return str(error)
    return type(error).__name__


def source_scope(source: MetricsSource) -> dict[str, str]:
    """The column values that mark ``source``'s own rows in its table (default: none)."""
    return dict(getattr(source, "scope", {}))


def source_window(source: MetricsSource, first_day: date, last_day: date) -> tuple[date, date]:
    """The days ``source`` replaces: the run's window, or its own ``recompute_days``."""
    days: int | None = getattr(source, "recompute_days", None)
    if days is None:
        return first_day, last_day
    return last_day - timedelta(days=days - 1), last_day


def replaced_window(
    source: MetricsSource, first_day: date, last_day: date, rows: Sequence[BaseModel]
) -> tuple[date, date] | None:
    """The days to replace once ``rows`` are known, or None to replace nothing.

    The source's window, unless it has ``keep_days_before_first_row``: then the window
    starts at the first day that has a row, so days the service no longer returns keep
    what an earlier run stored.
    """
    if not getattr(source, "keep_days_before_first_row", False):
        return first_day, last_day
    days = [row.model_dump()["day"] for row in rows]
    return (max(first_day, min(days)), last_day) if days else None


def has_private_count(source: MetricsSource) -> bool:
    """True when ``source``'s row count must not be printed (the public log)."""
    return bool(getattr(source, "private_count", False))


def is_optional(source: MetricsSource) -> bool:
    """True when ``source`` may be left unconfigured without failing the run."""
    return bool(getattr(source, "optional", False))


def replace_days(
    conn: psycopg.Connection,
    source: MetricsSource,
    first_day: date,
    last_day: date,
    rows: Sequence[BaseModel],
) -> None:
    """Replace ``source``'s rows from ``first_day`` to ``last_day`` with ``rows``, at once.

    One transaction: either the old rows of those days are all replaced, or (on any
    error) none is touched. Only the source's own rows are deleted (its ``scope``, such
    as one environment), and every new row must be one of them. Table and column names
    come from the source's code, never from outside, and are quoted as identifiers all
    the same.
    """
    columns = list(source.row_model.model_fields)
    table = sql.Identifier(METRICS_SCHEMA, source.table)
    scope = source_scope(source)
    delete = sql.SQL("DELETE FROM {table} WHERE day BETWEEN %s AND %s{scope}").format(
        table=table,
        scope=sql.SQL("").join(
            sql.SQL(" AND {} = %s").format(sql.Identifier(column)) for column in scope
        ),
    )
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
        if any(value[column] != wanted for column, wanted in scope.items()):
            # Such a row would never be replaced by this source again either.
            raise ValueError(f"{source.name}: a row is outside the source's own rows")
    with conn.transaction():
        conn.execute(delete, (first_day, last_day, *scope.values()))
        with conn.cursor() as cursor:
            cursor.executemany(insert, [tuple(v[c] for c in columns) for v in values])


class Collector:
    """Runs every source once and writes its rows (module docstring for the rules)."""

    def __init__(self, conn: psycopg.Connection, sources: Sequence[MetricsSource]) -> None:
        self.conn = conn
        self.sources = sources

    def run(self, today: date) -> list[SourceResult]:
        """Apply the schema, then recompute each source; one result per source.

        A source that raises is rolled back and reported; the others still run. An
        optional source that isn't configured is skipped: nothing is written or deleted
        for it. An error while applying the schema stops the whole run (raised to the
        caller).
        """
        with self.conn.transaction():
            apply_schema(self.conn)
        results = []
        for source in self.sources:
            first_day, last_day = source_window(source, *recompute_window(today))
            try:
                if read_stored := getattr(source, "read_stored", None):
                    read_stored(self.conn)
                rows = source.rows(first_day, last_day)
                window = replaced_window(source, first_day, last_day, rows)
                if window is not None:
                    replace_days(self.conn, source, *window, rows)
            except NotConfiguredError as e:
                if is_optional(source):
                    results.append(SourceResult(source.name, skipped=str(e)))
                else:
                    results.append(SourceResult(source.name, error=safe_error(e)))
            except Exception as e:  # one source's failure must not stop the others
                results.append(SourceResult(source.name, error=safe_error(e)))
            else:
                results.append(
                    SourceResult(
                        source.name, rows=len(rows), private_count=has_private_count(source)
                    )
                )
        return results
