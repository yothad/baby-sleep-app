-- The counting functions of the "4. User interaction" dashboard (#383): the ONLY way the
-- collector's `metrics_reader` login gets at how the app is used.
--
-- Not run as it is: `uv run baby-sleep metrics-reader-sql prod` (or `dev`) inserts this
-- file into the SQL that creates the login, and `... --add` into the SQL for a project
-- whose login already exists. The same on production and on staging.
--
-- What it creates (and replaces, when run again):
--   * one schema, `metrics_counts`, apart from `public` so that Supabase's Data API never
--     serves it (don't add it to Settings -> API -> Exposed schemas);
--   * three functions in it. They run with the rights of whoever runs this SQL (SECURITY
--     DEFINER; in Supabase's SQL editor that is `postgres`, which owns the app's tables),
--     with an empty search_path, so every name inside is written with its schema:
--       version()                       -> the version of these functions (a number)
--       interaction_daily(first, last)  -> one line of COUNTS per UTC day
--       chat_answers(first, last)       -> one line per UTC day and step, with a count
--   * the right to call them, for `metrics_reader` ONLY: taken from PUBLIC (every login,
--     and so Supabase's `anon` and `authenticated`), and from those roles by name.
-- The login gets NO right on any table for this: no column of `users`, `babies`,
-- `sleep_sessions`, `comments`, `chat_messages` or `baby_members`, and no policy. User and
-- baby ids are used only inside the functions; what comes out is a day, a step name from
-- a short list of shapes, and numbers.
--
-- Changing a definition (docs/PROJECT_METRICS.md, "User interaction") means changing this
-- file, raising the number in version() and COUNTS_VERSION in app_interaction.py, and
-- running the `--add` SQL again in both projects. Until then the collector's two sources
-- of that project fail with "version N, the collector expects M" and their rows stay.

CREATE SCHEMA IF NOT EXISTS metrics_counts;

-- Dropped first: `CREATE OR REPLACE` can't change what a function returns, and a later
-- version may. All inside the caller's transaction, so there is no moment without them.
DROP FUNCTION IF EXISTS metrics_counts.version();
DROP FUNCTION IF EXISTS metrics_counts.interaction_daily(date, date);
DROP FUNCTION IF EXISTS metrics_counts.chat_answers(date, date);

CREATE FUNCTION metrics_counts.version() RETURNS integer
    LANGUAGE sql IMMUTABLE SECURITY DEFINER SET search_path = ''
    AS 'SELECT 1';

-- One line of counts per UTC day from first_day to last_day, days with nothing included.
--   events       every sleep row, comment and chat question, with who created it and
--                whether its baby is the demo baby;
--   demo_people  the members of a demo baby: the demo accounts;
--   counted      the events of the days asked (and the 6 days before, for the 7-day
--                count), demo babies left out; a demo account counts as nobody.
-- A day is the UTC calendar day of `created_at`, not the sleep day.
CREATE FUNCTION metrics_counts.interaction_daily(first_day date, last_day date)
    RETURNS TABLE (
        day date,
        new_signups bigint,
        active_people bigint,
        active_people_7d bigint,
        sleeps_logged bigint,
        comments_written bigint,
        chat_questions bigint,
        chat_askers bigint
    )
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = ''
    AS $function$
#variable_conflict use_column
DECLARE
    since timestamptz := ((first_day - 6)::timestamp AT TIME ZONE 'UTC');
    until timestamptz := ((last_day + 1)::timestamp AT TIME ZONE 'UTC');
BEGIN
    -- The app's tables have row level security on with no policy. Their owner reads them
    -- all the same; anyone else would read NO row and get no error, and every count
    -- would be a quiet zero. So refuse to count rather than return zeros.
    IF row_security_active('public.users') OR row_security_active('public.babies')
       OR row_security_active('public.baby_members')
       OR row_security_active('public.sleep_sessions')
       OR row_security_active('public.comments')
       OR row_security_active('public.chat_messages') THEN
        RAISE EXCEPTION 'metrics_counts: row level security hides the app tables from the owner of this function';
    END IF;
    RETURN QUERY
    WITH events AS (
        SELECT 'sleep' AS kind, s.created_at, s.created_by_id AS person, b.is_demo
        FROM public.sleep_sessions s JOIN public.babies b ON b.id = s.baby_id
        WHERE s.created_at >= since AND s.created_at < until
        UNION ALL
        SELECT 'comment', c.created_at, c.author_id, b.is_demo
        FROM public.comments c JOIN public.babies b ON b.id = c.baby_id
        WHERE c.created_at >= since AND c.created_at < until
        UNION ALL
        SELECT 'question', m.created_at, m.user_id, b.is_demo
        FROM public.chat_messages m JOIN public.babies b ON b.id = m.baby_id
        WHERE m.role = 'user' AND m.created_at >= since AND m.created_at < until
    ),
    demo_people AS (
        SELECT DISTINCT bm.user_id AS person
        FROM public.baby_members bm JOIN public.babies b ON b.id = bm.baby_id
        WHERE b.is_demo
    ),
    counted AS (
        SELECT e.kind,
               (e.created_at AT TIME ZONE 'UTC')::date AS day,
               CASE WHEN e.person IN (SELECT d.person FROM demo_people d) THEN NULL
                    ELSE e.person END AS person
        FROM events e
        WHERE NOT e.is_demo
    ),
    signups AS (
        SELECT (u.created_at AT TIME ZONE 'UTC')::date AS day, count(*) AS people
        FROM public.users u
        WHERE u.auth_id IS NOT NULL
          AND u.created_at >= since AND u.created_at < until
          AND u.id NOT IN (SELECT d.person FROM demo_people d)
        GROUP BY 1
    ),
    days AS (
        SELECT g::date AS day
        FROM generate_series(first_day::timestamp, last_day::timestamp, interval '1 day') g
    )
    SELECT d.day,
           COALESCE((SELECT s.people FROM signups s WHERE s.day = d.day), 0),
           count(DISTINCT e.person) FILTER (WHERE e.day = d.day),
           count(DISTINCT e.person),
           count(e.kind) FILTER (WHERE e.day = d.day AND e.kind = 'sleep'),
           count(e.kind) FILTER (WHERE e.day = d.day AND e.kind = 'comment'),
           count(e.kind) FILTER (WHERE e.day = d.day AND e.kind = 'question'),
           count(DISTINCT e.person) FILTER (WHERE e.day = d.day AND e.kind = 'question')
    FROM days d
    LEFT JOIN counted e ON e.day BETWEEN d.day - 6 AND d.day
    GROUP BY d.day
    ORDER BY d.day;
END
$function$;

-- Chat answers per UTC day and step (`llm_calls.step`). An answer whose baby was deleted
-- since (the link is empty) still counts; an answer about a demo baby doesn't.
-- Two things never leave as they are:
--   * `emergency` (the chatbot's reply to a question that matched its emergency rules) is
--     counted under `chat`: with two or three families, "one emergency answer that day"
--     would be a health event of a known family;
--   * a step that hasn't the shape of a short label is counted under `other`, so no text
--     comes out of this function.
CREATE FUNCTION metrics_counts.chat_answers(first_day date, last_day date)
    RETURNS TABLE (day date, step text, answers bigint)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = ''
    AS $function$
#variable_conflict use_column
DECLARE
    since timestamptz := (first_day::timestamp AT TIME ZONE 'UTC');
    until timestamptz := ((last_day + 1)::timestamp AT TIME ZONE 'UTC');
BEGIN
    IF row_security_active('public.llm_calls') OR row_security_active('public.babies') THEN
        RAISE EXCEPTION 'metrics_counts: row level security hides the app tables from the owner of this function';
    END IF;
    RETURN QUERY
    SELECT (c.created_at AT TIME ZONE 'UTC')::date,
           CASE WHEN c.step = 'emergency' THEN 'chat'
                WHEN c.step ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND c.step !~ '[0-9]{8}'
                    THEN c.step::text
                ELSE 'other' END,
           count(*)
    FROM public.llm_calls c LEFT JOIN public.babies b ON b.id = c.baby_id
    WHERE c.created_at >= since AND c.created_at < until
      AND NOT COALESCE(b.is_demo, false)
    GROUP BY 1, 2
    ORDER BY 1, 2;
END
$function$;

-- Who may call them: `metrics_reader`, nobody else. A new function may be called by
-- every login (PUBLIC) until that is taken away; Supabase may also give its API roles
-- rights on new functions by default, so those are taken away by name where they exist.
REVOKE ALL ON SCHEMA metrics_counts FROM PUBLIC;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA metrics_counts FROM PUBLIC;
DO $$
DECLARE
    api_role text;
BEGIN
    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
            EXECUTE format('REVOKE ALL ON SCHEMA metrics_counts FROM %I', api_role);
            EXECUTE format(
                'REVOKE ALL ON ALL FUNCTIONS IN SCHEMA metrics_counts FROM %I', api_role);
        END IF;
    END LOOP;
END
$$;
GRANT USAGE ON SCHEMA metrics_counts TO metrics_reader;
GRANT EXECUTE ON FUNCTION metrics_counts.version() TO metrics_reader;
GRANT EXECUTE ON FUNCTION metrics_counts.interaction_daily(date, date) TO metrics_reader;
GRANT EXECUTE ON FUNCTION metrics_counts.chat_answers(date, date) TO metrics_reader;
