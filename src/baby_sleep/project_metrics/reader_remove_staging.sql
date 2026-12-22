-- STAGING: take the collector's read-only login away again (#382, #383).
--
-- Run by Yotam in the STAGING project's SQL editor (`uv run baby-sleep
-- metrics-reader-sql dev --remove` prints this file), for example when its password may
-- have leaked. The first three lines close the door in a transaction of their own, so
-- the login is shut out even if a later line fails (an SQL editor may send the whole
-- text as one request, and then one failing line would undo everything before it). The
-- other lines use IF EXISTS where they can, so the file also works where #383's
-- functions were never added. (`DROP OWNED BY metrics_reader` would be
-- shorter, but Postgres refuses it to a login that isn't a superuser, as Supabase's
-- `postgres` isn't.) A session the login already has open stays open until it ends (the
-- collector's last a few seconds), but loses its rights with the lines below.

BEGIN;
ALTER ROLE metrics_reader NOLOGIN;  -- closes the door at once
COMMIT;
DROP POLICY IF EXISTS metrics_reader_reads ON public.llm_calls;
REVOKE ALL ON public.llm_calls FROM metrics_reader;
DROP POLICY metrics_reader_reads ON public.chat_traces;
REVOKE ALL ON public.chat_traces FROM metrics_reader;
REVOKE ALL ON SCHEMA public FROM metrics_reader;
DROP FUNCTION IF EXISTS metrics_counts.version();
DROP FUNCTION IF EXISTS metrics_counts.interaction_daily(date, date);
DROP FUNCTION IF EXISTS metrics_counts.chat_answers(date, date);
DROP SCHEMA IF EXISTS metrics_counts;
DROP ROLE metrics_reader;

-- CHECK: what is left of the login. Expected: no rows.
SELECT 'login' AS what, rolname::text AS name FROM pg_roles WHERE rolname = 'metrics_reader'
UNION ALL
SELECT 'schema', nspname::text FROM pg_namespace WHERE nspname = 'metrics_counts'
UNION ALL
SELECT 'policy', tablename || '.' || policyname FROM pg_policies
WHERE policyname = 'metrics_reader_reads' OR 'metrics_reader' = ANY (roles)
ORDER BY 1, 2;
