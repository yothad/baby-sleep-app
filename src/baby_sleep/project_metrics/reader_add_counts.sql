-- For a project whose `metrics_reader` login already exists (from #382's SQL): brings it up
-- to date, and is run again after a definition changed. Two things:
--   1. (#443) its policy on `llm_calls` shows it only the rows with a model, as the full
--      SQL now makes it (it was every row, `USING (true)`). Staging's policy on
--      `chat_traces` stays as it is;
--   2. (#383) the counting functions of the "4. User interaction" dashboard.
--
-- Run by Yotam in that project's SQL editor: `uv run baby-sleep metrics-reader-sql prod
-- --add` (or `dev --add`) prints this file with the functions and the check query filled
-- in. No password: the login and its secret stay as they are, and so do its rights on
-- tables (the four columns of `llm_calls` of decision 0021; nothing is added to them).
-- (Where the login doesn't exist yet, run the full SQL instead, without `--add`: it
-- holds everything below too. This file then stops at its first statement and changes
-- nothing.)
--
-- Safe to run more than once: a second run leaves the same policy, functions and rights.
-- All or nothing (one transaction).

BEGIN;
-- (#443) Give up after 5 s instead of waiting for a lock on `llm_calls`: DROP/CREATE POLICY
-- lock the table until COMMIT, and every chat answer's write would queue behind this
-- script. If it stops with "canceling statement due to lock timeout", nothing changed:
-- run it again.
SET LOCAL lock_timeout = '5s';

-- Stop here when the login isn't there: nothing below would make sense.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'metrics_reader') THEN
        RAISE EXCEPTION 'the login metrics_reader does not exist here: run the full SQL (metrics-reader-sql without --add) instead';
    END IF;
END
$$;

-- 1. (#443) The policy, made again as the full SQL makes it: dropped and created in this
-- one transaction, so the login is never without it, and the result is the same whatever
-- the old one said (or if it was missing).
DROP POLICY IF EXISTS metrics_reader_reads ON public.llm_calls;
CREATE POLICY metrics_reader_reads ON public.llm_calls
    FOR SELECT TO metrics_reader USING (model IS NOT NULL);

-- 2. (#383) The counting functions.
-- COUNTS FILE: the command inserts reader_counts.sql here.

COMMIT;
