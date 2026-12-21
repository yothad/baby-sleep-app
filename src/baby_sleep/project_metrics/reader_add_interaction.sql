-- The collector's read-only login: the read rights of the "4. User interaction" dashboard
-- (#383), ADDED to a `metrics_reader` login that already exists.
--
-- For a project where the SQL of #382 was already run (`metrics-reader-sql prod` or
-- `dev`). Run by Yotam in that project's SQL editor: `uv run baby-sleep
-- metrics-reader-sql prod --add` (or `dev --add`) prints this file with the check query
-- below it. No password: the login and its secret stay as they are.
-- (Where the login doesn't exist yet, run the full SQL instead, without `--add`: it
-- holds everything below too. This file then stops at its first statement and changes
-- nothing.)
--
-- Safe to run more than once: a second run changes nothing. All or nothing (one
-- transaction).
--
-- What it adds, the same on production and on staging:
--   1. the login may read these columns, and no other column of these tables:
--        users           id, created_at, auth_id
--        babies          id, is_demo
--        sleep_sessions  created_at, created_by_id, baby_id
--        comments        created_at, author_id, baby_id
--        chat_messages   created_at, user_id, baby_id, role
--        llm_calls       step, baby_id   (besides the four columns of #382)
--      NOT granted: emails, names, birth dates, sleep start and end times, notes,
--      comment text, chat text and summaries, `baby_members`, `chat_traces`, any write;
--   2. one row-level-security policy on each of the five tables new to the login, for
--      this login only (`llm_calls` has its policy since #382). The app's tables have row
--      level security on with no policy, which hides every row from any login but the
--      table's owner; without its policy the login would always count 0.
-- It creates no table, no view and no function.
--
-- What the login COULD then read, whatever the collector asks (docs/PROJECT_METRICS.md,
-- "How the app databases are read"): those columns of EVERY row, not only counts. That
-- is: every account's internal id, when it was created and its Supabase sign-in id; every
-- baby's id; and for every sleep row, comment and chat message, WHICH user id created it
-- for WHICH baby id, and WHEN (to the microsecond). No name, email or text, but the ids
-- say who belongs with which baby, and the time a sleep row was created is, for a sleep
-- logged as it starts, the time the baby fell asleep. The collector asks for counts per
-- day only (src/baby_sleep/project_metrics/app_interaction.py).

BEGIN;

-- Stop here when the login isn't there: nothing below would make sense.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'metrics_reader') THEN
        RAISE EXCEPTION 'the login metrics_reader does not exist here: run the full SQL (metrics-reader-sql without --add) instead';
    END IF;
END
$$;

-- 1. The columns.
GRANT SELECT (id, created_at, auth_id) ON public.users TO metrics_reader;
GRANT SELECT (id, is_demo) ON public.babies TO metrics_reader;
GRANT SELECT (created_at, created_by_id, baby_id) ON public.sleep_sessions TO metrics_reader;
GRANT SELECT (created_at, author_id, baby_id) ON public.comments TO metrics_reader;
GRANT SELECT (created_at, user_id, baby_id, role) ON public.chat_messages TO metrics_reader;
GRANT SELECT (step, baby_id) ON public.llm_calls TO metrics_reader;

-- 2. Let this login, and only it, see the rows of the five tables (the columns above
-- only). Dropped first, so a second run doesn't fail on "already exists".
DROP POLICY IF EXISTS metrics_reader_reads ON public.users;
CREATE POLICY metrics_reader_reads ON public.users
    FOR SELECT TO metrics_reader USING (true);
DROP POLICY IF EXISTS metrics_reader_reads ON public.babies;
CREATE POLICY metrics_reader_reads ON public.babies
    FOR SELECT TO metrics_reader USING (true);
DROP POLICY IF EXISTS metrics_reader_reads ON public.sleep_sessions;
CREATE POLICY metrics_reader_reads ON public.sleep_sessions
    FOR SELECT TO metrics_reader USING (true);
DROP POLICY IF EXISTS metrics_reader_reads ON public.comments;
CREATE POLICY metrics_reader_reads ON public.comments
    FOR SELECT TO metrics_reader USING (true);
DROP POLICY IF EXISTS metrics_reader_reads ON public.chat_messages;
CREATE POLICY metrics_reader_reads ON public.chat_messages
    FOR SELECT TO metrics_reader USING (true);

COMMIT;
