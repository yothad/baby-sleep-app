"""Grafana's login must see every row in ``metrics``: the read policies and their check (#436).

A table with row level security on and no policy for ``metrics_grafana`` shows that login
0 rows, without an error: on 22 Dec 2026 dashboards 1 to 3 were empty while the daily job
was green. The collector owns the tables, so it still sees everything itself.

So the end of every run gives each table that lacks one a policy that lets Grafana read it,
then fails loudly if a table still hides its rows.

- **Not in ``schema.sql``**: a loop there would cover only the tables above it, and a later
  version's tables would be missed. This looks at the tables there are, whatever their version.
- **Row level security itself is left as it is**, on or off: the policy works either way.
  Switching it on would protect nothing more (the GRANTs already keep everyone but the two
  logins out) and would turn any missing policy into an empty dashboard.
"""

import psycopg
from psycopg import sql

from baby_sleep.project_metrics.logins import GRAFANA_ROLE
from baby_sleep.project_metrics.schema import METRICS_SCHEMA

READ_POLICY = "metrics_grafana_reads"

# The tables of ``metrics`` with no policy that shows Grafana's login every row, and for
# each: is row level security on, and may this login change the table (is it the owner)?
# A policy counts when it is permissive, for SELECT ('r') or ALL ('*'), for that login or
# for PUBLIC (role 0), with the condition `true`. Read from the catalog, because the
# collector can't sign in as Grafana. No such login (a local database): no table is listed.
UNREADABLE_TABLES = """
    SELECT c.relname, c.relrowsecurity, pg_has_role(c.relowner, 'USAGE')
    FROM pg_class c
    JOIN pg_roles grafana ON grafana.rolname = %s
    WHERE c.relnamespace = %s::regnamespace AND c.relkind IN ('r', 'p')
      AND NOT EXISTS (
          SELECT 1 FROM pg_policy p
          WHERE p.polrelid = c.oid AND p.polpermissive AND p.polcmd IN ('r', '*')
            AND p.polroles && ARRAY[0::oid, grafana.oid]
            AND pg_get_expr(p.polqual, p.polrelid) = 'true')
    ORDER BY c.relname
"""


def grafana_read_problem(conn: psycopg.Connection, grafana_role: str = GRAFANA_ROLE) -> str | None:
    """Add the missing read policies; then why Grafana sees too little, or None when it's fine.

    Run after the day's rows are written, on an autocommit connection. It never raises, so
    a failure here can't lose them. The answer names tables and an error's type only: it
    goes to a public log.
    """
    try:
        _add_missing_policies(conn, grafana_role)
        hidden = [table for table, hides_rows, _ in _unreadable(conn, grafana_role) if hides_rows]
    except Exception as e:
        return f"the check failed ({type(e).__name__})"
    if not hidden:
        return None
    names = ", ".join(f"{METRICS_SCHEMA}.{table}" for table in hidden)
    return f"row level security hides {names} from Grafana, see docs/SETUP.md, Empty dashboards"


def _unreadable(conn: psycopg.Connection, grafana_role: str) -> list[tuple[str, bool, bool]]:
    return conn.execute(UNREADABLE_TABLES, (grafana_role, METRICS_SCHEMA)).fetchall()


def _add_missing_policies(conn: psycopg.Connection, grafana_role: str) -> None:
    """Give each of this login's own tables the read policy, if it has none that works.

    A policy made by hand is left alone when it works. One with our name that doesn't is
    replaced, hence the DROP.
    """
    for table, _, is_owner in _unreadable(conn, grafana_role):
        if not is_owner:  # Postgres would refuse; the check after this names the table
            continue
        names = {
            "policy": sql.Identifier(READ_POLICY),
            "table": sql.Identifier(METRICS_SCHEMA, table),
            "role": sql.Identifier(grafana_role),
        }
        with conn.transaction():
            conn.execute(sql.SQL("DROP POLICY IF EXISTS {policy} ON {table}").format(**names))
            conn.execute(
                sql.SQL(
                    "CREATE POLICY {policy} ON {table} FOR SELECT TO {role} USING (true)"
                ).format(**names)
            )
