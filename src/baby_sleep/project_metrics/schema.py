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
# environment) is a short ``varchar``; anything longer could carry free text.
DAY_TYPES = frozenset({"date"})
NUMBER_TYPES = frozenset({"smallint", "integer", "bigint", "numeric", "real", "double precision"})
LABEL_TYPE = "character varying"
MAX_LABEL_LENGTH = 40

# Parts of a column name that suggest a person or free text (#379 "Done when").
FORBIDDEN_NAME_PARTS = ("user", "baby", "email", "name", "text", "content", "note")


@dataclass(frozen=True)
class Column:
    """One column as ``information_schema.columns`` describes it.

    ``max_length`` is ``character_maximum_length``: the ``n`` of ``varchar(n)``, or None.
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
    """Every column of every table and view in the ``metrics`` schema."""
    rows = conn.execute(
        "SELECT table_schema, table_name, column_name, data_type, character_maximum_length "
        "FROM information_schema.columns WHERE table_schema = %s "
        "ORDER BY table_name, ordinal_position",
        (METRICS_SCHEMA,),
    ).fetchall()
    return [Column(*row) for row in rows]


def privacy_problems(columns: list[Column]) -> list[str]:
    """One message per column that breaks the privacy rule; an empty list when all pass."""
    problems = []
    for column in columns:
        lowered = column.name.lower()
        bad_part = next((part for part in FORBIDDEN_NAME_PARTS if part in lowered), None)
        if bad_part:
            problems.append(
                f"{column.full_name}: the name suggests a person or free text ({bad_part})"
            )
        elif column.data_type == LABEL_TYPE:
            if column.max_length is None or column.max_length > MAX_LABEL_LENGTH:
                problems.append(
                    f"{column.full_name}: a label longer than {MAX_LABEL_LENGTH} characters "
                    "could hold free text"
                )
        elif column.data_type not in DAY_TYPES | NUMBER_TYPES:
            problems.append(
                f"{column.full_name}: type {column.data_type} is not a day, a label or a number"
            )
    return problems
