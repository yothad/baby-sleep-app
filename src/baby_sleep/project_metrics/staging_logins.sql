-- Staging setup for the project dashboards (#379, PRD 0004 slice 1).
--
-- Run ONCE, by Yotam, in the STAGING project's SQL editor (never production). Don't paste
-- this file as it is: `uv run baby-sleep metrics-staging-sql` prints it ready to run, with
-- the two password verifiers filled in and schema.sql inserted where marked below.
--
-- What it does, all or nothing (one transaction):
--   1. two logins: `metrics_collector` (the daily collector, slice 2) and `metrics_grafana`
--      (Grafana's data source);
--   2. the `metrics` schema, owned by the collector, with its first table;
--   3. Grafana may read every table in `metrics`, now and later, and nothing else (its
--      right on each table, and a policy that shows it every row).
-- The last query lists what either login can reach outside its limits: expect no rows.
--
-- The passwords are given as SCRAM verifiers (a one-way hash), so the real passwords never
-- reach staging's SQL history or logs, which agents can read (docs/MCP.md).

BEGIN;

-- 1. The logins. Neither can create logins or databases, and neither inherits any rights.
CREATE ROLE metrics_collector WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
    NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 3 PASSWORD '<collector-password-verifier>';
CREATE ROLE metrics_grafana WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
    NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 5 PASSWORD '<grafana-password-verifier>';

-- Defaults that guard against mistakes, not limits: a login can switch them off for its
-- own session with SET. The real limit is the rights below (and the lack of any other).
-- Grafana's sessions start read-only, and queries stop after 30 s (5 min for the collector).
ALTER ROLE metrics_grafana SET default_transaction_read_only = on;
ALTER ROLE metrics_grafana SET statement_timeout = '30s';
ALTER ROLE metrics_collector SET statement_timeout = '5min';

-- 2. The schema belongs to the collector, so the collector can add tables in later slices.
-- `postgres` isn't a superuser on Supabase: to give the collector a schema it must first be
-- allowed to act as the collector.
GRANT metrics_collector TO CURRENT_USER;
CREATE SCHEMA metrics AUTHORIZATION metrics_collector;

-- 3. Grafana: use the schema, and read every table the collector creates in it, now and
-- later. No other right anywhere. (Nobody else gets any right on `metrics`, and it is not
-- one of the schemas Supabase's API exposes.)
GRANT USAGE ON SCHEMA metrics TO metrics_grafana;
ALTER DEFAULT PRIVILEGES FOR ROLE metrics_collector IN SCHEMA metrics
    GRANT SELECT ON TABLES TO metrics_grafana;

-- The first table, created as the collector so that it owns it.
SET ROLE metrics_collector;
-- SCHEMA FILE: the command inserts schema.sql here.
-- Every table has row level security on (#443), so Grafana reads a table only through a
-- policy: one per table here, so that "0. It works" shows the version before the
-- collector's first run. Later tables get theirs from the collector (grafana_access.py).
DO $$
DECLARE t record;
BEGIN
    FOR t IN SELECT tablename FROM pg_tables WHERE schemaname = 'metrics' LOOP
        EXECUTE format('CREATE POLICY metrics_grafana_reads ON metrics.%I '
                       'FOR SELECT TO metrics_grafana USING (true)', t.tablename);
    END LOOP;
END
$$;
RESET ROLE;

COMMIT;

-- CHECK: everything either login can reach beyond its limits. Expected: no rows.
-- The collector: any table, view or column outside `metrics`; creating outside it.
-- Grafana: anything outside `metrics`; any write or create inside it.
-- Both: creating new schemas in the database. (TEMP tables, which PUBLIC may create by
-- default, aren't listed: they vanish with the session and hold nothing of the app's.)
WITH logins (login) AS (VALUES ('metrics_collector'), ('metrics_grafana')),
objects AS (
    SELECT n.oid AS schema_oid, n.nspname AS schema_name, c.oid AS object_oid, c.relname
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'v', 'm', 'p', 'f')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND n.nspname NOT LIKE 'pg\_toast%'
),
rights (privilege) AS (VALUES ('SELECT'), ('INSERT'), ('UPDATE'), ('DELETE'), ('TRUNCATE'))
SELECT l.login, o.schema_name, o.relname AS object, r.privilege
FROM logins l CROSS JOIN objects o CROSS JOIN rights r
WHERE has_schema_privilege(l.login, o.schema_oid, 'USAGE')
  -- has_any_column_privilege also sees a right on a single column, which
  -- has_table_privilege doesn't; DELETE and TRUNCATE exist for whole tables only.
  AND CASE WHEN r.privilege IN ('DELETE', 'TRUNCATE')
           THEN has_table_privilege(l.login, o.object_oid, r.privilege)
           ELSE has_any_column_privilege(l.login, o.object_oid, r.privilege) END
  AND (o.schema_name <> 'metrics' OR (l.login = 'metrics_grafana' AND r.privilege <> 'SELECT'))
UNION ALL
SELECT l.login, n.nspname, '(any new table)', 'CREATE'
FROM logins l CROSS JOIN pg_namespace n
WHERE n.nspname NOT LIKE 'pg\_%'
  AND has_schema_privilege(l.login, n.oid, 'CREATE')
  AND (n.nspname <> 'metrics' OR l.login = 'metrics_grafana')
UNION ALL
SELECT l.login, current_database(), '(any new schema)', 'CREATE'
FROM logins l
WHERE has_database_privilege(l.login, current_database(), 'CREATE')
ORDER BY 1, 2, 3, 4;
