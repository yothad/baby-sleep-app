-- The `metrics` schema: daily counts for the project dashboards in Grafana (#376, #379).
--
-- Applied to the STAGING database only, outside Alembic (PRD 0004, answer 6a): no app
-- model, no migration, nothing in production. The collector (slice 2) applies this file
-- at the start of every run, as the `metrics_collector` login, so it must be safe to run
-- any number of times: everything is "create if missing", nothing is dropped or emptied.
--
-- Rules every table here follows (docs/PROJECT_METRICS.md, checked by
-- tests/test_project_metrics_schema.py):
--   * columns are only the day (`day date`, a UTC calendar day), the environment ('prod'
--     or 'dev'), a short label from a fixed list (varchar of at most 40), or a number;
--   * never an id, an email, a name, any other date or free text.
-- A later slice adds its tables below, with `CREATE TABLE IF NOT EXISTS`, and raises the
-- schema version.

-- The schema is created only when it is missing. Not `CREATE SCHEMA IF NOT EXISTS`:
-- Postgres checks the right to create a schema before it looks whether one exists, and
-- the collector has no such right (on staging, Yotam's setup creates the schema for it).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'metrics') THEN
        CREATE SCHEMA metrics;
    END IF;
END
$$;

-- Which version of this file was applied, and on which UTC day (`day`, the only name a
-- date column may have here). It is also the "it works" dashboard's number: Grafana shows
-- the highest version, read through its own login.
CREATE TABLE IF NOT EXISTS metrics.schema_version (
    version smallint PRIMARY KEY CHECK (version > 0),
    day date NOT NULL DEFAULT (now() AT TIME ZONE 'utc')::date
);

-- Version 1: this file's first form (#379). A later slice adds a line for its version.
INSERT INTO metrics.schema_version (version) VALUES (1) ON CONFLICT (version) DO NOTHING;
