-- STAGING: take the collector's read-only login away again (#382).
--
-- Run by Yotam in the STAGING project's SQL editor (`uv run baby-sleep
-- metrics-reader-sql dev --remove` prints this file), for example when its password may
-- have leaked. Not one transaction, on purpose: the first line closes the door at once,
-- whatever happens to the lines after it. (`DROP OWNED BY metrics_reader` would be
-- shorter, but Postgres refuses it to a login that isn't a superuser, as Supabase's
-- `postgres` isn't.) A session the login already has open stays open until it ends (the
-- collector's last a few seconds), but loses its rights with the lines below.

ALTER ROLE metrics_reader NOLOGIN;  -- closes the door at once
DROP POLICY metrics_reader_reads ON public.llm_calls;
REVOKE ALL ON public.llm_calls FROM metrics_reader;
DROP POLICY metrics_reader_reads ON public.chat_traces;
REVOKE ALL ON public.chat_traces FROM metrics_reader;
REVOKE ALL ON SCHEMA public FROM metrics_reader;
DROP ROLE metrics_reader;

-- CHECK: what is left of the login. Expected: no rows.
SELECT 'login' AS what, rolname::text AS name FROM pg_roles WHERE rolname = 'metrics_reader'
UNION ALL
SELECT 'policy', tablename || '.' || policyname FROM pg_policies
WHERE policyname = 'metrics_reader_reads' OR 'metrics_reader' = ANY (roles)
ORDER BY 1, 2;
