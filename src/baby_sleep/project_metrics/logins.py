"""The one-off staging setup: two logins for the project dashboards (#379).

Yotam runs the setup himself in the staging project's SQL editor (agents never change
Supabase settings). ``uv run baby-sleep metrics-staging-sql`` prepares it:

1. it makes two random passwords, which Yotam keeps (the collector's becomes a GitHub
   Actions secret in slice 2; Grafana's goes into the data source);
2. it prints ``staging_logins.sql`` with each password replaced by its SCRAM verifier, a
   one-way hash Postgres accepts in place of the password, and ``schema.sql`` inserted.

Why verifiers: Postgres may write a ``CREATE ROLE`` statement to its logs, and the SQL
editor keeps a history; both can be read by more people and agents than the password
should be. A verifier lets Postgres check a password without anyone learning it.
"""

import base64
import hashlib
import hmac
import secrets
from pathlib import Path
from typing import Literal

from baby_sleep.project_metrics.schema import SCHEMA_SQL

LOGINS_SQL = Path(__file__).with_name("staging_logins.sql")
COLLECTOR_ROLE = "metrics_collector"
GRAFANA_ROLE = "metrics_grafana"

# The read-only login of each app database (#382), one file per environment: production's
# reads four columns of ``llm_calls``; staging's also two of ``chat_traces``. Both may
# also call the counting functions of #383 (``READER_COUNTS_SQL``), with no further right
# on any table.
READER_ROLE = "metrics_reader"
READER_SQL: dict[Literal["prod", "dev"], Path] = {
    "prod": Path(__file__).with_name("reader_production.sql"),
    "dev": Path(__file__).with_name("reader_staging.sql"),
}
READER_PLACEHOLDER = "<reader-password-verifier>"
# The SQL that takes each login away again (its policies, its grants, then the login).
READER_REMOVE_SQL: dict[Literal["prod", "dev"], Path] = {
    "prod": Path(__file__).with_name("reader_remove_production.sql"),
    "dev": Path(__file__).with_name("reader_remove_staging.sql"),
}

# The counting functions of the user-interaction dashboard (#383): three functions in a
# schema of their own that return counts per day, and the right to call them. One file,
# the same for both environments, inserted into the SQL that creates a login
# (``reader_setup_sql``) and into the SQL for a login that already exists
# (``reader_add_sql``, whose frame is ``READER_ADD_SQL``; since #443 that frame also makes
# the login's policy on ``llm_calls`` again).
READER_COUNTS_SQL = Path(__file__).with_name("reader_counts.sql")
READER_ADD_SQL = Path(__file__).with_name("reader_add_counts.sql")
READER_COUNTS_MARKER = "-- COUNTS FILE: the command inserts reader_counts.sql here."
# The blocks of each reader file's check query that are the same for both environments
# (those functions, and since #443 the policy on ``llm_calls``), inserted at its marker.
READER_CHECK_COUNTS_SQL = Path(__file__).with_name("reader_check_counts.sql")
READER_CHECK_COUNTS_MARKER = (
    "-- COUNTS CHECK FILE: the command inserts reader_check_counts.sql here."
)
# Where each reader file's check query starts ("everything the login can reach beyond the
# list": expected no rows).
READER_CHECK_MARKER = "-- CHECK:"

COLLECTOR_PLACEHOLDER = "<collector-password-verifier>"
GRAFANA_PLACEHOLDER = "<grafana-password-verifier>"
SCHEMA_MARKER = "-- SCHEMA FILE: the command inserts schema.sql here."

# Postgres's own default for SCRAM-SHA-256 (``scram_iterations``); Supabase uses it too.
SCRAM_ITERATIONS = 4096
SCRAM_PREFIX = f"SCRAM-SHA-256${SCRAM_ITERATIONS}:"


def new_login_password() -> str:
    """A random password for a database login: 32 URL-safe characters (192 bits).

    URL-safe, so it can go into a connection string without escaping.
    """
    return secrets.token_urlsafe(24)


def scram_sha256_verifier(password: str, salt: bytes | None = None) -> str:
    """The SCRAM-SHA-256 verifier Postgres stores for ``password`` (RFC 5802, RFC 7677).

    The result looks like ``SCRAM-SHA-256$4096:<salt>$<StoredKey>:<ServerKey>`` and can be
    given to ``CREATE ROLE ... PASSWORD '...'`` instead of the password itself. Only
    ASCII passwords are accepted: Postgres would normalise other characters (SASLprep)
    and this function doesn't, so the login would fail.
    """
    if not password.isascii():
        raise ValueError("only ASCII passwords are supported")
    salt = salt if salt is not None else secrets.token_bytes(16)
    salted = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, SCRAM_ITERATIONS)
    client_key = hmac.digest(salted, b"Client Key", "sha256")
    stored_key = hashlib.sha256(client_key).digest()
    server_key = hmac.digest(salted, b"Server Key", "sha256")

    def b64(data: bytes) -> str:
        return base64.b64encode(data).decode()

    return f"{SCRAM_PREFIX}{b64(salt)}${b64(stored_key)}:{b64(server_key)}"


def staging_setup_sql(*, collector_verifier: str, grafana_verifier: str) -> str:
    """The setup SQL Yotam runs on staging, with both verifiers filled in.

    Refuses anything that isn't a verifier, so a plain password is never put in the SQL.
    """
    for verifier in (collector_verifier, grafana_verifier):
        if not verifier.startswith(SCRAM_PREFIX):
            raise ValueError("expected a SCRAM-SHA-256 verifier, not a password")
    template = LOGINS_SQL.read_text(encoding="utf-8")
    schema = SCHEMA_SQL.read_text(encoding="utf-8").strip()
    return (
        template.replace(COLLECTOR_PLACEHOLDER, collector_verifier)
        .replace(GRAFANA_PLACEHOLDER, grafana_verifier)
        .replace(SCHEMA_MARKER, schema)
    )


def reader_setup_sql(environment: Literal["prod", "dev"], *, verifier: str) -> str:
    """The SQL Yotam runs on one app database to create its ``metrics_reader`` login (#382).

    Refuses anything that isn't a verifier, as ``staging_setup_sql`` does.
    """
    if not verifier.startswith(SCRAM_PREFIX):
        raise ValueError("expected a SCRAM-SHA-256 verifier, not a password")
    template = READER_SQL[environment].read_text(encoding="utf-8")
    return _with_counts(template).replace(READER_PLACEHOLDER, verifier)


def _with_counts(template: str) -> str:
    """``template`` with the counting functions' SQL, and the check query's blocks about
    them, in place of their marker lines (a template holds one of the two, or both)."""
    inserted = {
        READER_COUNTS_MARKER: READER_COUNTS_SQL,
        READER_CHECK_COUNTS_MARKER: READER_CHECK_COUNTS_SQL,
    }
    if not any(marker in template for marker in inserted):
        raise ValueError("the SQL holds no marker for the counting functions")
    for marker, path in inserted.items():
        if template.count(marker) > 1:
            raise ValueError("a marker may be in the SQL once only")
        template = template.replace(marker, path.read_text(encoding="utf-8").strip())
    return template


def reader_check_sql(environment: Literal["prod", "dev"]) -> str:
    """The check query of one environment's reader SQL ("everything the login can reach
    beyond the list": expected no rows), complete."""
    full = _with_counts(READER_SQL[environment].read_text(encoding="utf-8"))
    return full[full.index(READER_CHECK_MARKER) :]


def reader_add_sql(environment: Literal["prod", "dev"]) -> str:
    """The SQL that brings an existing ``metrics_reader`` up to date: its policy on
    ``llm_calls`` (rows with a model only, #443) and #383's counting functions.

    ``reader_add_counts.sql`` with the functions filled in, followed by the check query of
    that environment's full file: one check query per environment, and it knows the whole
    list. No password, and safe to run again (after a definition changed, for example).
    """
    add = _with_counts(READER_ADD_SQL.read_text(encoding="utf-8"))
    return add.rstrip() + "\n\n" + reader_check_sql(environment)
