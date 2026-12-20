"""The ``metrics`` schema: applying ``schema.sql`` and the privacy rule for its columns.

Every table in ``metrics`` holds daily counts only (``docs/PROJECT_METRICS.md``, "What is
never stored"). The rule is checked on the real database by
``tests/test_project_metrics_schema.py``: each column must be a day, the environment, a
short label or a number, and its name must not suggest a person or free text. Later
slices' tables go through the same check.
"""

from dataclasses import dataclass
from pathlib import Path

import psycopg

METRICS_SCHEMA = "metrics"
SCHEMA_SQL = Path(__file__).with_name("schema.sql")

# Column types a metric may have. A label (an agent role, a model, a provider, the
# environment) is a short ``varchar``; anything longer could carry free text. A date is
# allowed only as the column ``day`` (the UTC day of the row): any other date, such as a
# birth day, could point at a person.
DAY_COLUMN = "day"
DAY_TYPES = frozenset({"date"})
NUMBER_TYPES = frozenset({"smallint", "integer", "bigint", "numeric", "real", "double precision"})
LABEL_TYPE = "character varying"
MAX_LABEL_LENGTH = 40

# Parts of a column name that suggest a person or free text (#379 "Done when", widened
# after the security review of #388). Besides these, ``id`` and any name ending in ``_id``
# are refused: a metric is a count, never a pointer to a row.
FORBIDDEN_NAME_PARTS = (
    "user",
    "baby",
    "email",
    "name",
    "text",
    "content",
    "note",
    "person",
    "parent",
    "consultant",
    "member",
    "family",
    "account",
    "phone",
    "token",
)
# Whole words taken out of a name before the parts above are looked for, in number
# columns only. ``tokens`` is a count of LLM tokens, the main number of the agent-token and
# usage dashboards (#381, #382); a single ``token`` (an access token, ``token_hash``), or a
# ``tokens`` label that could hold one, is still refused.
ALLOWED_WORDS = frozenset({"tokens"})


@dataclass(frozen=True)
class Column:
    """One column of a table or view, as Postgres's catalog describes it.

    ``data_type`` is the type without its size (``character varying``, ``integer``);
    ``max_length`` is the ``n`` of ``varchar(n)``, or None.
    """

    schema: str
    table: str
    name: str
    data_type: str
    max_length: int | None

    @property
    def full_name(self) -> str:
        return f"{self.schema}.{self.table}.{self.name}"


def apply_schema(conn: psycopg.Connection) -> None:
    """Run ``schema.sql`` on ``conn``: create what is missing, change nothing else.

    Safe to run any number of times. On staging it runs as the ``metrics_collector``
    login, which owns the schema. The caller commits (or uses an autocommit connection).
    """
    # psycopg runs several statements in one call when no parameters are passed. The SQL
    # is a file of the repository, never user input.
    conn.execute(SCHEMA_SQL.read_text(encoding="utf-8").encode())


def metrics_columns(conn: psycopg.Connection) -> list[Column]:
    """Every column of every table and view in the ``metrics`` schema.

    Read from Postgres's own catalog (``pg_attribute``), not ``information_schema``: that
    view leaves out materialized views and the columns the current login can't access,
    and the privacy test must see every column there is.
    """
    rows = conn.execute(
        """
        SELECT n.nspname, c.relname, a.attname,
               format_type(a.atttypid, NULL),
               CASE WHEN a.atttypid = 'character varying'::regtype AND a.atttypmod > 0
                    THEN a.atttypmod - 4 END  -- varchar(n) keeps n + 4 in atttypmod
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = %s
          -- tables, views, materialized views, partitioned and foreign tables
          AND c.relkind IN ('r', 'v', 'm', 'p', 'f')
          AND a.attnum > 0  -- leaves out system columns
          AND NOT a.attisdropped
        ORDER BY c.relname, a.attnum
        """,
        (METRICS_SCHEMA,),
    ).fetchall()
    return [Column(*row) for row in rows]


def privacy_problems(columns: list[Column]) -> list[str]:
    """One message per column that breaks the privacy rule; an empty list when all pass."""
    problems = []
    for column in columns:
        lowered = column.name.lower()
        if column.data_type in NUMBER_TYPES:
            checked = "_".join(w for w in lowered.split("_") if w not in ALLOWED_WORDS)
        else:
            checked = lowered
        bad_part = next((part for part in FORBIDDEN_NAME_PARTS if part in checked), None)
        if bad_part:
            problems.append(
                f"{column.full_name}: the name suggests a person or free text ({bad_part})"
            )
        elif lowered == "id" or lowered.endswith("_id"):
            problems.append(f"{column.full_name}: an id points at a row; store counts only")
        elif column.data_type == LABEL_TYPE:
            if column.max_length is None or column.max_length > MAX_LABEL_LENGTH:
                problems.append(
                    f"{column.full_name}: a label longer than {MAX_LABEL_LENGTH} characters "
                    "could hold free text"
                )
        elif column.data_type in DAY_TYPES:
            if lowered != DAY_COLUMN:
                problems.append(
                    f"{column.full_name}: a date is allowed only as the column {DAY_COLUMN!r}"
                )
        elif column.data_type not in NUMBER_TYPES:
            problems.append(
                f"{column.full_name}: type {column.data_type} is not a day, a label or a number"
            )
    return problems
