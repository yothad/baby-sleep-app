"""Project dashboards in Grafana: the ``metrics`` schema on staging and its tools (#376).

Nothing here is part of the app: no route, no app table, nothing parents or consultants
see. It is the owner's view of how the project runs (agent tokens, code changes, free-tier
use, user interaction), by UTC day, kept in a ``metrics`` schema on the **staging**
database only (PRD ``docs/prd/0004-376-project-dashboards.md``).

- ``schema.sql`` / ``schema``: the schema, applied "create if missing", and the privacy
  rule every column follows (``docs/PROJECT_METRICS.md``).
- ``staging_logins.sql`` / ``logins``: the one-off staging setup Yotam runs (two logins).
- ``grafana``: copies the dashboard files in ``grafana/dashboards/`` to Grafana.
"""
