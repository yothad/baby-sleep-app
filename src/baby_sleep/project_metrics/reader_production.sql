-- Production: the read-only login of the project dashboards' collector (#382, PRD 0004
<<<<<<< HEAD
-- answer 6b; the user-interaction columns added in #383).
--
-- Run ONCE, by Yotam, in the PRODUCTION project's SQL editor, where the login doesn't
-- exist yet. Don't paste this file as it is: `uv run baby-sleep metrics-reader-sql prod`
-- prints it ready to run, with the password's verifier filled in (a one-way hash, so the
-- password itself never reaches the SQL history or the logs).
-- (Where the login already exists from #382: `metrics-reader-sql prod --add` prints only
-- what #383 adds, `reader_add_interaction.sql`; this file would stop at "role already
-- exists" and change nothing.)
--
-- What it does, all or nothing (one transaction):
--   1. one login, `metrics_reader`;
--   2. it may read these columns, and no other column, no other table, no write:
--        llm_calls       created_at, model, input_tokens, output_tokens   (#382)
--                        step, baby_id                                    (#383)
--        users           id, created_at, auth_id                          (#383)
--        babies          id, is_demo                                      (#383)
--        sleep_sessions  created_at, created_by_id, baby_id               (#383)
--        comments        created_at, author_id, baby_id                   (#383)
--        chat_messages   created_at, user_id, baby_id, role               (#383)
--      NOT granted: emails, names, birth dates, sleep start and end times, notes,
--      comment text, chat text and summaries, `llm_calls.user_id`, `baby_members`,
--      `chat_traces`;
--   3. one row-level-security policy on each of the six tables, for this login only. The
--      app's tables have row level security on with no policy, which hides every row from
--      any login but the table's owner; without its policy the login would always count 0.
-- It creates no table, no view and no function. The daily collector asks this login for
-- totals and counts per day, never for rows (src/baby_sleep/services/usage.py,
-- `llm_use_by_model`; src/baby_sleep/project_metrics/app_interaction.py).
--
-- What the login COULD read, whatever the collector asks (docs/PROJECT_METRICS.md, "How
-- the app databases are read"): those columns of EVERY row, not only counts.
--   * `llm_calls`: when each chatbot answer was given (to the microsecond), its model,
--     tokens and step, and which baby id it was about;
--   * every account's internal id, when it was created and its Supabase sign-in id; every
--     baby's id and whether it is the demo;
--   * for every sleep row, comment and chat message: WHICH user id created it for WHICH
--     baby id, and WHEN. No name, email or text, but the ids say who belongs with which
--     baby, and the time a sleep row was created is, for a sleep logged as it starts, the
--     time the baby fell asleep;
=======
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
>>>>>>> origin/dev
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

<<<<<<< HEAD
-- 2. The columns, and the schema they are in. First #382's four, then #383's (the same
-- lines as reader_add_interaction.sql; a test compares them).
GRANT USAGE ON SCHEMA public TO metrics_reader;
GRANT SELECT (created_at, model, input_tokens, output_tokens)
    ON public.llm_calls TO metrics_reader;
GRANT SELECT (id, created_at, auth_id) ON public.users TO metrics_reader;
GRANT SELECT (id, is_demo) ON public.babies TO metrics_reader;
GRANT SELECT (created_at, created_by_id, baby_id) ON public.sleep_sessions TO metrics_reader;
GRANT SELECT (created_at, author_id, baby_id) ON public.comments TO metrics_reader;
GRANT SELECT (created_at, user_id, baby_id, role) ON public.chat_messages TO metrics_reader;
GRANT SELECT (step, baby_id) ON public.llm_calls TO metrics_reader;

-- 3. Let this login, and only it, see the rows of the six tables (the columns above only).
CREATE POLICY metrics_reader_reads ON public.llm_calls
    FOR SELECT TO metrics_reader USING (true);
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
-- 2. The four columns, and the schema they are in.
GRANT USAGE ON SCHEMA public TO metrics_reader;
GRANT SELECT (created_at, model, input_tokens, output_tokens)
    ON public.llm_calls TO metrics_reader;

-- 3. Let this login, and only it, see the rows of `llm_calls` (the columns above only).
CREATE POLICY metrics_reader_reads ON public.llm_calls
    FOR SELECT TO metrics_reader USING (true);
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
<<<<<<< HEAD
    ('llm_calls', 'input_tokens'), ('llm_calls', 'output_tokens'),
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
    ('llm_calls', 'input_tokens'), ('llm_calls', 'output_tokens')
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
