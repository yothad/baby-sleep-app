-- The counting functions of the "4. User interaction" dashboard (#383): the ONLY way the
-- collector's `metrics_reader` login gets at how the app is used.
--
-- SECURITY: EVERY CHANGE TO THIS FILE NEEDS A SECURITY REVIEW, even a one-word one.
-- Two of these functions run with the rights of their owner (on Supabase: `postgres`,
-- which can read and change every table). A mistake here is a mistake made with those
-- rights. Rules that must hold (tests/test_project_metrics_interaction.py checks them):
--   * `SET search_path = pg_catalog, pg_temp` on each, with `pg_temp` LAST. Without it
--     Postgres looks in the CALLER's temporary schema first for type names, and the
--     caller could make the function run its own code (found in the review of #402);
--   * every table written as `public.…` and every type as `pg_catalog.…`;
--   * inside the functions: no dynamic SQL (EXECUTE), no argument but the two dates;
--   * only finished UTC days are returned, and at most 100 days per call.
--
-- Not run as it is: `uv run baby-sleep metrics-reader-sql prod` (or `dev`) inserts this
-- file into the SQL that creates the login, and `... --add` into the SQL for a project
-- whose login already exists. The same on production and on staging.
--
-- What it creates (and replaces, when run again):
--   * one schema, `metrics_counts`, apart from `public` so that Supabase's Data API never
--     serves it (don't add it to Settings -> API -> Exposed schemas);
--   * three functions in it:
--       version()                       -> the version of these functions (a number)
--       interaction_daily(first, last)  -> one line of COUNTS per UTC day
--       chat_answers(first, last)       -> one line per UTC day and step, with a count
--     The two that count run with the rights of whoever runs this SQL (SECURITY DEFINER;
--     in Supabase's SQL editor that is `postgres`, which owns the app's tables).
--     `version()` reads nothing and runs with the caller's rights.
--   * FINISHED DAYS ONLY: they never return today's (UTC) unfinished day or a later one,
--     whatever is asked. A count of today would go up at each new sleep or question, so
--     asking again and again would show the time of each event.
--   * the right to call them, for `metrics_reader` ONLY: taken from PUBLIC (every login,
--     and so Supabase's `anon` and `authenticated`), and from those roles by name.
-- The login gets NO right on any table for this: no column of `users`, `babies`,
-- `sleep_sessions`, `comments`, `chat_messages` or `baby_members`, and no policy. User and
-- baby ids are used only inside the functions; what comes out is a finished day, a step
-- name from a short list of shapes, and numbers.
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

CREATE FUNCTION metrics_counts.version() RETURNS pg_catalog.int4
    LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = pg_catalog, pg_temp
    AS 'SELECT 1';

-- One line of counts per UTC day from first_day to last_day, days with nothing included;
-- never today (UTC) or later. More than 100 days, or a date that isn't a real day
-- (`infinity`), is refused.
--   events       every sleep row, comment and chat question, with who created it and
--                whether its baby is the demo baby;
--   demo_people  the members of a demo baby: the demo accounts;
--   counted      the events of the days asked (and the 6 days before, for the 7-day
--                count), demo babies left out; a demo account counts as nobody.
-- A day is the UTC calendar day of `created_at`, not the sleep day.
CREATE FUNCTION metrics_counts.interaction_daily(
        first_day pg_catalog.date, last_day pg_catalog.date)
    RETURNS TABLE (
        day pg_catalog.date,
        new_signups pg_catalog.int8,
        active_people pg_catalog.int8,
        active_people_7d pg_catalog.int8,
        sleeps_logged pg_catalog.int8,
        comments_written pg_catalog.int8,
        chat_questions pg_catalog.int8,
        chat_askers pg_catalog.int8
    )
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
    AS $function$
#variable_conflict use_column
DECLARE
    -- The last finished UTC day, and the last day this call returns.
    v_yesterday pg_catalog.date :=
        (pg_catalog.now() AT TIME ZONE 'UTC')::pg_catalog.date - 1;
    v_last pg_catalog.date;
    v_since pg_catalog.timestamptz;
    v_until pg_catalog.timestamptz;
BEGIN
    IF first_day IS NULL OR last_day IS NULL
       OR NOT pg_catalog.isfinite(first_day) OR NOT pg_catalog.isfinite(last_day)
       OR last_day - first_day >= 100 THEN
        RAISE EXCEPTION 'metrics_counts: asked for more than 100 days, or for a date that is not a day'
            USING ERRCODE = 'invalid_parameter_value';
    END IF;
    v_last := LEAST(last_day, v_yesterday);
    v_since := ((first_day - 6)::pg_catalog.timestamp AT TIME ZONE 'UTC');
    v_until := ((v_last + 1)::pg_catalog.timestamp AT TIME ZONE 'UTC');
    -- The app's tables have row level security on with no policy. Their owner reads them
    -- all the same; anyone else would read NO row and get no error, and every count
    -- would be a quiet zero. So refuse to count rather than return zeros.
    IF pg_catalog.row_security_active('public.users') OR pg_catalog.row_security_active('public.babies')
       OR pg_catalog.row_security_active('public.baby_members')
       OR pg_catalog.row_security_active('public.sleep_sessions')
       OR pg_catalog.row_security_active('public.comments')
       OR pg_catalog.row_security_active('public.chat_messages') THEN
        RAISE EXCEPTION 'metrics_counts: row level security hides the app tables from the owner of this function';
    END IF;
    RETURN QUERY
    WITH events AS (
        SELECT 'sleep' AS kind, s.created_at, s.created_by_id AS person, b.is_demo
        FROM public.sleep_sessions s JOIN public.babies b ON b.id = s.baby_id
        WHERE s.created_at >= v_since AND s.created_at < v_until
        UNION ALL
        SELECT 'comment', c.created_at, c.author_id, b.is_demo
        FROM public.comments c JOIN public.babies b ON b.id = c.baby_id
        WHERE c.created_at >= v_since AND c.created_at < v_until
        UNION ALL
        SELECT 'question', m.created_at, m.user_id, b.is_demo
        FROM public.chat_messages m JOIN public.babies b ON b.id = m.baby_id
        WHERE m.role = 'user' AND m.created_at >= v_since AND m.created_at < v_until
    ),
    demo_people AS (
        SELECT DISTINCT bm.user_id AS person
        FROM public.baby_members bm JOIN public.babies b ON b.id = bm.baby_id
        WHERE b.is_demo
    ),
    counted AS (
        SELECT e.kind,
               (e.created_at AT TIME ZONE 'UTC')::pg_catalog.date AS day,
               CASE WHEN e.person IN (SELECT d.person FROM demo_people d) THEN NULL
                    ELSE e.person END AS person
        FROM events e
        WHERE NOT e.is_demo
    ),
    signups AS (
        SELECT (u.created_at AT TIME ZONE 'UTC')::pg_catalog.date AS day, count(*) AS people
        FROM public.users u
        WHERE u.auth_id IS NOT NULL
          AND u.created_at >= v_since AND u.created_at < v_until
          AND u.id NOT IN (SELECT d.person FROM demo_people d)
        GROUP BY 1
    ),
    days AS (
        SELECT g::pg_catalog.date AS day
        FROM pg_catalog.generate_series(
            first_day::pg_catalog.timestamp, v_last::pg_catalog.timestamp,
            '1 day'::pg_catalog.interval) g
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
-- Two values never leave as they are:
--   * `emergency` (the chatbot's reply to a question that matched its emergency rules) is
--     counted under `chat`, so the word is never returned or stored: with two or three
--     families, "one emergency answer that day" would be a health event of a known
--     family. THIS DOES NOT HIDE THE NUMBER: an emergency reply uses no LLM, and #382
--     stores the LLM calls per day, so "chat answers minus LLM calls" of a day is its
--     "emergency answers, or answers given when every provider failed". No folding can
--     hide that; it only keeps the label out (docs/PROJECT_METRICS.md, question in #402);
--   * a step that hasn't the shape of a short label is counted under `other`, so no text
--     comes out of this function.
CREATE FUNCTION metrics_counts.chat_answers(
        first_day pg_catalog.date, last_day pg_catalog.date)
    RETURNS TABLE (day pg_catalog.date, step pg_catalog.text, answers pg_catalog.int8)
    LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp
    AS $function$
#variable_conflict use_column
DECLARE
    v_yesterday pg_catalog.date :=
        (pg_catalog.now() AT TIME ZONE 'UTC')::pg_catalog.date - 1;
    v_since pg_catalog.timestamptz;
    v_until pg_catalog.timestamptz;
BEGIN
    IF first_day IS NULL OR last_day IS NULL
       OR NOT pg_catalog.isfinite(first_day) OR NOT pg_catalog.isfinite(last_day)
       OR last_day - first_day >= 100 THEN
        RAISE EXCEPTION 'metrics_counts: asked for more than 100 days, or for a date that is not a day'
            USING ERRCODE = 'invalid_parameter_value';
    END IF;
    v_since := (first_day::pg_catalog.timestamp AT TIME ZONE 'UTC');
    v_until := ((LEAST(last_day, v_yesterday) + 1)::pg_catalog.timestamp AT TIME ZONE 'UTC');
    IF pg_catalog.row_security_active('public.llm_calls') OR pg_catalog.row_security_active('public.babies') THEN
        RAISE EXCEPTION 'metrics_counts: row level security hides the app tables from the owner of this function';
    END IF;
    RETURN QUERY
    SELECT (c.created_at AT TIME ZONE 'UTC')::pg_catalog.date,
           CASE WHEN c.step = 'emergency' THEN 'chat'::pg_catalog.text
                WHEN c.step ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND c.step !~ '[0-9]{8}'
                    THEN c.step::pg_catalog.text
                ELSE 'other' END,
           count(*)
    FROM public.llm_calls c LEFT JOIN public.babies b ON b.id = c.baby_id
    WHERE c.created_at >= v_since AND c.created_at < v_until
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
