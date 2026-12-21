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
--   4. (#383) one schema, `metrics_counts`, with three functions that return COUNTS per
--      UTC day (new sign-ups, active people, sleeps logged, comments, chat questions,
--      chat answers by step), and the right to call them for this login only. They run
--      with their owner's rights, so the login needs, and gets, no right on `users`,
--      `babies`, `sleep_sessions`, `comments`, `chat_messages` or `baby_members`.
-- It creates no table and no view. The daily collector asks this login for totals per
-- day and model, never for rows (src/baby_sleep/services/usage.py, `llm_use_by_model`),
-- and calls the counting functions (src/baby_sleep/project_metrics/app_interaction.py).
-- (Where the login already exists from #382: `metrics-reader-sql prod --add` prints only
-- step 4; this file would stop at "role already exists" and change nothing.)
--
-- What the login COULD read, whatever the collector asks (docs/PROJECT_METRICS.md, "How
-- the app databases are read"):
--   * those four columns of EVERY row of `llm_calls`: when each chatbot answer was given
--     (to the microsecond), its model and its tokens. No user, no baby, no text;
--   * through the counting functions: counts per UTC day, for any days it asks for.
--     Never a row, an id, a time of day or text;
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

-- 4. (#383) The counting functions of the user-interaction dashboard, in a schema of
-- their own, and the right to call them. NO further right on any table: what the login
-- reads row by row stays the columns of step 2.
-- COUNTS FILE: the command inserts reader_counts.sql here.

COMMIT;

-- CHECK: everything the login can reach beyond the list above. Expected: no rows.
-- Any column it may read other than the ones granted; any write; any place it may create
-- tables or schemas; and since #383 any function it may call that runs with its owner's
-- rights other than the three counting functions, anyone else who may call those, a
-- counting function that is missing, and any group the login belongs to. (TEMP tables,
-- which PUBLIC may create by default, aren't listed: they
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
-- (#383) A function that runs with its owner's rights (SECURITY DEFINER) and that the
-- login may call can read what its owner can. Expected: only the three of
-- `metrics_counts`, which return counts.
UNION ALL
SELECT n.nspname, p.proname, pg_get_function_identity_arguments(p.oid), 'EXECUTE (runs as its owner)'
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE p.prosecdef
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND has_schema_privilege('metrics_reader', n.oid, 'USAGE')
  AND has_function_privilege('metrics_reader', p.oid, 'EXECUTE')
  AND NOT (n.nspname = 'metrics_counts'
           AND p.proname IN ('version', 'interaction_daily', 'chat_answers'))
-- (#383) Anyone but their owner and the login who may call the counting functions (PUBLIC
-- is every login, and so Supabase's `anon` and `authenticated`).
UNION ALL
SELECT 'metrics_counts', p.proname,
       CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END,
       'EXECUTE (someone else may call it)'
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
WHERE n.nspname = 'metrics_counts' AND a.privilege_type = 'EXECUTE'
  AND a.grantee <> p.proowner
  AND a.grantee <> (SELECT oid FROM pg_roles WHERE rolname = 'metrics_reader')
-- (#383) A counting function that is missing, doesn't run as its owner or has no empty
-- search_path.
UNION ALL
SELECT 'metrics_counts', f.name, '', 'MISSING or not as created'
FROM (VALUES ('version'), ('interaction_daily'), ('chat_answers')) AS f (name)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'metrics_counts' AND p.proname = f.name AND p.prosecdef
      AND p.proconfig @> ARRAY['search_path=""'])
-- (#383) A group the login is a member of: it could take that group's rights.
UNION ALL
SELECT '(role)', g.rolname::text, '', 'MEMBER OF'
FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'metrics_reader')
ORDER BY 1, 2, 3, 4;
