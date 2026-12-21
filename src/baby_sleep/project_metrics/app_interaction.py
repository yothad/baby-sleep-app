"""How the app is used, counted in the app's own databases (#383, "4. User interaction").

Per UTC day and environment (definitions: ``docs/PROJECT_METRICS.md``, "User interaction"):

- **new sign-ups, active people (that day and in the 7 days ending that day), sleeps
  logged, comments written, chat questions and the people who asked them**
  (``metrics.interaction_daily``, one row per day);
- **chat answers by step** (``metrics.chat_answers``, one row per day and step).

**Only counts can leave an app database, and the database enforces it.** The counting is
done by functions that Yotam creates in each app database, in a schema of their own
(``metrics_counts``, SQL in ``reader_counts.sql``). They run with their owner's rights and
return one line of counts per finished UTC day (never today's, so that asking again and
again can't show when each event happened). The collector's read-only login (``metrics_reader``,
``app_usage.AppDatabase``) may call them and has **no right on the tables they read**:
it can't read a user, a baby, a sleep row, a comment or a chat message, whatever SQL it
is given. User and baby ids exist only inside the functions.

The counting rules therefore live in ``reader_counts.sql``, not here. This module calls
the functions with two dates, checks they are the version it expects (``COUNTS_VERSION``),
and turns what they return into rows. A database whose functions are missing, older or
newer makes its sources fail with a sentence that says what to run; nothing is guessed.

**Deleted accounts.** The counts are recomputed from the rows that exist at each run.
When a person deletes their account, the rows they wrote that stay (``SET NULL`` on the
user link) still count as interactions but no longer as an active person; rows deleted
with them drop out of every recomputed day. Days older than the recompute window keep
the number stored at the time: a count, with nothing that says whose it was.
"""

from collections import Counter
from datetime import date
from typing import Any

import psycopg
from pydantic import BaseModel, ConfigDict, NonNegativeInt, PositiveInt, model_validator
from sqlalchemy import TextClause, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from baby_sleep.project_metrics.agent_tokens import label
from baby_sleep.project_metrics.app_usage import AppDatabase, Environment
from baby_sleep.project_metrics.collector import SourceError

# The schema Yotam's SQL creates in each app database, and the version of its functions
# this code expects: the number ``metrics_counts.version()`` returns in
# ``reader_counts.sql``. Raise both together whenever a function's rules or columns change.
COUNTS_SCHEMA = "metrics_counts"
COUNTS_VERSION = 1

# What to run when a database's functions aren't the ones this code expects.
_HOW_TO_FIX = "run the SQL of `baby-sleep metrics-reader-sql {environment} --add` in that project"

# The three functions, as ``to_regprocedure`` names them.
_FUNCTIONS = ("version()", "interaction_daily(date, date)", "chat_answers(date, date)")
# Asked in this order, so that no step can fail with a database message of its own:
# asking about a function in a schema this login may not use, or about a function that
# isn't there, is an error in Postgres rather than "no".
_SCHEMA_SQL = text(
    f"""
    SELECT to_regnamespace('{COUNTS_SCHEMA}') IS NOT NULL AS found,
           COALESCE(has_schema_privilege(
               current_user, to_regnamespace('{COUNTS_SCHEMA}')::oid, 'USAGE'), false) AS open
    """
)
_FUNCTIONS_SQL = text(
    # ``to_regprocedure`` gives NULL for a function that doesn't exist, and
    # ``has_function_privilege`` NULL for that NULL.
    f"""
    SELECT bool_and(f.id IS NOT NULL) AS found,
           COALESCE(bool_and(has_function_privilege(current_user, f.id, 'EXECUTE')), false)
               AS allowed
    FROM (SELECT to_regprocedure('{COUNTS_SCHEMA}.' || name)::oid AS id
          FROM unnest(CAST(:names AS text[])) AS name) AS f
    """  # noqa: S608
)
INTERACTION_SQL = text(
    f"SELECT * FROM {COUNTS_SCHEMA}.interaction_daily("  # noqa: S608
    "CAST(:first_day AS date), CAST(:last_day AS date))"
)
CHAT_ANSWERS_SQL = text(
    f"SELECT * FROM {COUNTS_SCHEMA}.chat_answers("  # noqa: S608
    "CAST(:first_day AS date), CAST(:last_day AS date))"
)


class CountingFunctionsError(SourceError):
    """The app database's counting functions are missing, closed to us or another version."""


def require_counting_functions(db: Session, environment: Environment) -> None:
    """Fail, in our own words, unless ``db`` has the counting functions this code expects.

    Three cases, each a short message that is safe for the public log: the schema or
    one of the three functions isn't there (Yotam hasn't run the SQL in that project
    yet), this login may not use the schema or call one of them, or they are another
    version than ``COUNTS_VERSION`` (a definition changed in the repository and the SQL
    wasn't run again, or the other way round).
    """
    fix = _HOW_TO_FIX.format(environment=environment)
    missing = CountingFunctionsError(f"the counting functions are missing: {fix}")
    closed = CountingFunctionsError(f"this login may not call the counting functions: {fix}")
    schema = db.execute(_SCHEMA_SQL).one()
    if not schema.found:
        raise missing
    if not schema.open:
        raise closed
    functions = db.execute(_FUNCTIONS_SQL, {"names": list(_FUNCTIONS)}).one()
    if not functions.found:
        raise missing
    if not functions.allowed:
        raise closed
    version = db.execute(text(f"SELECT {COUNTS_SCHEMA}.version()")).scalar()
    if version != COUNTS_VERSION:
        raise CountingFunctionsError(
            f"the counting functions are version {int(version or 0)}, "
            f"the collector expects {COUNTS_VERSION}: {fix}"
        )


def _counts(
    database: AppDatabase, query: TextClause, first_day: date, last_day: date
) -> list[dict[str, Any]]:
    """Call one counting function for the days asked; its lines as dictionaries.

    The dates are bound parameters. A function that refuses to count (its owner can't see
    the app tables' rows through row level security) is reported in our own words: the
    database's message never reaches the log.
    """
    with database.session() as db:
        require_counting_functions(db, database.environment)
        try:
            result = db.execute(query, {"first_day": first_day, "last_day": last_day})
            return [dict(row) for row in result.mappings()]
        except DBAPIError as e:
            if isinstance(e.orig, psycopg.errors.RaiseException):
                raise CountingFunctionsError(
                    "the counting functions refused to count: row level security hides "
                    "the app tables from their owner"
                ) from None
            raise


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

    Every finished day of the window gets a row, zeros included (today, UTC, gets none:
    the functions return finished days only): the database always answers, so a day with
    nothing is a real zero, and the 7-day count needs a point on a day when nobody did
    anything.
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
        """One call of ``metrics_counts.interaction_daily``: a line of counts per day."""
        counts = _counts(self.database, INTERACTION_SQL, first_day, last_day)
        return [InteractionRow(environment=self.database.environment, **row) for row in counts]


# Never stored as its own step: with two or three families, "one emergency answer on this
# day" would be a health event of a known family (security review of #402). Counted as an
# ordinary chat answer, by the function and again here. This keeps the label out, not the
# number: an emergency reply uses no LLM, so a day's chat answers minus its LLM calls
# (``metrics.llm_usage``, #382) is still "emergency answers or all providers failed"
# (docs/PROJECT_METRICS.md, "Chat answers by step").
HIDDEN_STEP = "emergency"
FOLDED_INTO = "chat"


class ChatAnswerRow(_Row):
    """One row of ``metrics.chat_answers``: one day, environment and step."""

    day: date
    environment: Environment
    step: str
    answers: PositiveInt

    @model_validator(mode="after")
    def _never_an_emergency(self) -> "ChatAnswerRow":
        if self.step == HIDDEN_STEP:
            raise ValueError("the emergency step is never stored as its own value")
        return self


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
        """One call of ``metrics_counts.chat_answers``: a count per day and step.

        The function already folds ``emergency`` into ``chat`` and anything that isn't a
        label into ``other``; the label rule is applied here again all the same, so a row
        can't be stored with a step this code wouldn't accept (an older function, say).
        """
        totals: Counter[tuple[date, str]] = Counter()
        for row in _counts(self.database, CHAT_ANSWERS_SQL, first_day, last_day):
            step = label(str(row["step"]))
            if step == HIDDEN_STEP:
                step = FOLDED_INTO
            totals[(row["day"], step)] += int(row["answers"])
        return [
            ChatAnswerRow(day=day, environment=self.database.environment, step=step, answers=n)
            for (day, step), n in sorted(totals.items())
        ]
