<<<<<<< HEAD
-- Staging: the read-only login of the project dashboards' collector (#382; the
-- user-interaction columns added in #383).
--
-- Run ONCE, by Yotam, in the STAGING project's SQL editor, where the login doesn't exist
-- yet. Don't paste this file as it is: `uv run baby-sleep metrics-reader-sql dev` prints
-- it ready to run, with the password's verifier filled in.
-- (Where the login already exists from #382: `metrics-reader-sql dev --add` prints only
-- what #383 adds, `reader_add_interaction.sql`.)
=======
-- Staging: the read-only login of the project dashboards' collector (#382).
--
-- Run ONCE, by Yotam, in the STAGING project's SQL editor. Don't paste this file as it
-- is: `uv run baby-sleep metrics-reader-sql dev` prints it ready to run, with the
-- password's verifier filled in.
>>>>>>> origin/dev
--
-- A login of its own, NOT `metrics_collector`: the collector owns the `metrics` schema
-- Grafana reads, and a view it created there would run with its rights. So the collector
-- keeps no right on any app table, and the app tables are read by this login, which has
-- no right on `metrics`.
--
-- What it does, all or nothing (one transaction):
--   1. one login, `metrics_reader`;
--   2. it may read four columns of `llm_calls` (created_at, model, input_tokens,
--      output_tokens), as on production, and two of `chat_traces` (created_at, error):
--      the 429 refusals can only be counted from `error`. Staging holds no real family;
<<<<<<< HEAD
--      production's login never gets this. Since #383 also, exactly as on production:
--      `llm_calls` step, baby_id; `users` id, created_at, auth_id; `babies` id, is_demo;
--      `sleep_sessions` created_at, created_by_id, baby_id; `comments` created_at,
--      author_id, baby_id; `chat_messages` created_at, user_id, baby_id, role;
=======
--      production's login never gets this;
>>>>>>> origin/dev
--   3. one row-level-security policy per table, for this login only (the app's tables
--      hide every row from any login but their owner otherwise).
-- The last query lists whatever the login can reach beyond that: expect no rows.
-- To take the login away again: `uv run baby-sleep metrics-reader-sql dev --remove`.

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

-- 2. The columns, and the schema they are in.
GRANT USAGE ON SCHEMA public TO metrics_reader;
GRANT SELECT (created_at, model, input_tokens, output_tokens)
    ON public.llm_calls TO metrics_reader;
GRANT SELECT (created_at, error) ON public.chat_traces TO metrics_reader;
<<<<<<< HEAD
-- #383's columns (the same lines as reader_add_interaction.sql; a test compares them).
GRANT SELECT (id, created_at, auth_id) ON public.users TO metrics_reader;
GRANT SELECT (id, is_demo) ON public.babies TO metrics_reader;
GRANT SELECT (created_at, created_by_id, baby_id) ON public.sleep_sessions TO metrics_reader;
GRANT SELECT (created_at, author_id, baby_id) ON public.comments TO metrics_reader;
GRANT SELECT (created_at, user_id, baby_id, role) ON public.chat_messages TO metrics_reader;
GRANT SELECT (step, baby_id) ON public.llm_calls TO metrics_reader;

-- 3. Let this login, and only it, see the rows of these tables (the columns above only).
=======

-- 3. Let this login, and only it, see the rows of the two tables (the columns above only).
>>>>>>> origin/dev
CREATE POLICY metrics_reader_reads ON public.llm_calls
    FOR SELECT TO metrics_reader USING (true);
CREATE POLICY metrics_reader_reads ON public.chat_traces
    FOR SELECT TO metrics_reader USING (true);
<<<<<<< HEAD
CREATE POLICY metrics_reader_reads ON public.users
    FOR SELECT TO metrics_reader USING (true);
CREATE POLICY metrics_reader_reads ON public.babies
    FOR SELECT TO metrics_reader USING (true);
CREATE POLICY metrics_reader_reads ON public.sleep_sessions
    FOR SELECT TO metrics_reader USING (true);
CREATE POLICY metrics_reader_reads ON public.comments
    FOR SELECT TO metrics_reader USING (true);
CREATE POLICY metrics_reader_reads ON public.chat_messages
    FOR SELECT TO metrics_reader USING (true);
=======
>>>>>>> origin/dev

COMMIT;

-- CHECK: everything the login can reach beyond the list above. Expected: no rows.
-- Any column it may read other than the ones granted; any write; any place it may create
-- tables or schemas. (TEMP tables, which PUBLIC may create by default, aren't listed: they
-- vanish with the session and hold nothing of the app's. Postgres's own catalogs
-- (`pg_catalog`, `information_schema`) are readable by every login and aren't listed;
-- they show each table's approximate row count and size, never its rows.)
WITH allowed (table_name, column_name) AS (VALUES
    ('llm_calls', 'created_at'), ('llm_calls', 'model'),
    ('llm_calls', 'input_tokens'), ('llm_calls', 'output_tokens'),
<<<<<<< HEAD
    ('chat_traces', 'created_at'), ('chat_traces', 'error'),
    -- #383, the user-interaction counts
    ('llm_calls', 'step'), ('llm_calls', 'baby_id'),
    ('users', 'id'), ('users', 'created_at'), ('users', 'auth_id'),
    ('babies', 'id'), ('babies', 'is_demo'),
    ('sleep_sessions', 'created_at'), ('sleep_sessions', 'created_by_id'),
    ('sleep_sessions', 'baby_id'),
    ('comments', 'created_at'), ('comments', 'author_id'), ('comments', 'baby_id'),
    ('chat_messages', 'created_at'), ('chat_messages', 'user_id'),
    ('chat_messages', 'baby_id'), ('chat_messages', 'role')
=======
    ('chat_traces', 'created_at'), ('chat_traces', 'error')
>>>>>>> origin/dev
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
