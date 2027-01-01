-- The `metrics` schema: daily counts for the project dashboards in Grafana (#376, #379).
--
-- Applied to the STAGING database only, outside Alembic (PRD 0004, answer 6a): no app
-- model, no migration, nothing in production. The collector (slice 2) applies this file
-- at the start of every run, as the `metrics_collector` login, so it must be safe to run
-- any number of times: everything is "create if missing", nothing is dropped or emptied.
--
-- Rules every table here follows (docs/PROJECT_METRICS.md, checked by
-- tests/test_project_metrics_schema.py):
--   * columns are only the day (`day date`, a UTC calendar day), the environment ('prod'
--     or 'dev'), a short label from a fixed list (varchar of at most 40), or a number;
--   * never an id, an email, a name, any other date or free text;
--   * row level security is on (#443): a new table is followed by its
--     `ALTER TABLE ... ENABLE ROW LEVEL SECURITY`. The collector owns the tables, so it
--     still reads and writes everything; Grafana's read policy is added at the end of
--     each run (grafana_access.py).
-- A later slice adds its tables below, with `CREATE TABLE IF NOT EXISTS`, and raises the
-- schema version.
--
-- Changing a column of a table that is already on staging: `CREATE TABLE IF NOT EXISTS`
-- skips a table that exists, so editing its definition here changes nothing there. Such a
-- change needs its own statement below the table, safe to run any number of times
-- (`ALTER TABLE ... ADD COLUMN IF NOT EXISTS ...`, or an `ALTER` inside a `DO` block that
-- first looks whether it is still needed), and a new schema version.

-- The schema is created only when it is missing. Not `CREATE SCHEMA IF NOT EXISTS`:
-- Postgres checks the right to create a schema before it looks whether one exists, and
-- the collector has no such right (on staging, Yotam's setup creates the schema for it).
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'metrics') THEN
        CREATE SCHEMA metrics;
    END IF;
END
$$;

-- Which version of this file was applied, and on which UTC day (`day`, the only name a
-- date column may have here). It is also the "it works" dashboard's number: Grafana shows
-- the highest version, read through its own login.
CREATE TABLE IF NOT EXISTS metrics.schema_version (
    version smallint PRIMARY KEY CHECK (version > 0),
    day date NOT NULL DEFAULT (now() AT TIME ZONE 'utc')::date
);

-- Version 1: this file's first form (#379). A later slice adds a line for its version.
INSERT INTO metrics.schema_version (version) VALUES (1) ON CONFLICT (version) DO NOTHING;

-- Version 2 (#380): code changes, the "2. Code changes" dashboard. One row per UTC day
-- on which PRs merged into `dev`, per kind and per "from a PRD" (docs/PROJECT_METRICS.md,
-- "Code changes"). Numbers about the repository, so no `environment` column. Only counts:
-- no PR number, title or text. A label column holds only the values its CHECK allows.
CREATE TABLE IF NOT EXISTS metrics.code_changes (
    day date NOT NULL,
    kind varchar(10) NOT NULL CHECK (kind IN ('bug', 'feature', 'chore', 'analysis')),
    from_prd varchar(3) NOT NULL CHECK (from_prd IN ('yes', 'no')),
    -- PRs merged that day
    prs integer NOT NULL CHECK (prs > 0),
    -- the sum of their review rounds, and how many of them had at least one (the
    -- average leaves out PRs never reviewed)
    review_rounds integer NOT NULL CHECK (review_rounds >= 0),
    reviewed_prs integer NOT NULL CHECK (reviewed_prs BETWEEN 0 AND prs),
    -- the same two for QA rounds
    qa_rounds integer NOT NULL CHECK (qa_rounds >= 0),
    qa_prs integer NOT NULL CHECK (qa_prs BETWEEN 0 AND prs),
    PRIMARY KEY (day, kind, from_prd)
);
INSERT INTO metrics.schema_version (version) VALUES (2) ON CONFLICT (version) DO NOTHING;

-- Version 3 (#381): agent tokens, the "1. Agent tokens" dashboard. One row per UTC day on
-- which a Claude Code session or nightly cycle started, per session kind, agent role and
-- model (docs/PROJECT_METRICS.md, "Agent tokens"). Numbers about the repository's agents,
-- so no `environment` column. Only counts: no session id, no prompt or transcript text.
-- Roles and models aren't a fixed list (a new agent or model appears by itself), so their
-- CHECK holds them to the shape of a label: letters, digits and a few joining characters,
-- never a space, "@", a line break or 8 digits in a row (an id, a phone number).
CREATE TABLE IF NOT EXISTS metrics.agent_tokens (
    day date NOT NULL,
    session_kind varchar(12) NOT NULL CHECK (session_kind IN ('nightly', 'interactive')),
    role varchar(40) NOT NULL
        CHECK (role ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND role !~ '[0-9]{8}'),
    model varchar(40) NOT NULL
        CHECK (model ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND model !~ '[0-9]{8}'),
    -- API messages, and their tokens by kind; thinking is part of output
    messages bigint NOT NULL CHECK (messages >= 0),
    input_tokens bigint NOT NULL CHECK (input_tokens >= 0),
    cache_read_tokens bigint NOT NULL CHECK (cache_read_tokens >= 0),
    cache_write_tokens bigint NOT NULL CHECK (cache_write_tokens >= 0),
    output_tokens bigint NOT NULL CHECK (output_tokens >= 0),
    thinking_tokens bigint NOT NULL CHECK (thinking_tokens >= 0),
    -- input + cache read + cache write + output
    total_tokens bigint NOT NULL
        CHECK (total_tokens = input_tokens + cache_read_tokens + cache_write_tokens + output_tokens),
    -- what the tokens would cost at list price, in US dollars: not what is paid
    list_cost_usd numeric(16, 6) NOT NULL CHECK (list_cost_usd >= 0),
    PRIMARY KEY (day, session_kind, role, model)
);
INSERT INTO metrics.schema_version (version) VALUES (3) ON CONFLICT (version) DO NOTHING;

-- Version 4 (#382): free-tier use, the "3. Usage by service" dashboard
-- (docs/PROJECT_METRICS.md, "Usage by service"). Five tables of counts per UTC day. Models,
-- providers and workflows aren't a fixed list, so their CHECK holds them to the shape of a
-- label, as for `agent_tokens`.

-- LLM calls (answers of the chatbot that used an LLM) and their tokens, per environment,
-- provider and model. Read from each app database's `llm_calls` as totals per day.
CREATE TABLE IF NOT EXISTS metrics.llm_usage (
    day date NOT NULL,
    environment varchar(4) NOT NULL CHECK (environment IN ('prod', 'dev')),
    provider varchar(40) NOT NULL
        CHECK (provider ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND provider !~ '[0-9]{8}'),
    model varchar(40) NOT NULL
        CHECK (model ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND model !~ '[0-9]{8}'),
    calls bigint NOT NULL CHECK (calls > 0),
    input_tokens bigint NOT NULL CHECK (input_tokens >= 0),
    output_tokens bigint NOT NULL CHECK (output_tokens >= 0),
    PRIMARY KEY (day, environment, provider, model)
);

-- Requests an LLM provider refused with HTTP 429, per provider. Collected for `dev` only:
-- they can be counted only from a free-text column, which production's login can't read.
CREATE TABLE IF NOT EXISTS metrics.llm_rate_limits (
    day date NOT NULL,
    environment varchar(4) NOT NULL CHECK (environment IN ('prod', 'dev')),
    provider varchar(40) NOT NULL
        CHECK (provider ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND provider !~ '[0-9]{8}'),
    refusals bigint NOT NULL CHECK (refusals > 0),
    PRIMARY KEY (day, environment, provider)
);

-- The size of each app database at the time of the run: one value per day, so the
-- history starts with the first run and a day without a run has no row.
CREATE TABLE IF NOT EXISTS metrics.database_size (
    day date NOT NULL,
    environment varchar(4) NOT NULL CHECK (environment IN ('prod', 'dev')),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    PRIMARY KEY (day, environment)
);

-- GitHub Actions: finished runs per workflow (its file, such as `ci.yml`) on the day they
-- were created, and their run time in minutes. About the repository: no `environment`.
CREATE TABLE IF NOT EXISTS metrics.actions_minutes (
    day date NOT NULL,
    workflow varchar(40) NOT NULL
        CHECK (workflow ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND workflow !~ '[0-9]{8}'),
    runs integer NOT NULL CHECK (runs > 0),
    minutes numeric(12, 2) NOT NULL CHECK (minutes >= 0),
    PRIMARY KEY (day, workflow)
);

-- Render, per service (`baby-sleep` is prod, `baby-sleep-staging` is dev): bandwidth in
-- megabytes and running hours (a sleeping service runs none). Two tables, because the
-- two are read from Render apart and one may be readable when the other isn't.
CREATE TABLE IF NOT EXISTS metrics.render_bandwidth (
    day date NOT NULL,
    environment varchar(4) NOT NULL CHECK (environment IN ('prod', 'dev')),
    megabytes numeric(14, 3) NOT NULL CHECK (megabytes >= 0),
    PRIMARY KEY (day, environment)
);
CREATE TABLE IF NOT EXISTS metrics.render_hours (
    day date NOT NULL,
    environment varchar(4) NOT NULL CHECK (environment IN ('prod', 'dev')),
    -- a little above 24: during a deploy two instances may run at once, and both count
    hours numeric(6, 2) NOT NULL CHECK (hours >= 0 AND hours <= 25),
    PRIMARY KEY (day, environment)
);
INSERT INTO metrics.schema_version (version) VALUES (4) ON CONFLICT (version) DO NOTHING;

-- Version 5 (#383): how the app is used, the "4. User interaction" dashboard
-- (docs/PROJECT_METRICS.md, "User interaction"). Counted inside each app database; only
-- these counts leave it, for finished UTC days only. No id of a user or a baby, no time
-- of day, no text.

-- One row per UTC day and environment, days with nothing included (all zeros). A count
-- of people is named for what it counts, never "users" (the privacy test).
CREATE TABLE IF NOT EXISTS metrics.interaction_daily (
    day date NOT NULL,
    environment varchar(4) NOT NULL CHECK (environment IN ('prod', 'dev')),
    -- accounts created that day that have signed in
    new_signups integer NOT NULL CHECK (new_signups >= 0),
    -- distinct people who logged a sleep, wrote a comment or asked the chatbot that day,
    -- and in the 7 UTC days ending that day
    active_people integer NOT NULL CHECK (active_people >= 0),
    active_people_7d integer NOT NULL CHECK (active_people_7d >= active_people),
    -- interactions created that day, by kind
    sleeps_logged integer NOT NULL CHECK (sleeps_logged >= 0),
    comments_written integer NOT NULL CHECK (comments_written >= 0),
    chat_questions integer NOT NULL CHECK (chat_questions >= 0),
    -- distinct people who asked the chatbot that day
    chat_askers integer NOT NULL CHECK (chat_askers BETWEEN 0 AND active_people),
    PRIMARY KEY (day, environment)
);

-- The chatbot's answers per day, environment and step (`llm_calls.step`). The steps
-- aren't a fixed list (the chatbot's code names them), so the CHECK holds them to the
-- shape of a label, as for models.
CREATE TABLE IF NOT EXISTS metrics.chat_answers (
    day date NOT NULL,
    environment varchar(4) NOT NULL CHECK (environment IN ('prod', 'dev')),
    step varchar(40) NOT NULL
        CHECK (step ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND step !~ '[0-9]{8}'),
    answers bigint NOT NULL CHECK (answers > 0),
    PRIMARY KEY (day, environment, step)
);
INSERT INTO metrics.schema_version (version) VALUES (5) ON CONFLICT (version) DO NOTHING;

-- Version 6 (#497): how much of the Claude plan's weekly and 5-hour limits is used, on the
-- "1. Agent tokens" dashboard (docs/PROJECT_METRICS.md, "Plan limits"). One row per day, the
-- same day as the usage record the reading came with. About the plan: no `environment` column.
-- When it was read and when it resets are numbers counted from `day`, because a table here
-- holds no time or date but `day`.
CREATE TABLE IF NOT EXISTS metrics.plan_limits (
    day date PRIMARY KEY,
    -- the weekly limit at the day's last reading, in percent (150 means 150 or more)
    weekly_used_pct numeric(4, 1) CHECK (weekly_used_pct BETWEEN 0 AND 150),
    -- when that was: whole hours from 00:00 UTC of `day`
    weekly_read_hour smallint CHECK (weekly_read_hour BETWEEN -3 AND 72),
    -- the date (in Israel) that week resets: days after `day`
    weekly_reset_days smallint CHECK (weekly_reset_days BETWEEN 0 AND 11),
    -- the highest reading of the 5-hour limit in the day, without its time
    five_hour_max_pct numeric(4, 1) CHECK (five_hour_max_pct BETWEEN 0 AND 150)
);
-- The collector owns the table, so it still reads and writes everything; the policy that lets
-- Grafana's login read it is added at the end of the same run (grafana_access.py).
ALTER TABLE metrics.plan_limits ENABLE ROW LEVEL SECURITY;
INSERT INTO metrics.schema_version (version) VALUES (6) ON CONFLICT (version) DO NOTHING;

-- Version 7 (#510): tokens per task, on the "1. Agent tokens" dashboard
-- (docs/PROJECT_METRICS.md, "Tokens per task"). One row per day, session kind, number, role
-- and model, from the same usage records as `agent_tokens`. About the repository: no
-- `environment` column. The numbers are those of public GitHub issues and PRs; no title.
CREATE TABLE IF NOT EXISTS metrics.task_tokens (
    day date NOT NULL,
    session_kind varchar(12) NOT NULL CHECK (session_kind IN ('nightly', 'interactive')),
    -- the issue or PR in the agent's label; 0 when it names none, or several
    github_number integer NOT NULL CHECK (github_number >= 0),
    -- the issue that was worked on: the same number, or the issue the PR closes
    task_number integer CHECK (task_number > 0),
    -- the kind of task, or why the tokens belong to none
    task_kind varchar(16) NOT NULL CHECK (task_kind IN (
        'feature', 'bug', 'chore', 'analysis',
        'no-single-task', 'not-linked', 'main-session', 'agent-not-known')),
    role varchar(40) NOT NULL
        CHECK (role ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND role !~ '[0-9]{8}'),
    model varchar(40) NOT NULL
        CHECK (model ~ '^[A-Za-z0-9][A-Za-z0-9._:/+-]*$' AND model !~ '[0-9]{8}'),
    -- input + cache read + cache write; output isn't known per agent
    sent_tokens bigint NOT NULL CHECK (sent_tokens > 0),
    PRIMARY KEY (day, session_kind, github_number, task_kind, role, model),
    CHECK ((task_number IS NOT NULL) = (task_kind IN ('feature', 'bug', 'chore', 'analysis')))
);
-- As for `plan_limits`: the collector owns it, and Grafana's policy is added in the same run.
ALTER TABLE metrics.task_tokens ENABLE ROW LEVEL SECURITY;
INSERT INTO metrics.schema_version (version) VALUES (7) ON CONFLICT (version) DO NOTHING;

-- Version 8 (#443): row level security on for every table, the older ones too. Supabase's
-- security advisor flags a table that has a policy (Grafana's) with row level security
-- off, and with it on, a right given by mistake to another login still shows it no row.
-- Switching it on again is a no-op, so this is safe on every run, and on a table that
-- already has it (plan_limits, task_tokens, and tables switched on by hand).
ALTER TABLE metrics.schema_version ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.code_changes ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.agent_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.llm_usage ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.llm_rate_limits ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.database_size ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.actions_minutes ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.render_bandwidth ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.render_hours ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.interaction_daily ENABLE ROW LEVEL SECURITY;
ALTER TABLE metrics.chat_answers ENABLE ROW LEVEL SECURITY;
INSERT INTO metrics.schema_version (version) VALUES (8) ON CONFLICT (version) DO NOTHING;
