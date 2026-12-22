-- The counting functions of the "4. User interaction" dashboard (#383), ADDED to a
-- project whose `metrics_reader` login already exists (from #382's SQL), or run again
-- after a definition changed.
--
-- Run by Yotam in that project's SQL editor: `uv run baby-sleep metrics-reader-sql prod
-- --add` (or `dev --add`) prints this file with the functions and the check query filled
-- in. No password: the login and its secret stay as they are, and so do its rights on
-- tables (the four columns of `llm_calls` of decision 0021; nothing is added to them).
-- (Where the login doesn't exist yet, run the full SQL instead, without `--add`: it
-- holds everything below too. This file then stops at its first statement and changes
-- nothing.)
--
-- Safe to run more than once: a second run leaves the same functions and rights. All or
-- nothing (one transaction).

BEGIN;

-- Stop here when the login isn't there: nothing below would make sense.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'metrics_reader') THEN
        RAISE EXCEPTION 'the login metrics_reader does not exist here: run the full SQL (metrics-reader-sql without --add) instead';
    END IF;
END
$$;

-- COUNTS FILE: the command inserts reader_counts.sql here.

COMMIT;
