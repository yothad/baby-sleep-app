"""Grafana's login must see every row in ``metrics``: the read policies and their check (#436).

A table with row level security on and no policy for ``metrics_grafana`` shows that login
0 rows, without an error: on 22 Dec 2026 dashboards 1 to 3 were empty while the daily job
was green. The collector owns the tables, so it still sees everything itself.

So the end of every run gives each table that lacks one a policy that lets Grafana read it,
then fails loudly if a table still hides its rows or Grafana has no SELECT right on it.

- **Not in ``schema.sql``**: a loop there would cover only the tables above it, and a later
  version's tables would be missed. This looks at the tables there are, whatever their version.
  (The one-off setup SQL, ``staging_logins.sql``, gives the first tables their policy too,
  so that Grafana reads them before the first run.)
- **Row level security is switched on by ``schema.sql``**, for every table (#443, version 8;
  a test fails for a table added without it). Not here: this file only adds policies, and
  with row level security on everywhere, a missing policy is exactly what it repairs. On,
  because Supabase's security advisor flags a table with a policy and row level security
  off, and because a right given to another login by mistake then still shows it no row
  (the GRANTs keep everyone but the two logins out).
"""

from typing import NamedTuple

import psycopg
from psycopg import sql

from baby_sleep.project_metrics.logins import GRAFANA_ROLE
from baby_sleep.project_metrics.schema import METRICS_SCHEMA

READ_POLICY = "metrics_grafana_reads"

# Every table of ``metrics``, and for each: may this login change it (is it the owner), is
# row level security on, has it a policy that shows Grafana's login every row, and may that
# login SELECT from it. A policy counts when it is permissive, for SELECT ('r') or ALL
# ('*'), for that login or for PUBLIC (role 0), with the condition `true`. Not caught: a
# *restrictive* policy added by hand next to a good one, which can still hide rows.
# Read from the catalog, because the collector can't sign in as Grafana. No such login (a
# local database): no table is listed.
TABLE_ACCESS = """
    SELECT c.relname, pg_has_role(c.relowner, 'USAGE'), c.relrowsecurity,
           EXISTS (
               SELECT 1 FROM pg_policy p
               WHERE p.polrelid = c.oid AND p.polpermissive AND p.polcmd IN ('r', '*')
                 AND p.polroles && ARRAY[0::oid, grafana.oid]
                 AND pg_get_expr(p.polqual, p.polrelid) = 'true'),
           has_table_privilege(grafana.oid, c.oid, 'SELECT')
    FROM pg_class c
    JOIN pg_roles grafana ON grafana.rolname = %s
    WHERE c.relnamespace = %s::regnamespace AND c.relkind IN ('r', 'p')
    ORDER BY c.relname
"""


class TableAccess(NamedTuple):
    """One row of ``TABLE_ACCESS``."""

    table: str
    is_owner: bool
    row_security: bool
    has_policy: bool
    may_select: bool


def grafana_read_problem(conn: psycopg.Connection, grafana_role: str = GRAFANA_ROLE) -> str | None:
    """Add the missing read policies; then why Grafana sees too little, or None when it's fine.

    Run after the day's rows are written, on an autocommit connection. It never raises, so
    a failure here can't lose them. The answer names tables and an error's type only: it
    goes to a public log. A missing SELECT right is only reported: the tables the collector
    makes get it by default, so someone took it away or another login made the table.
    """
    try:
        problems = _add_missing_policies(conn, grafana_role)
        access = _table_access(conn, grafana_role)
    except Exception as e:
        return f"the check failed ({type(e).__name__})"
    hidden = [_name(t.table) for t in access if t.row_security and not t.has_policy]
    refused = [_name(t.table) for t in access if not t.may_select]
    if hidden:
        problems.append(f"row level security hides {', '.join(hidden)} from Grafana")
    if refused:
        problems.append(f"Grafana has no SELECT right on {', '.join(refused)}")
    if not problems:
        return None
    return "; ".join([*problems, "see docs/SETUP.md, Empty dashboards"])


def _name(table: str) -> str:
    """The table for the public log, quoted and escaped: a line break in a name could
    otherwise start a line that GitHub Actions obeys (``::error::``)."""
    return repr(f"{METRICS_SCHEMA}.{table}")


def _table_access(conn: psycopg.Connection, grafana_role: str) -> list[TableAccess]:
    rows = conn.execute(TABLE_ACCESS, (grafana_role, METRICS_SCHEMA)).fetchall()
    return [TableAccess(*row) for row in rows]


def _add_missing_policies(conn: psycopg.Connection, grafana_role: str) -> list[str]:
    """Give each of this login's own tables the read policy, if it has none that works.

    A policy made by hand is left alone when it works. One with our name that doesn't is
    replaced, hence the DROP. A table that can't be changed (locked, say) doesn't stop the
    ones after it; the answer has one message per such table.
    """
    problems = []
    for access in _table_access(conn, grafana_role):
        # Another login's table: Postgres would refuse; the check after this names it.
        if access.has_policy or not access.is_owner:
            continue
        names = {
            "policy": sql.Identifier(READ_POLICY),
            "table": sql.Identifier(METRICS_SCHEMA, access.table),
            "role": sql.Identifier(grafana_role),
        }
        try:
            with conn.transaction():
                conn.execute(sql.SQL("DROP POLICY IF EXISTS {policy} ON {table}").format(**names))
                conn.execute(
                    sql.SQL(
                        "CREATE POLICY {policy} ON {table} FOR SELECT TO {role} USING (true)"
                    ).format(**names)
                )
        except psycopg.Error as e:
            problems.append(f"the policy of {_name(access.table)} failed ({type(e).__name__})")
    return problems
