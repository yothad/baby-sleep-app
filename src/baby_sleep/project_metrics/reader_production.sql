-- Production: the read-only login of the project dashboards' collector (#382, PRD 0004
-- answer 6b).
--
-- Run ONCE, by Yotam, in the PRODUCTION project's SQL editor. Don't paste this file as it
-- is: `uv run baby-sleep metrics-reader-sql prod` prints it ready to run, with the
-- password's verifier filled in (a one-way hash, so the password itself never reaches the
-- SQL history or the logs).
--
-- What it does, all or nothing (one transaction):
--   1. one login, `metrics_reader`;
--   2. it may read FOUR columns of `llm_calls`: created_at, model, input_tokens,
--      output_tokens. No other column (so never `user_id`, `baby_id` or `sources`), no
--      other table, no write;
--   3. one row-level-security policy on `llm_calls`, for this login only. The app's
--      tables have row level security on with no policy, which hides every row from any
--      login but the table's owner; without this policy the login would always count 0.
-- It creates no table, no view and no function. The daily collector asks this login for
-- totals per day and model, never for rows (src/baby_sleep/services/usage.py,
-- `llm_use_by_model`).
--
-- What the login COULD read, whatever the collector asks (docs/PROJECT_METRICS.md, "How
-- the app databases are read"):
--   * those four columns of EVERY row of `llm_calls`: when each chatbot answer was given
--     (to the microsecond), its model and its tokens. No user, no baby, no text;
--   * like any Postgres login, Postgres's own catalogs, which show every table's
--     approximate number of rows and its size (not its rows).
-- To take the login away again: `uv run baby-sleep metrics-reader-sql prod --remove`.
-- The last query lists whatever the login can reach beyond that: expect no rows.

BEGIN;

-- 1. The login. It can't create logins or databases, inherits no rights and is a member
-- of no group. NOBYPASSRLS: row level security still applies to it (step 3).
CREATE ROLE metrics_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
    NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2 PASSWORD '<reader-password-verifier>';

-- Defaults that guard against mistakes, not limits (a login can switch them off for its
-- own session): its sessions start read-only and a query stops after 30 s. The real limit
-- is the rights below, and the lack of any other.
ALTER ROLE metrics_reader SET default_transaction_read_only = on;
ALTER ROLE metrics_reader SET statement_timeout = '30s';

-- 2. The four columns, and the schema they are in.
GRANT USAGE ON SCHEMA public TO metrics_reader;
GRANT SELECT (created_at, model, input_tokens, output_tokens)
    ON public.llm_calls TO metrics_reader;

-- 3. Let this login, and only it, see the rows of `llm_calls` (the columns above only).
CREATE POLICY metrics_reader_reads ON public.llm_calls
    FOR SELECT TO metrics_reader USING (true);

COMMIT;

-- CHECK: everything the login can reach beyond the list above. Expected: no rows.
-- Any column it may read other than the ones granted; any write; any place it may create
-- tables or schemas. (TEMP tables, which PUBLIC may create by default, aren't listed: they
-- vanish with the session and hold nothing of the app's. Postgres's own catalogs
-- (`pg_catalog`, `information_schema`) are readable by every login and aren't listed;
-- they show each table's approximate row count and size, never its rows.)
WITH allowed (table_name, column_name) AS (VALUES
    ('llm_calls', 'created_at'), ('llm_calls', 'model'),
    ('llm_calls', 'input_tokens'), ('llm_calls', 'output_tokens')
),
objects AS (
    SELECT n.oid AS schema_oid, n.nspname AS schema_name, c.oid AS object_oid, c.relname
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'v', 'm', 'p', 'f')
      AND n.nspname NOT IN ('pg_catalog', 'information_schema')
      AND n.nspname NOT LIKE 'pg\_toast%'
      AND has_schema_privilege('metrics_reader', n.oid, 'USAGE')
)
SELECT o.schema_name, o.relname AS object, a.attname::text AS column_or_what, 'SELECT' AS privilege
FROM objects o JOIN pg_attribute a ON a.attrelid = o.object_oid
WHERE a.attnum > 0 AND NOT a.attisdropped
  AND has_column_privilege('metrics_reader', o.object_oid, a.attnum, 'SELECT')
  AND NOT (o.schema_name = 'public'
           AND (o.relname::text, a.attname::text) IN (SELECT table_name, column_name FROM allowed))
UNION ALL
SELECT o.schema_name, o.relname, '(any column)', r.privilege
FROM objects o CROSS JOIN (VALUES ('INSERT'), ('UPDATE'), ('DELETE'), ('TRUNCATE')) AS r (privilege)
WHERE CASE WHEN r.privilege IN ('DELETE', 'TRUNCATE')
           THEN has_table_privilege('metrics_reader', o.object_oid, r.privilege)
           ELSE has_any_column_privilege('metrics_reader', o.object_oid, r.privilege) END
UNION ALL
SELECT n.nspname, '(any new table)', '', 'CREATE'
FROM pg_namespace n
WHERE n.nspname NOT LIKE 'pg\_%' AND has_schema_privilege('metrics_reader', n.oid, 'CREATE')
UNION ALL
SELECT current_database(), '(any new schema)', '', 'CREATE'
WHERE has_database_privilege('metrics_reader', current_database(), 'CREATE')
ORDER BY 1, 2, 3, 4;
