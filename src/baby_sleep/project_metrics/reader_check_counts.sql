-- The part of the reader files' check query that is about the counting functions (#383).
-- Not run as it is: the command inserts it into the check query at the end of the SQL of
-- `metrics-reader-sql prod` and `dev` (with or without `--add`), the same for both.
-- Each block lists something that should not be; expected: no rows.
--
-- (#383) A function that runs with its owner's rights (SECURITY DEFINER) and that the
-- login may call can read what its owner can. Expected: only the two of `metrics_counts`
-- that count (`version()` runs with the caller's rights).
UNION ALL
SELECT n.nspname, p.proname, pg_get_function_identity_arguments(p.oid), 'EXECUTE (runs as its owner)'
FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
WHERE p.prosecdef
  AND n.nspname NOT IN ('pg_catalog', 'information_schema')
  AND has_schema_privilege('metrics_reader', n.oid, 'USAGE')
  AND has_function_privilege('metrics_reader', p.oid, 'EXECUTE')
  -- By name AND argument types: a look-alike with other arguments is listed.
  AND NOT (n.nspname = 'metrics_counts'
           AND (p.proname::text, oidvectortypes(p.proargtypes)) IN (
               ('interaction_daily', 'date, date'), ('chat_answers', 'date, date')))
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
-- (#383) A counting function that is missing or not as created. As created: its
-- search_path is exactly `pg_catalog, pg_temp` (with any other, the caller's temporary
-- schema could be searched first and the caller could run its own code as the owner);
-- the two that count run as their owner, and that owner is the owner of `public.users`
-- (anyone else would be hidden the rows by row level security); `version()` runs with
-- the caller's rights.
UNION ALL
SELECT 'metrics_counts', f.name, '', 'MISSING or not as created'
FROM (VALUES ('version', '', false), ('interaction_daily', 'date, date', true),
             ('chat_answers', 'date, date', true)) AS f (name, arguments, runs_as_owner)
WHERE NOT EXISTS (
    SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE n.nspname = 'metrics_counts' AND p.proname = f.name
      AND oidvectortypes(p.proargtypes) = f.arguments
      AND p.prosecdef = f.runs_as_owner
      AND p.proconfig = ARRAY['search_path=pg_catalog, pg_temp']
      AND (NOT f.runs_as_owner OR p.proowner = (
            SELECT c.relowner FROM pg_class c JOIN pg_namespace t ON t.oid = c.relnamespace
            WHERE t.nspname = 'public' AND c.relname = 'users')))
-- (#383) A group the login is a member of: it could take that group's rights.
UNION ALL
SELECT '(role)', g.rolname::text, '', 'MEMBER OF'
FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid
WHERE m.member = (SELECT oid FROM pg_roles WHERE rolname = 'metrics_reader')
