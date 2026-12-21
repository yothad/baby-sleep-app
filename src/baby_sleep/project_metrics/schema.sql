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
--   * never an id, an email, a name, any other date or free text.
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
