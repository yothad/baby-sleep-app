"""How the app is used, counted in the app's own databases (#383, "4. User interaction").

Per UTC day and environment (definitions: ``docs/PROJECT_METRICS.md``, "User interaction"):

- **new sign-ups, active people (that day and in the 7 days ending that day), sleeps
  logged, comments written, chat questions and the people who asked them**
  (``metrics.interaction_daily``, one row per day);
- **chat answers by step** (``metrics.chat_answers``, one row per day and step).

**Only counts leave an app database.** Each number is counted by one SQL query *inside*
the database, as its read-only ``metrics_reader`` login (``app_usage.AppDatabase``): the
query returns one line of counts per day, never a row of a table. User and baby ids are
used only inside the query, to count distinct people and to leave the demo baby out;
none is returned, printed or stored. (The login itself could read those ids row by row;
only this code keeps to counts. See ``docs/PROJECT_METRICS.md``, "How the app databases
are read".)

**Deleted accounts.** The counts are recomputed from the rows that exist at each run.
When a person deletes their account, the rows they wrote that stay (``SET NULL`` on the
user link) still count as interactions but no longer as an active person; rows deleted
with them drop out of every recomputed day. Days older than the recompute window keep
the number stored at the time: a count, with nothing that says whose it was.

Postgres only (``generate_series``, ``FILTER``): production and staging both are, and the
tests run on a local Postgres.
"""

from collections import Counter
from datetime import date, timedelta

from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt, model_validator
from sqlalchemy import text

from baby_sleep.project_metrics.agent_tokens import label
from baby_sleep.project_metrics.app_usage import (
    AppDatabase,
    Environment,
    day_bounds,
    require_visible_rows,
)

# "Active in the last 7 days" counts the people active on a day or on the 6 days before
# it. Part of the definition (and of the column's name, ``active_people_7d``), so it is
# not a tunable value: changing it means a new column and a new entry in the docs.
ACTIVE_WINDOW_DAYS = 7

# The app tables each source reads; each needs its row-level-security policy
# (``require_visible_rows``), or the login would count nothing without any error.
INTERACTION_TABLES = ("users", "babies", "sleep_sessions", "comments", "chat_messages")
CHAT_ANSWER_TABLES = ("llm_calls", "babies")

# One line of counts per UTC day from :first_day to :last_day, days with nothing included.
#   events       every sleep row, comment and chat question, with who created it and
#                whether its baby is the demo baby;
#   demo_people  whoever wrote anything on a demo baby: the demo accounts. (The app marks
#                the demo by ``babies.is_demo`` only; its accounts are told apart by their
#                email, which this login may not read.)
#   counted      the events of the days asked (and the 6 days before, for the 7-day
#                count), demo babies left out; a demo account counts as nobody.
# A day is the UTC calendar day of ``created_at`` (PROJECT_METRICS §1), not the sleep day.
INTERACTION_SQL = text(
    """
    WITH events AS (
        SELECT 'sleep' AS kind, s.created_at, s.created_by_id AS person, b.is_demo
        FROM sleep_sessions s JOIN babies b ON b.id = s.baby_id
        UNION ALL
        SELECT 'comment', c.created_at, c.author_id, b.is_demo
        FROM comments c JOIN babies b ON b.id = c.baby_id
        UNION ALL
        SELECT 'question', m.created_at, m.user_id, b.is_demo
        FROM chat_messages m JOIN babies b ON b.id = m.baby_id
        WHERE m.role = 'user'
    ),
    demo_people AS (
        SELECT DISTINCT person FROM events WHERE is_demo AND person IS NOT NULL
    ),
    counted AS (
        SELECT kind,
               (created_at AT TIME ZONE 'UTC')::date AS day,
               CASE WHEN person IN (SELECT person FROM demo_people) THEN NULL
                    ELSE person END AS person
        FROM events
        WHERE NOT is_demo AND created_at >= :since AND created_at < :until
    ),
    signups AS (
        SELECT (u.created_at AT TIME ZONE 'UTC')::date AS day, count(*) AS people
        FROM users u
        WHERE u.auth_id IS NOT NULL
          AND u.created_at >= :since AND u.created_at < :until
          AND u.id NOT IN (SELECT person FROM demo_people)
        GROUP BY 1
    ),
    days AS (
        SELECT generate_series(
            CAST(:first_day AS date), CAST(:last_day AS date), interval '1 day'
        )::date AS day
    )
    SELECT d.day,
           COALESCE((SELECT s.people FROM signups s WHERE s.day = d.day), 0) AS new_signups,
           count(DISTINCT e.person) FILTER (WHERE e.day = d.day) AS active_people,
           count(DISTINCT e.person) AS active_people_7d,
           count(e.kind) FILTER (WHERE e.day = d.day AND e.kind = 'sleep') AS sleeps_logged,
           count(e.kind) FILTER (WHERE e.day = d.day AND e.kind = 'comment')
               AS comments_written,
           count(e.kind) FILTER (WHERE e.day = d.day AND e.kind = 'question')
               AS chat_questions,
           count(DISTINCT e.person) FILTER (WHERE e.day = d.day AND e.kind = 'question')
               AS chat_askers
    FROM days d
    LEFT JOIN counted e ON e.day BETWEEN d.day - :days_before AND d.day
    GROUP BY d.day
    ORDER BY d.day
    """
)

# Chat answers per UTC day and step. An answer whose baby was deleted since (the link is
# empty) still counts; an answer about a demo baby doesn't.
CHAT_ANSWERS_SQL = text(
    """
    SELECT (c.created_at AT TIME ZONE 'UTC')::date AS day, c.step, count(*) AS answers
    FROM llm_calls c LEFT JOIN babies b ON b.id = c.baby_id
    WHERE c.created_at >= :since AND c.created_at < :until
      AND NOT COALESCE(b.is_demo, false)
    GROUP BY 1, 2
    """
)


class _Row(BaseModel):
    model_config = ConfigDict(frozen=True)


class InteractionRow(_Row):
    """One row of ``metrics.interaction_daily``: one UTC day of one environment. Counts only."""

    day: date
    environment: Environment
    new_signups: NonNegativeInt
    active_people: NonNegativeInt
    active_people_7d: NonNegativeInt
    sleeps_logged: NonNegativeInt
    comments_written: NonNegativeInt
    chat_questions: NonNegativeInt
    chat_askers: NonNegativeInt

    @model_validator(mode="after")
    def _counts_agree(self) -> "InteractionRow":
        """Whoever asked that day was active that day, and so in its 7 days."""
        if not self.chat_askers <= self.active_people <= self.active_people_7d:
            raise ValueError("the counts of people contradict each other")
        return self


class InteractionSource:
    """New sign-ups, active people and interactions of one environment, per UTC day.

    Every day of the window gets a row, zeros included: the database always answers, so
    a day with nothing is a real zero, and the 7-day count needs a point on a day when
    nobody did anything.
    """

    table = "interaction_daily"
    row_model = InteractionRow
    # Always one row per day, so the number says nothing; kept quiet like every source
    # that reads an app database (the workflow's log is public).
    private_count = True

    def __init__(self, database: AppDatabase) -> None:
        self.database = database
        self.name = f"user interaction ({database.environment})"
        self.scope = {"environment": database.environment}

    def rows(self, first_day: date, last_day: date) -> list[InteractionRow]:
        """One query; it returns counts per day, never a row of an app table."""
        days_before = ACTIVE_WINDOW_DAYS - 1
        with self.database.session() as db:
            for table in INTERACTION_TABLES:
                require_visible_rows(db, table)
            counts = db.execute(
                INTERACTION_SQL,
                {
                    "first_day": first_day,
                    "last_day": last_day,
                    "days_before": days_before,
                    # Sign-ups are read from the earlier start too; their extra days
                    # match no day of the window and are dropped by the query.
                    "since": day_bounds(first_day - timedelta(days=days_before))[0],
                    "until": day_bounds(last_day)[1],
                },
            ).mappings()
            return [InteractionRow(environment=self.database.environment, **row) for row in counts]


class ChatAnswerRow(_Row):
    """One row of ``metrics.chat_answers``: one day, environment and step."""

    day: date
    environment: Environment
    step: str
    answers: PositiveInt


class ChatAnswersSource:
    """The chatbot's answers of one environment, per UTC day and step (``llm_calls.step``)."""

    table = "chat_answers"
    row_model = ChatAnswerRow
    private_count = True  # its row count is the number of days and steps with chat use

    def __init__(self, database: AppDatabase) -> None:
        self.database = database
        self.name = f"chat answers ({database.environment})"
        self.scope = {"environment": database.environment}

    def rows(self, first_day: date, last_day: date) -> list[ChatAnswerRow]:
        """Totals per day and step; a step that isn't a label is counted as ``other``."""
        totals: Counter[tuple[date, str]] = Counter()
        with self.database.session() as db:
            for table in CHAT_ANSWER_TABLES:
                require_visible_rows(db, table)
            counts = db.execute(
                CHAT_ANSWERS_SQL,
                {"since": day_bounds(first_day)[0], "until": day_bounds(last_day)[1]},
            )
            for day, step, answers in counts:
                # The step is written by the chatbot's code, but it is text all the same:
                # held to the label rule before it is stored.
                totals[(day, label(step))] += answers
        return [
            ChatAnswerRow(day=day, environment=self.database.environment, step=step, answers=n)
            for (day, step), n in sorted(totals.items())
        ]
