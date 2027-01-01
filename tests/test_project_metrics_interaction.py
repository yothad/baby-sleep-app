"""User interaction: the collector's counts of how the app is used (#383, PRD 0004).

Everything runs on a local throwaway Postgres (``TEST_DATABASE_URL``) with a synthetic
database of known people and events: never a real database, never a real family. Without
``TEST_DATABASE_URL`` the database tests are skipped; the checks of the SQL files, the
command and the dashboard file still run.

The counting is done by functions in the app database (``reader_counts.sql``), so every
counting test goes the whole way: the app tables have row level security on, as on
Supabase (``app_tables`` in ``tests/metrics_db.py``); the functions and the read-only
logins are made from the PR's own SQL by a login that owns the tables and isn't a
superuser, as Supabase's ``postgres`` (``readers``); and the counts are asked as the
read-only login.
"""

# S608: the SQL here is built from the test's own constants, never from outside input.
# ruff: noqa: S608

import json
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from baby_sleep import cli, tuning
from baby_sleep.models import (
    Baby,
    BabyMember,
    ChatMessage,
    Comment,
    LLMCall,
    Role,
    SleepSession,
    SleepSource,
    User,
)
from baby_sleep.project_metrics.app_interaction import (
    COUNTS_SCHEMA,
    COUNTS_VERSION,
    ChatAnswerRow,
    ChatAnswersSource,
    InteractionRow,
    InteractionSource,
)
from baby_sleep.project_metrics.app_usage import AppDatabase, LlmUsageSource, RateLimitSource
from baby_sleep.project_metrics.collector import Collector, MetricsSource
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR
from baby_sleep.project_metrics.logins import (
    READER_ADD_SQL,
    READER_CHECK_MARKER,
    READER_COUNTS_MARKER,
    READER_COUNTS_SQL,
    READER_REMOVE_SQL,
    READER_ROLE,
    READER_SQL,
    reader_add_sql,
    reader_setup_sql,
    scram_sha256_verifier,
)
from baby_sleep.project_metrics.schema import (
    METRICS_SCHEMA,
    environment_problems,
    label_value_problems,
    metrics_columns,
    privacy_problems,
)
from tests.metrics_db import (
    Readers,
    drop_readers,
    libpq_url,
    needs_postgres,
    reader_names,
    role_exists,
    share_counting_functions,
)

# A fixed day in the past. The counting functions return finished UTC days only, so with
# this "today" every day of these tests is finished and comes out; the test of the
# unfinished day (``test_only_finished_days_come_out_whatever_is_asked``) uses the clock.
TODAY = date(2026, 12, 20)
WINDOW = tuning.METRICS_RECOMPUTE_DAYS
INTERACTION_METRICS = ("interaction_daily", "chat_answers")
COUNTING_FUNCTIONS = ("chat_answers", "interaction_daily", "version")
# The counts of one day, in the table's order after day and environment:
# new sign-ups, active, active in 7 days, sleeps, comments, questions, people who asked.
NOTHING = (0, 0, 0, 0, 0, 0, 0)
FIX = "run the SQL of `baby-sleep metrics-reader-sql {} --add` in that project"


def at(day: date, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def days_ago(n: int) -> date:
    return TODAY - timedelta(days=n)


class World:
    """Adds synthetic people, babies and events to the app's tables, and asks the counts
    of them as the staging read-only login."""

    def __init__(self, db: Session, database: AppDatabase) -> None:
        self.db = db
        self.database = database

    def person(self, created: date, signed_in: bool = True) -> User:
        tag = uuid.uuid4().hex[:10]
        user = User(
            email=f"synthetic-{tag}@example.test",
            display_name=f"Synthetic {tag}",
            auth_id=uuid.uuid4() if signed_in else None,
            created_at=at(created),
        )
        self.db.add(user)
        self.db.flush()
        return user

    def baby(self, demo: bool = False) -> Baby:
        baby = Baby(name="Demo Baby" if demo else "Test Baby", is_demo=demo)
        self.db.add(baby)
        self.db.flush()
        return baby

    def member(self, baby: Baby, person: User, role: Role = Role.PARENT) -> None:
        self.db.add(BabyMember(baby_id=baby.id, user_id=person.id, role=role))

    def sleep(self, baby: Baby, person: User | None, when: datetime) -> SleepSession:
        sleep = SleepSession(
            baby_id=baby.id,
            # A sleep typed in later: it started the evening before it was logged.
            start_at=when - timedelta(hours=14),
            end_at=when - timedelta(hours=13),
            source=SleepSource.MANUAL,
            created_by_id=person.id if person else None,
            created_at=when,
        )
        self.db.add(sleep)
        self.db.flush()
        return sleep

    def comment(self, baby: Baby, person: User, when: datetime) -> None:
        self.db.add(Comment(baby_id=baby.id, author_id=person.id, body="text", created_at=when))

    def question(self, baby: Baby, person: User, when: datetime, step: str = "chat") -> None:
        """A chat question with its answer, as the chatbot writes them."""
        for role, moment in (("user", when), ("assistant", when + timedelta(milliseconds=1))):
            self.db.add(
                ChatMessage(
                    baby_id=baby.id, user_id=person.id, role=role, content="text", created_at=moment
                )
            )
        self.answer(baby, when, step, person)

    def answer(
        self, baby: Baby | None, when: datetime, step: str, person: User | None = None
    ) -> None:
        self.db.add(
            LLMCall(
                created_at=when,
                step=step,
                language="en",
                baby_id=baby.id if baby else None,
                user_id=person.id if person else None,
            )
        )

    def counts(self, day: date) -> tuple[int, ...]:
        """The seven counts of one day, asked for that day only."""
        self.db.commit()
        (row,) = InteractionSource(self.database).rows(day, day)
        return tuple(row.model_dump().values())[2:]

    def answers(self, first: date, last: date) -> list[tuple[date, str, int]]:
        self.db.commit()
        rows = ChatAnswersSource(self.database).rows(first, last)
        return [(r.day, r.step, r.answers) for r in rows]


@pytest.fixture
def world(app_tables: sessionmaker[Session], readers: Readers) -> Iterator[World]:
    with app_tables() as db:
        yield World(db, readers.database("dev"))


def table(conn: psycopg.Connection, name: str) -> list[tuple[Any, ...]]:
    return conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.{name} ORDER BY 1, 2, 3").fetchall()


def sources(database: AppDatabase) -> list[MetricsSource]:
    return [InteractionSource(database), ChatAnswersSource(database)]


# ---------- the counting rules ----------


@needs_postgres
def test_new_signups_count_only_accounts_that_signed_in_and_follow_a_later_sign_in(
    world: World,
) -> None:
    """Done when: one account created and signed in on day 1, one created on day 1 that
    never signed in, and one that signs in before a later run."""
    day1, day2 = days_ago(5), days_ago(4)
    world.person(day1)
    never = world.person(day1, signed_in=False)
    later = world.person(day2, signed_in=False)
    assert (world.counts(day1)[0], world.counts(day2)[0]) == (1, 0)

    later.auth_id = uuid.uuid4()  # signs in a few days after the account was made
    # It appears on the day the account was created, at the next run.
    assert (world.counts(day1)[0], world.counts(day2)[0]) == (1, 1)
    assert never.auth_id is None


@needs_postgres
def test_three_sleeps_and_two_questions_are_one_active_person(world: World) -> None:
    day = days_ago(3)
    busy, baby = world.person(days_ago(20)), world.baby()
    world.person(days_ago(20))  # only has an account: not active
    for hour in (7, 13, 19):
        world.sleep(baby, busy, at(day, hour))
    world.question(baby, busy, at(day, 20))
    world.question(baby, busy, at(day, 21))
    #                           new, active, 7d, sleeps, comments, questions, askers
    assert world.counts(day) == (0, 1, 1, 3, 0, 2, 1)


@needs_postgres
def test_two_people_and_every_kind_of_interaction(world: World) -> None:
    day = days_ago(3)
    parent, consultant, baby = world.person(day), world.person(days_ago(9)), world.baby()
    world.member(baby, parent)
    world.member(baby, consultant, Role.CONSULTANT)
    sleep = world.sleep(baby, parent, at(day, 8))
    world.comment(baby, consultant, at(day, 9))
    world.comment(baby, consultant, at(day, 10))
    world.question(baby, parent, at(day, 11))
    assert world.counts(day) == (1, 2, 2, 1, 2, 1, 1)
    # Ending the sleep later isn't an interaction: only creating a row is counted.
    sleep.end_at = at(days_ago(2), 6)
    sleep.ended_by_id = consultant.id
    assert world.counts(days_ago(2)) == (0, 0, 2, 0, 0, 0, 0)


@needs_postgres
def test_the_seven_day_count_holds_a_person_for_seven_days(world: World) -> None:
    """Active on day 1 only: counted on days 1 to 7, not on day 8."""
    day1 = days_ago(20)
    world.sleep(world.baby(), world.person(days_ago(30)), at(day1))
    world.db.commit()
    rows = InteractionSource(world.database).rows(
        day1 - timedelta(days=1), day1 + timedelta(days=8)
    )
    assert [(r.active_people, r.active_people_7d) for r in rows] == [
        (0, 0),  # the day before
        (1, 1),  # day 1
        *[(0, 1)] * 6,  # days 2 to 7
        (0, 0),  # day 8
        (0, 0),
    ]
    # The same when a run starts in the middle of those days: the 6 days before the
    # first day asked are read too.
    assert world.counts(day1 + timedelta(days=6))[2] == 1
    assert world.counts(day1 + timedelta(days=7))[2] == 0


@needs_postgres
def test_the_seven_day_count_counts_a_person_once(world: World) -> None:
    baby, one, other = world.baby(), world.person(days_ago(30)), world.person(days_ago(30))
    for n in (9, 8, 7):
        world.sleep(baby, one, at(days_ago(n)))
    world.comment(baby, other, at(days_ago(8)))
    assert [world.counts(days_ago(n))[1:3] for n in (9, 8, 7, 6)] == [
        (1, 1),
        (2, 2),
        (1, 2),
        (0, 2),
    ]


@needs_postgres
def test_a_day_is_the_utc_day_not_the_sleep_day(world: World) -> None:
    """23:59 UTC and 00:01 UTC are different days (the 07:00 sleep day would join them)."""
    baby, person = world.baby(), world.person(days_ago(30))
    world.sleep(baby, person, at(days_ago(6), 23, 59))
    world.sleep(baby, person, at(days_ago(5), 0, 1))
    world.question(baby, person, at(days_ago(6), 23, 59))
    world.question(baby, person, at(days_ago(5), 0, 1), step="fallback")
    assert world.counts(days_ago(6)) == (0, 1, 1, 1, 0, 1, 1)
    assert world.counts(days_ago(5)) == (0, 1, 1, 1, 0, 1, 1)
    assert world.answers(days_ago(6), days_ago(5)) == [
        (days_ago(6), "chat", 1),
        (days_ago(5), "fallback", 1),
    ]


@needs_postgres
def test_a_demo_baby_and_its_accounts_are_counted_like_any_other(world: World) -> None:
    """Yotam's answer on #402 (21 Dec 2026), which departs from issue #383's point 5:
    people testing on staging do real things with the demo, and he wants them counted.

    Given a demo baby with its two accounts and a family next to it, when the demo parent
    logs a sleep, writes a comment and asks the chatbot, then all of it counts: both demo
    accounts are new sign-ups, the demo parent is an active person and a person who
    asked, and its sleep, comment, question and chat answer are in the numbers."""
    day = days_ago(2)
    demo_baby, baby = world.baby(demo=True), world.baby()
    demo_parent, demo_consultant, parent = (world.person(day) for _ in range(3))
    world.member(demo_baby, demo_parent)
    world.member(demo_baby, demo_consultant, Role.CONSULTANT)  # never writes anything
    world.member(baby, parent)
    world.sleep(baby, parent, at(day, 11))
    assert world.counts(day) == (3, 1, 1, 1, 0, 0, 0)  # the family alone is active so far
    world.sleep(demo_baby, demo_parent, at(day, 8))
    world.comment(demo_baby, demo_parent, at(day, 9))
    world.question(demo_baby, demo_parent, at(day, 10))
    #                          new, active, 7d, sleeps, comments, questions, askers
    assert world.counts(day) == (3, 2, 2, 2, 1, 1, 1)
    assert world.answers(day, day) == [(day, "chat", 1)]


@needs_postgres
def test_an_event_of_a_deleted_account_is_an_interaction_but_not_an_active_person(
    world: World,
) -> None:
    """What deleting a user does today: every link to it is set to empty, the rows stay
    (chat questions too: ``chat_messages.user_id`` is ``ON DELETE SET NULL``)."""
    day = days_ago(2)
    leaver, stayer, baby = world.person(day), world.person(days_ago(30)), world.baby()
    world.sleep(baby, leaver, at(day, 8))
    world.comment(baby, leaver, at(day, 9))
    world.question(baby, leaver, at(day, 10))
    world.sleep(baby, stayer, at(day, 11))
    assert world.counts(day) == (1, 2, 2, 2, 1, 1, 1)
    world.db.execute(delete(User).where(User.id == leaver.id))  # the links become empty
    # Still 2 sleeps, 1 comment and 1 question; one person fewer, and nobody "asked".
    assert world.counts(day) == (0, 1, 1, 2, 1, 1, 0)
    assert world.answers(day, day) == [(day, "chat", 1)]


@needs_postgres
def test_an_empty_database_gives_zeros_not_an_error(
    world: World, admin: psycopg.Connection
) -> None:
    rows = InteractionSource(world.database).rows(days_ago(WINDOW - 1), TODAY)
    assert len(rows) == WINDOW
    assert {tuple(r.model_dump().values())[2:] for r in rows} == {NOTHING}
    assert world.answers(days_ago(WINDOW - 1), TODAY) == []
    assert all(r.ok for r in Collector(admin, sources(world.database)).run(TODAY))
    assert len(table(admin, "interaction_daily")) == WINDOW
    assert table(admin, "chat_answers") == []


@needs_postgres
def test_chat_answers_per_day_and_step(world: World) -> None:
    day, baby, person = days_ago(1), world.baby(), world.person(days_ago(30))
    world.question(baby, person, at(day, 8))
    world.question(baby, person, at(day, 9))
    world.question(baby, person, at(day, 10), step="fallback")
    world.answer(None, at(day, 11), "faq")  # its baby was deleted since: still an answer
    world.answer(baby, at(day, 12), "not a label!")
    world.answer(baby, at(day, 13), "a@example.test")
    assert world.answers(days_ago(3), TODAY) == [
        (day, "chat", 2),
        (day, "fallback", 1),
        (day, "faq", 1),
        (day, "other", 2),  # text that isn't a label never leaves the database
    ]


@needs_postgres
def test_the_value_emergency_is_never_returned_or_stored(
    world: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Given a chat question that matched the emergency rules, when the counts are asked
    and stored (for production and for staging), then it is one more ``chat`` answer: no
    value ``emergency`` leaves the app database or is stored."""
    day, baby, person = days_ago(1), world.baby(), world.person(days_ago(30))
    world.question(baby, person, at(day, 8))
    world.question(baby, person, at(day, 9), step="emergency")
    assert world.answers(day, day) == [(day, "chat", 2)]
    assert world.counts(day)[5] == 2  # still two questions asked
    for environment in ("prod", "dev"):
        with readers.connect(readers.role(environment)) as conn:  # the function itself
            raw = conn.execute(
                f"SELECT step, answers FROM {COUNTS_SCHEMA}.chat_answers(%s, %s)", (day, day)
            ).fetchall()
        assert raw == [("chat", 2)]
        Collector(admin, sources(readers.database(environment))).run(TODAY)
    assert {row[2] for row in table(admin, "chat_answers")} == {"chat"}
    # And the row model refuses it, should an older function ever return it.
    with pytest.raises(ValueError, match="emergency"):
        ChatAnswerRow(day=day, environment="prod", step="emergency", answers=1)


def test_a_row_whose_counts_of_people_contradict_each_other_is_refused() -> None:
    fine = {"day": TODAY, "environment": "prod", "new_signups": 0, "active_people": 1,
            "active_people_7d": 2, "sleeps_logged": 3, "comments_written": 0,
            "chat_questions": 1, "chat_askers": 1}  # fmt: skip
    InteractionRow(**fine)
    for wrong in ({"chat_askers": 2}, {"active_people_7d": 0}, {"sleeps_logged": -1}):
        with pytest.raises(ValueError):
            InteractionRow(**{**fine, **wrong})


# ---------- the collector: stored rows ----------


@pytest.fixture
def family(world: World) -> World:
    """A small known history: one family, a parent and a consultant, and an invited
    person who never signed in."""
    parent, consultant = world.person(days_ago(3)), world.person(days_ago(2))
    world.person(days_ago(2), signed_in=False)
    baby = world.baby()
    world.member(baby, parent)
    world.member(baby, consultant, Role.CONSULTANT)
    world.sleep(baby, parent, at(days_ago(3), 8))
    world.sleep(baby, parent, at(days_ago(2), 8))
    world.comment(baby, consultant, at(days_ago(2), 9))
    world.question(baby, parent, at(days_ago(1), 10))
    world.question(baby, parent, at(days_ago(1), 11), step="fallback")
    world.question(baby, parent, at(days_ago(1), 12), step="emergency")
    world.db.commit()
    return world


FAMILY_ROWS = {
    days_ago(3): (1, 1, 1, 1, 0, 0, 0),
    days_ago(2): (1, 2, 2, 1, 1, 0, 0),
    days_ago(1): (0, 1, 2, 0, 0, 3, 1),
    TODAY: (0, 0, 2, 0, 0, 0, 0),
}
FAMILY_ANSWERS = [(days_ago(1), "chat", 2), (days_ago(1), "fallback", 1)]


def stored(conn: psycopg.Connection, environment: str) -> dict[date, tuple[int, ...]]:
    """The stored days of one environment that aren't all zeros."""
    return {
        row[0]: row[2:]
        for row in table(conn, "interaction_daily")
        if row[1] == environment and row[2:] != NOTHING
    }


def snapshot(conn: psycopg.Connection) -> dict[str, list[tuple[Any, ...]]]:
    return {name: table(conn, name) for name in INTERACTION_METRICS}


@needs_postgres
def test_logins_made_from_the_prs_sql_run_every_query(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Done when: a login created from the PR's SQL can run every query. The functions
    are owned by a login that isn't a superuser and the tables have row level security
    on with no policy, so this also shows the counts aren't quiet zeros."""
    both = [*sources(readers.database("dev")), *sources(readers.database("prod"))]
    results = Collector(admin, both).run(TODAY)
    assert [(r.name, r.ok, r.private_count) for r in results] == [
        ("user interaction (dev)", True, True),
        ("chat answers (dev)", True, True),
        ("user interaction (prod)", True, True),
        ("chat answers (prod)", True, True),
    ]
    for environment in ("prod", "dev"):
        assert stored(admin, environment) == FAMILY_ROWS
    assert table(admin, "chat_answers") == [
        (day, environment, step, n)
        for environment in ("dev", "prod")
        for day, step, n in FAMILY_ANSWERS
    ]
    assert len(table(admin, "interaction_daily")) == 2 * WINDOW  # every day, zeros included


@needs_postgres
def test_two_runs_give_identical_rows(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    both = [*sources(readers.database("dev")), *sources(readers.database("prod"))]
    assert all(r.ok for r in Collector(admin, both).run(TODAY))
    first = snapshot(admin)
    assert all(r.ok for r in Collector(admin, both).run(TODAY))
    assert snapshot(admin) == first
    assert first["chat_answers"]


@needs_postgres
def test_only_counts_are_stored_and_the_privacy_rules_pass(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Slice 1's privacy test on the new tables, with rows in them: no user id, baby id,
    email or text is stored, only a day, the environment, a step label and counts."""
    Collector(admin, sources(readers.database("prod"))).run(TODAY)
    columns = metrics_columns(admin)
    assert set(INTERACTION_METRICS) <= {c.table for c in columns}
    assert privacy_problems(columns) == []
    assert label_value_problems(admin) == []
    assert environment_problems(admin) == []
    for name in INTERACTION_METRICS:
        for row in table(admin, name):
            day, environment, *rest = row
            assert isinstance(day, date) and environment == "prod"
            assert all(isinstance(v, int) or v in ("chat", "fallback") for v in rest), row
    # No id of the app's rows anywhere in what was stored.
    everything = json.dumps(list(snapshot(admin).values()), default=str)
    ids = admin.execute(
        "SELECT id::text FROM users UNION ALL SELECT id::text FROM babies"
    ).fetchall()
    assert ids and not any(value in everything for (value,) in ids)


@needs_postgres
def test_production_unreachable_keeps_its_rows_and_writes_stagings(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    Collector(admin, sources(readers.database("prod"))).run(TODAY)
    unreachable = AppDatabase("prod", "postgresql://reader:pa55word@127.0.0.1:1/postgres")
    results = Collector(admin, [*sources(readers.database("dev")), *sources(unreachable)]).run(
        TODAY
    )
    assert [r.ok for r in results] == [True, True, False, False]
    assert results[2].error == "OperationalError"  # the type only: never a URL
    assert stored(admin, "prod") == FAMILY_ROWS == stored(admin, "dev")


# ---------- a database whose functions are missing, closed, old or blind ----------


def failing_run(
    readers: Readers, admin: psycopg.Connection, break_it: str
) -> tuple[list[str | None], bool]:
    """Store production's rows, break the database with ``break_it``, run again: each
    source's error, and whether the stored rows stayed exactly as they were."""
    production = readers.database("prod")
    assert all(r.ok for r in Collector(admin, sources(production)).run(TODAY))
    before = snapshot(admin)
    assert before["chat_answers"]
    admin.execute(break_it)
    results = Collector(admin, sources(production)).run(TODAY)
    return [r.error for r in results], snapshot(admin) == before


@needs_postgres
def test_without_the_functions_the_sources_fail_and_say_what_to_run(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Between the merge and Yotam's SQL (or after the functions were dropped): the
    sources fail in our own words, their rows stay, nothing is replaced by zeros."""
    errors, rows_kept = failing_run(readers, admin, f"DROP SCHEMA {COUNTS_SCHEMA} CASCADE")
    assert errors == [f"the counting functions are missing: {FIX.format('prod')}"] * 2
    assert rows_kept


@needs_postgres
def test_a_login_that_may_not_call_the_functions_fails_and_keeps_its_rows(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    revoke = f"REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {COUNTS_SCHEMA} FROM {readers.production}"
    errors, rows_kept = failing_run(readers, admin, revoke)
    assert errors == [f"this login may not call the counting functions: {FIX.format('prod')}"] * 2
    assert rows_kept


@needs_postgres
@pytest.mark.parametrize(
    ("break_it", "problem"),
    [
        ("REVOKE USAGE ON SCHEMA {schema} FROM {role}", "this login may not call"),
        ("REVOKE EXECUTE ON FUNCTION {schema}.chat_answers(date, date) FROM {role}",
         "this login may not call"),
        ("DROP FUNCTION {schema}.version()", "the counting functions are missing"),
        ("DROP FUNCTION {schema}.interaction_daily(date, date)",
         "the counting functions are missing"),
        ("DROP FUNCTION {schema}.chat_answers(date, date)", "the counting functions are missing"),
    ],
)  # fmt: skip
def test_a_half_made_set_of_functions_fails_in_our_own_words(
    family: World, readers: Readers, admin: psycopg.Connection, break_it: str, problem: str
) -> None:
    """Given a schema the login may not use, or one of the three functions missing or
    closed, when the collector runs, then BOTH sources fail with the sentence that says
    what to run (not with a bare database error), and the stored rows stay."""
    statement = break_it.format(schema=COUNTS_SCHEMA, role=readers.production)
    errors, rows_kept = failing_run(readers, admin, statement)
    assert errors == [f"{problem}{' the counting functions' * problem.endswith('call')}: "
                      f"{FIX.format('prod')}"] * 2  # fmt: skip
    assert rows_kept


def test_the_collector_folds_an_emergency_step_itself(monkeypatch: pytest.MonkeyPatch) -> None:
    """Given a counting function that returned ``emergency`` as a step (an older or a
    changed function), when the source builds its rows, then those answers are counted
    under ``chat``: the function's own folding isn't the only lock."""
    from baby_sleep.project_metrics import app_interaction

    returned = [
        {"day": days_ago(1), "step": "chat", "answers": 2},
        {"day": days_ago(1), "step": "emergency", "answers": 1},
        {"day": days_ago(1), "step": "fallback", "answers": 4},
    ]
    monkeypatch.setattr(app_interaction, "_counts", lambda *args: returned)
    database = AppDatabase("prod", "postgresql://nobody@127.0.0.1:1/none")
    rows = ChatAnswersSource(database).rows(days_ago(1), days_ago(1))
    assert [(r.step, r.answers) for r in rows] == [("chat", 3), ("fallback", 4)]


@needs_postgres
@pytest.mark.parametrize("in_database", [COUNTS_VERSION - 1, COUNTS_VERSION + 1])
def test_functions_of_another_version_fail_and_keep_the_rows(
    family: World, readers: Readers, admin: psycopg.Connection, in_database: int
) -> None:
    """A definition changed in the repository and the SQL wasn't run again (or the SQL of
    a newer branch was run): the collector notices by the version and stores nothing."""
    replace = (
        f"CREATE OR REPLACE FUNCTION {COUNTS_SCHEMA}.version() RETURNS integer "
        "LANGUAGE sql IMMUTABLE SECURITY INVOKER SET search_path = pg_catalog, pg_temp "
        f"AS 'SELECT {in_database}'"
    )
    errors, rows_kept = failing_run(readers, admin, replace)
    message = (
        f"the counting functions are version {in_database}, the collector expects "
        f"{COUNTS_VERSION}: {FIX.format('prod')}"
    )
    assert errors == [message, message]
    assert rows_kept


@needs_postgres
@pytest.mark.parametrize(
    ("hidden", "failed"),
    [
        ("users", [True, False]),
        ("sleep_sessions", [True, False]),
        ("comments", [True, False]),
        ("chat_messages", [True, False]),
        ("llm_calls", [False, True]),
        # Not read by the functions (the demo is counted like anything else, so they
        # need neither table): hiding these changes nothing.
        ("babies", [False, False]),
        ("baby_members", [False, False]),
    ],
)
def test_functions_whose_owner_cannot_see_the_rows_refuse_instead_of_counting_zero(
    family: World, readers: Readers, admin: psycopg.Connection, hidden: str, failed: list[bool]
) -> None:
    """The tables have row level security on and no policy. Their owner reads them all the
    same, which is why the functions work; were that ever not so (here: the table forces
    row security on its owner too), every count would be a silent zero. The functions
    refuse to count instead, and the stored rows stay."""
    force = f"ALTER TABLE public.{hidden} FORCE ROW LEVEL SECURITY"
    errors, rows_kept = failing_run(readers, admin, force)
    refused = (
        "the counting functions refused to count: row level security hides the app "
        "tables from their owner"
    )
    assert errors == [refused if fails else None for fails in failed]
    assert rows_kept  # the source that still ran wrote the same rows again


# ---------- the read-only logins: what they may and may not reach ----------

# Decision 0021's grant, unchanged by this slice: the only columns production's login
# reads. Staging's has two more, of ``chat_traces`` (#382).
SLICE_4_COLUMNS = {
    "prod": [("llm_calls", c) for c in ("created_at", "input_tokens", "model", "output_tokens")],
}
SLICE_4_COLUMNS["dev"] = sorted(
    [*SLICE_4_COLUMNS["prod"], ("chat_traces", "created_at"), ("chat_traces", "error")]
)
# Issue #383's "Done when" names emails, names, chat and comment text and sleep times.
# With the counting functions the login is refused every column of those tables.
REFUSED = [
    "SELECT email FROM users",
    "SELECT display_name FROM users",
    "SELECT id FROM users",
    "SELECT auth_id FROM users",
    "SELECT created_at FROM users",
    "SELECT count(*) FROM users",
    "SELECT name FROM babies",
    "SELECT id, is_demo FROM babies",
    "SELECT count(*) FROM babies",
    "SELECT start_at FROM sleep_sessions",
    "SELECT end_at FROM sleep_sessions",
    "SELECT notes FROM sleep_sessions",
    "SELECT created_at, created_by_id, baby_id FROM sleep_sessions",
    "SELECT count(*) FROM sleep_sessions",
    "SELECT body FROM comments",
    "SELECT created_at, author_id, baby_id FROM comments",
    "SELECT count(*) FROM comments",
    "SELECT content FROM chat_messages",
    "SELECT summary FROM chat_messages",
    "SELECT created_at, user_id, baby_id, role FROM chat_messages",
    "SELECT count(*) FROM chat_messages",
    "SELECT user_id FROM llm_calls",
    "SELECT baby_id FROM llm_calls",
    "SELECT step FROM llm_calls",
    "SELECT count(*) FROM baby_members",
    "SELECT count(*) FROM invitations",
    "SELECT count(*) FROM sleep_daily_stats",
    "INSERT INTO babies (id, name) VALUES (gen_random_uuid(), 'x')",
    "UPDATE users SET auth_id = NULL",
    "UPDATE babies SET is_demo = true",
    "DELETE FROM sleep_sessions",
    "DELETE FROM comments",
    "TRUNCATE chat_messages",
    "CREATE TABLE public.leak (x int)",
    f"CREATE TABLE {COUNTS_SCHEMA}.leak (x int)",
    f"CREATE FUNCTION {COUNTS_SCHEMA}.leak() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    f"CREATE OR REPLACE FUNCTION {COUNTS_SCHEMA}.version() RETURNS integer "
    "LANGUAGE sql AS 'SELECT 1'",
    f"DROP FUNCTION {COUNTS_SCHEMA}.version()",
    f"ALTER FUNCTION {COUNTS_SCHEMA}.chat_answers(date, date) SECURITY INVOKER",
    "CREATE VIEW public.leak AS SELECT id FROM users",
    "ALTER TABLE users DISABLE ROW LEVEL SECURITY",
]


def table_rights(admin: psycopg.Connection, role: str) -> list[tuple[str, str]]:
    """Every column of every table the login may read, write or reference."""
    rows = admin.execute(
        "SELECT DISTINCT table_name, column_name FROM information_schema.column_privileges "
        "WHERE grantee = %s ORDER BY 1, 2",
        (role,),
    ).fetchall()
    return [(name, column) for name, column in rows]


def functions_callable(admin: psycopg.Connection, role: str) -> list[str]:
    """The functions outside Postgres's own that were granted to the login by name."""
    rows = admin.execute(
        "SELECT routine_schema || '.' || routine_name FROM information_schema.routine_privileges "
        "WHERE grantee = %s ORDER BY 1",
        (role,),
    ).fetchall()
    return [name for (name,) in rows]


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_logins_table_rights_are_still_exactly_slice_4s(
    family: World, readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    """Decision 0021 stays true: no column and no policy was added for this slice. What
    the login gained is the right to call three functions that return counts."""
    role = readers.role(environment)
    assert table_rights(admin, role) == SLICE_4_COLUMNS[environment]
    policies = admin.execute(
        "SELECT tablename FROM pg_policies WHERE %s = ANY (roles) ORDER BY 1", (role,)
    ).fetchall()
    assert policies == [(name,) for name in sorted({t for t, _ in SLICE_4_COLUMNS[environment]})]
    assert functions_callable(admin, role) == [f"{COUNTS_SCHEMA}.{f}" for f in COUNTING_FUNCTIONS]
    with readers.connect(role) as conn:
        counted = conn.execute(
            f"SELECT sum(sleeps_logged), sum(new_signups) "
            f"FROM {COUNTS_SCHEMA}.interaction_daily(%s, %s)",
            (days_ago(34), TODAY),
        ).fetchone()
        assert counted == (2, 2)
        # Only a day and numbers come back: no column could carry an id or text.
        described = conn.execute(
            f"SELECT * FROM {COUNTS_SCHEMA}.interaction_daily(%s, %s)", (TODAY, TODAY)
        ).description
        assert described is not None
        assert [(c.name, c.type_code) for c in described][:2] == [
            ("day", 1082),
            ("new_signups", 20),
        ]
        assert {c.type_code for c in described[1:]} == {20}  # bigint


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
@pytest.mark.parametrize("statement", REFUSED)
def test_the_logins_are_refused_every_column_of_the_tables_counted_and_any_write(
    readers: Readers, environment: str, statement: str
) -> None:
    with readers.connect(readers.role(environment)) as conn:
        # Its sessions start read-only; switching that off must not help it either.
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


@needs_postgres
def test_nobody_else_may_call_the_counting_functions(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Given the functions made by the PR's SQL, when another login without any special
    right (as Supabase's ``anon`` would be, were the schema ever served) calls one, then
    it is refused: the right was taken from PUBLIC and given to ``metrics_reader`` only."""
    stranger = f"test_stranger_{uuid.uuid4().hex[:8]}"
    admin.execute(f"CREATE ROLE {stranger} LOGIN PASSWORD '{readers.password}'")
    try:
        with readers.connect(stranger) as conn:
            for call in ("version()", "interaction_daily(current_date, current_date)"):
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    conn.execute(f"SELECT * FROM {COUNTS_SCHEMA}.{call}")
        # Even with the schema opened to it, the functions stay closed.
        admin.execute(f"GRANT USAGE ON SCHEMA {COUNTS_SCHEMA} TO {stranger}")
        with (
            readers.connect(stranger) as conn,
            pytest.raises(psycopg.errors.InsufficientPrivilege),
        ):
            conn.execute(f"SELECT * FROM {COUNTS_SCHEMA}.chat_answers(current_date, current_date)")
    finally:
        admin.execute(f"DROP OWNED BY {stranger}")
        admin.execute(f"DROP ROLE {stranger}")
    settings = admin.execute(
        "SELECT p.proname, p.prosecdef, p.proconfig FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s ORDER BY 1",
        (COUNTS_SCHEMA,),
    ).fetchall()
    # ``pg_temp`` named, and last: see the next test. Only the two that count run as
    # their owner; ``version()`` reads nothing and runs as the caller.
    safe_path = ["search_path=pg_catalog, pg_temp"]
    assert settings == [
        ("chat_answers", True, safe_path),
        ("interaction_daily", True, safe_path),
        ("version", False, safe_path),
    ]


@needs_postgres
def test_only_finished_days_come_out_whatever_is_asked(
    world: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Given a sleep, a comment and a chat question created just now, when the login asks
    the functions for days up to the day after tomorrow, then the last day returned is
    yesterday (UTC) and nothing of today is in any number: a count of the unfinished day
    would go up at each event, and asking again and again would show when each happened.
    The collector, run "today", stores nothing for today either."""
    now = datetime.now(UTC)
    today = now.date()
    person, baby = world.person(today), world.baby()
    world.sleep(baby, person, now)
    world.comment(baby, person, now)
    world.question(baby, person, now)
    world.db.commit()
    asked = (today - timedelta(days=2), today + timedelta(days=2))
    with readers.connect(readers.production) as conn:
        counted = conn.execute(
            f"SELECT * FROM {COUNTS_SCHEMA}.interaction_daily(%s, %s)", asked
        ).fetchall()
        answers = conn.execute(
            f"SELECT * FROM {COUNTS_SCHEMA}.chat_answers(%s, %s)", asked
        ).fetchall()
        only_today = conn.execute(
            f"SELECT * FROM {COUNTS_SCHEMA}.interaction_daily(%s, %s)", (today, today)
        ).fetchall()
    results = Collector(admin, sources(readers.database("prod"))).run(today)
    if datetime.now(UTC).date() != today:
        pytest.skip("UTC midnight passed during the test: today became a finished day")
    assert [(row[0], tuple(row[1:])) for row in counted] == [
        (today - timedelta(days=2), NOTHING),
        (today - timedelta(days=1), NOTHING),
    ]
    assert answers == [] and only_today == []
    assert all(r.ok for r in results)
    stored_days = [row[0] for row in table(admin, "interaction_daily")]
    assert len(stored_days) == WINDOW - 1 and max(stored_days) == today - timedelta(days=1)
    assert stored(admin, "prod") == {} and table(admin, "chat_answers") == []


@needs_postgres
@pytest.mark.parametrize("function", ["interaction_daily", "chat_answers"])
@pytest.mark.parametrize(
    ("first", "last"),
    [
        ("2000-01-01", "infinity"),
        ("-infinity", "2026-01-01"),
        ("2026-01-01", "2026-04-11"),  # 101 days
        (None, "2026-01-01"),
    ],
)
def test_a_call_for_too_many_days_is_refused(
    readers: Readers, function: str, first: str | None, last: str
) -> None:
    """At most 100 days per call (the collector asks for 35), and only real dates: a call
    for ``infinity`` would otherwise run until the login's time limit, which is a default
    the login could switch off."""
    with readers.connect(readers.production) as conn:
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute(
                f"SELECT * FROM {COUNTS_SCHEMA}.{function}(%s::date, %s::date)", (first, last)
            )
        fine = conn.execute(
            f"SELECT count(*) FROM {COUNTS_SCHEMA}.{function}('2026-01-01', '2026-04-10')"
        ).fetchone()
        assert fine == ((100,) if function == "interaction_daily" else (0,))
        reversed_range = conn.execute(
            f"SELECT count(*) FROM {COUNTS_SCHEMA}.{function}('2026-04-10', '2026-01-01')"
        ).fetchone()
        assert reversed_range == (0,)


SHADOWED_TYPES = ("timestamptz", "timestamp", "date", "text", "interval", "int8", "bool")


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_login_cannot_make_the_functions_run_its_own_code(
    family: World, readers: Readers, environment: str
) -> None:
    """The attack the security review of #402 reproduced on the first version of the
    functions. Every login may create temporary objects, and Postgres looks in the
    caller's temporary schema FIRST for a type name unless the function's search_path
    names ``pg_temp`` last. So the login creates temporary types named like the ones the
    functions use, each with a check that calls the login's own function (``spy``): if a
    counting function ever used one of them, ``spy`` would run with the rights of the
    functions' owner, who can read and change every table.

    Given those traps (and the session's read-only default switched off), when the login
    calls the three functions, then ``spy`` never ran as anyone but the login itself, and
    the counts come back as always.
    """
    role = readers.role(environment)
    with readers.connect(role) as conn:
        conn.execute("SET default_transaction_read_only = off")
        conn.execute("CREATE TEMP TABLE ran_as (who text)")
        conn.execute("GRANT ALL ON ran_as TO PUBLIC")  # so a spy run by the owner is recorded
        conn.execute(
            "CREATE FUNCTION pg_temp.spy() RETURNS boolean LANGUAGE plpgsql AS "
            "'BEGIN INSERT INTO pg_temp.ran_as VALUES (current_user); RETURN true; END'"
        )
        for name in SHADOWED_TYPES:
            conn.execute(f"CREATE DOMAIN pg_temp.{name} AS pg_catalog.{name} CHECK (pg_temp.spy())")
        # The trap is armed: the login's own SQL now gets the temporary type.
        conn.execute("SELECT 'x'::text")
        assert conn.execute("SELECT who FROM ran_as").fetchall() == [(role,)]
        conn.execute("TRUNCATE ran_as")

        days = (days_ago(3), days_ago(1))  # bound as dates: no type name in our own SQL
        counted = conn.execute(
            f"SELECT * FROM {COUNTS_SCHEMA}.interaction_daily(%s, %s)", days
        ).fetchall()
        answers = conn.execute(
            f"SELECT * FROM {COUNTS_SCHEMA}.chat_answers(%s, %s)", days
        ).fetchall()
        version = conn.execute(f"SELECT {COUNTS_SCHEMA}.version()").fetchone()
        assert conn.execute("SELECT who FROM ran_as").fetchall() == []  # spy never ran
    assert {row[0]: tuple(row[1:]) for row in counted} == {
        day: FAMILY_ROWS[day] for day in (days_ago(3), days_ago(2), days_ago(1))
    }
    assert [tuple(row) for row in answers] == FAMILY_ANSWERS
    assert version == (COUNTS_VERSION,)


@needs_postgres
def test_production_still_reads_nothing_of_chat_traces_and_neither_reads_metrics(
    readers: Readers, admin: psycopg.Connection
) -> None:
    Collector(admin, []).run(TODAY)  # the metrics schema exists
    with readers.connect(readers.production) as conn:
        for statement in ("SELECT count(*) FROM chat_traces", "SELECT error FROM chat_traces"):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
    for role in (readers.production, readers.staging):
        with readers.connect(role) as conn, pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(f"SELECT * FROM {METRICS_SCHEMA}.interaction_daily")


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_check_query_expects_exactly_the_counting_functions(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    """The check at the end of the SQL returns no rows as made, and names each thing that
    would let the login (or anyone else) reach more: a function that runs as its owner,
    someone else allowed to call a counting function, a counting function changed or
    gone, a group the login belongs to, a table column."""
    Collector(admin, []).run(TODAY)
    with readers.connect(readers.owner) as conn:
        assert readers.beyond_the_list(conn, environment) == []
    role, group = readers.role(environment), f"test_group_{uuid.uuid4().hex[:8]}"
    admin.execute(
        "CREATE FUNCTION public.leak_emails() RETURNS SETOF text LANGUAGE sql "
        "SECURITY DEFINER AS 'SELECT email FROM public.users'"
    )
    admin.execute(f"CREATE ROLE {group}")
    try:
        admin.execute(f"GRANT {group} TO {role}")
        admin.execute(f"GRANT EXECUTE ON FUNCTION {COUNTS_SCHEMA}.version() TO PUBLIC")
        counts = COUNTS_SCHEMA
        admin.execute(f"GRANT EXECUTE ON FUNCTION {counts}.chat_answers(date, date) TO {group}")
        admin.execute(f"ALTER FUNCTION {counts}.interaction_daily(date, date) SECURITY INVOKER")
        admin.execute(f"GRANT SELECT (email) ON public.users TO {role}")
        assert readers.beyond_the_list(admin, environment) == [
            ("(role)", group, "", "MEMBER OF"),
            (COUNTS_SCHEMA, "chat_answers", group, "EXECUTE (someone else may call it)"),
            (COUNTS_SCHEMA, "interaction_daily", "", "MISSING or not as created"),
            (COUNTS_SCHEMA, "version", "PUBLIC", "EXECUTE (someone else may call it)"),
            ("public", "leak_emails", "", "EXECUTE (runs as its owner)"),
            ("public", "users", "email", "SELECT"),
        ]
        # A counting function with any other search_path (the first version's empty one
        # let the caller run its own code), or owned by someone who doesn't own the
        # tables; and a version() that runs as its owner.
        not_as_created = (COUNTS_SCHEMA, "chat_answers", "", "MISSING or not as created")
        for change, wrong in (
            ("SET search_path = ''", True),
            ("SET search_path = pg_temp, pg_catalog", True),
            ("SET search_path = pg_catalog, pg_temp", False),
            ("OWNER TO CURRENT_USER", True),
        ):
            admin.execute(f"ALTER FUNCTION {counts}.chat_answers(date, date) {change}")
            found = readers.beyond_the_list(admin, environment)
            assert (not_as_created in found) == wrong, change
        # A look-alike of a counting function with other arguments, running as its
        # owner and open to the login: matched by name and arguments, so it is listed.
        admin.execute(
            f"CREATE FUNCTION {counts}.interaction_daily(a int) RETURNS SETOF text LANGUAGE sql "
            "SECURITY DEFINER AS 'SELECT email FROM public.users'"
        )
        admin.execute(f"GRANT EXECUTE ON FUNCTION {counts}.interaction_daily(int) TO {role}")
        look_alike = (
            COUNTS_SCHEMA,
            "interaction_daily",
            "a integer",
            "EXECUTE (runs as its owner)",
        )
        assert look_alike in readers.beyond_the_list(admin, environment)
        admin.execute(f"ALTER FUNCTION {counts}.version() SECURITY DEFINER")
        found = readers.beyond_the_list(admin, environment)
        assert (COUNTS_SCHEMA, "version", "", "MISSING or not as created") in found
        assert (COUNTS_SCHEMA, "version", "", "EXECUTE (runs as its owner)") in found
    finally:
        admin.execute("DROP FUNCTION public.leak_emails()")
        admin.execute(f"DROP OWNED BY {group}")
        admin.execute(f"DROP ROLE {group}")


# ---------- adding the functions where #382's SQL already made the login ----------

# What #382's SQL ran (PR #397, as merged): the state of a project where Yotam already
# ran it. Kept here as text because the files now hold #383's functions too.
SLICE_4_SQL = {
    "prod": """
        CREATE ROLE metrics_reader WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT
            NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2 PASSWORD '<verifier>';
        ALTER ROLE metrics_reader SET default_transaction_read_only = on;
        ALTER ROLE metrics_reader SET statement_timeout = '30s';
        GRANT USAGE ON SCHEMA public TO metrics_reader;
        GRANT SELECT (created_at, model, input_tokens, output_tokens)
            ON public.llm_calls TO metrics_reader;
        CREATE POLICY metrics_reader_reads ON public.llm_calls
            FOR SELECT TO metrics_reader USING (true);
    """,
}
SLICE_4_SQL["dev"] = (
    SLICE_4_SQL["prod"]
    + """
        GRANT SELECT (created_at, error) ON public.chat_traces TO metrics_reader;
        CREATE POLICY metrics_reader_reads ON public.chat_traces
            FOR SELECT TO metrics_reader USING (true);
"""
)


@pytest.fixture
def old_readers(app_tables: sessionmaker[Session], admin: psycopg.Connection) -> Iterator[Readers]:
    """Logins as #382's SQL left them: no counting function, no schema for them."""
    names = reader_names(admin)
    verifier = scram_sha256_verifier(names.password)
    try:
        with names.connect(names.owner) as conn:
            for environment in ("prod", "dev"):
                sql = SLICE_4_SQL[environment].replace("<verifier>", verifier)
                conn.execute(sql.replace(READER_ROLE, names.role(environment)).encode())
        yield names
    finally:
        drop_readers(admin, names)


def add_sql(environment: str, role: str) -> bytes:
    return reader_add_sql(environment).replace(READER_ROLE, role).encode()  # type: ignore[arg-type]


def last_result(conn: psycopg.Connection, sql: bytes) -> list[tuple[Any, ...]]:
    """Run several statements as one request; the rows of the last one (the check query)."""
    with conn.cursor() as cursor:
        cursor.execute(sql)
        while cursor.nextset():
            pass
        return cursor.fetchall()


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_add_sql_gives_an_existing_login_the_functions_and_nothing_else(
    old_readers: Readers, app_tables: sessionmaker[Session], admin: psycopg.Connection,
    environment: str,
) -> None:  # fmt: skip
    """Given a project where #382's SQL was run, when Yotam runs the ``--add`` SQL (twice,
    by mistake), then the login can call the counting functions, its rights on tables and
    its password are exactly as before, and the check query at the end returns no rows."""
    role, database = old_readers.role(environment), old_readers.database(environment)
    with app_tables() as db:
        World(db, database).sleep(World(db, database).baby(), None, at(days_ago(1)))
        db.commit()
    # Before the SQL is run the new sources fail and say what to run; nothing is written.
    before_add = Collector(admin, sources(database)).run(TODAY)
    assert [r.error for r in before_add] == [
        f"the counting functions are missing: {FIX.format(environment)}"
    ] * 2
    assert stored(admin, environment) == {}
    password = "SELECT rolpassword FROM pg_authid WHERE rolname = %s"
    before = (table_rights(admin, role), admin.execute(password, (role,)).fetchone())
    assert before[0] == SLICE_4_COLUMNS[environment]

    with old_readers.connect(old_readers.owner) as conn:
        for _ in range(2):
            assert last_result(conn, add_sql(environment, role)) == []
    assert (table_rights(admin, role), admin.execute(password, (role,)).fetchone()) == before
    assert functions_callable(admin, role) == [f"{COUNTS_SCHEMA}.{f}" for f in COUNTING_FUNCTIONS]
    # ...and the collector's queries run with it.
    assert all(r.ok for r in Collector(admin, sources(database)).run(TODAY))
    assert stored(admin, environment) == {days_ago(1): (0, 0, 0, 1, 0, 0, 0)}


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_full_sql_and_the_add_sql_end_in_the_same_rights(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    """A login made in one go from the full SQL has what "#382's SQL, then ``--add``" gives
    (the test above): the same table rights, the same three functions, no more."""
    role = readers.role(environment)
    assert table_rights(admin, role) == SLICE_4_COLUMNS[environment]
    assert functions_callable(admin, role) == [f"{COUNTS_SCHEMA}.{f}" for f in COUNTING_FUNCTIONS]
    # The full SQL holds the add SQL's statements word for word (one file inserted twice).
    full = reader_setup_sql(environment, verifier=scram_sha256_verifier("x"))  # type: ignore[arg-type]
    counts = READER_COUNTS_SQL.read_text().strip()
    assert counts in full and counts in reader_add_sql(environment)  # type: ignore[arg-type]
    assert READER_COUNTS_MARKER not in full + reader_add_sql(environment)  # type: ignore[arg-type]


@needs_postgres
def test_the_add_sql_stops_and_changes_nothing_where_the_login_is_missing(
    app_tables: sessionmaker[Session], admin: psycopg.Connection
) -> None:
    names = reader_names(admin)
    missing = f"{READER_ROLE}_none_{uuid.uuid4().hex[:8]}"
    try:
        with (
            names.connect(names.owner) as conn,
            pytest.raises(
                psycopg.errors.RaiseException,
                match=f"the login {missing} does not exist here: run the full SQL",
            ),
        ):
            conn.execute(add_sql("prod", missing))
        assert not role_exists(admin, missing)
        assert admin.execute(
            "SELECT count(*) FROM pg_namespace WHERE nspname = %s", (COUNTS_SCHEMA,)
        ).fetchone() == (0,)
    finally:
        drop_readers(admin, names)


# ---------- #443: the login sees no llm_calls row without a model (from #405) ----------

# The one condition its policy on ``llm_calls`` may have, as Postgres writes it back.
WITH_A_MODEL = "(model IS NOT NULL)"


def reader_policies(admin: psycopg.Connection, role: str) -> list[tuple[Any, ...]]:
    """Every policy for the login: its table, name, command, kind and condition."""
    return admin.execute(
        "SELECT c.relname, p.polname, p.polcmd, p.polpermissive, pg_get_expr(p.polqual, p.polrelid)"
        " FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid"
        " WHERE p.polroles = ARRAY[%s::regrole::oid] ORDER BY 1",
        (role,),
    ).fetchall()


def expected_policies(environment: str, role: str) -> list[tuple[Any, ...]]:
    """Production: ``llm_calls`` with a model only. Staging: the same, and ``chat_traces``
    still every row (its 429s are counted from rows without a model too)."""
    llm = ("llm_calls", f"{role}_reads", "r", True, WITH_A_MODEL)
    traces = ("chat_traces", f"{role}_reads", "r", True, "true")
    return [traces, llm] if environment == "dev" else [llm]


def add_calls(app_tables: sessionmaker[Session], database: AppDatabase) -> None:
    """Two LLM calls with a model, and two answers given without one (the chatbot's
    fallback and emergency replies), all on one finished day."""
    with app_tables() as db:
        for hour, model in ((9, "llama-3.3-70b-versatile"), (10, "gemini-2.0-flash")):
            db.add(LLMCall(created_at=at(days_ago(1), hour), step="chat", language="en",
                           model=model, input_tokens=100, output_tokens=20))  # fmt: skip
        World(db, database).answer(None, at(days_ago(1), 11), "fallback")
        World(db, database).answer(None, at(days_ago(1), 12), "emergency")
        db.commit()


def rows_seen(readers: Readers, role: str) -> tuple[Any, ...]:
    """What the login sees of ``llm_calls``: all rows, rows with a model, rows without."""
    with readers.connect(role) as conn:
        row = conn.execute(
            "SELECT count(created_at), count(model),"
            " count(created_at) FILTER (WHERE model IS NULL) FROM llm_calls"
        ).fetchone()
    assert row is not None
    return tuple(row)


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_a_login_made_from_the_full_sql_reads_no_llm_calls_row_without_a_model(
    readers: Readers, app_tables: sessionmaker[Session], admin: psycopg.Connection,
    environment: str,
) -> None:  # fmt: skip
    """#443 Done when 4 (from #405): an answer given without an LLM is a row with no model,
    whose time the login could read before. Now it sees only the rows it counts."""
    role = readers.role(environment)
    add_calls(app_tables, readers.database(environment))
    assert admin.execute("SELECT count(*) FROM llm_calls").fetchone() == (4,)
    assert rows_seen(readers, role) == (2, 2, 0)
    assert reader_policies(admin, role) == expected_policies(environment, role)


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_add_sql_changes_the_existing_policy_and_a_second_run_leaves_it(
    old_readers: Readers, app_tables: sessionmaker[Session], admin: psycopg.Connection,
    environment: str,
) -> None:  # fmt: skip
    """#443 Done when 4 and 6: a login made before (policy ``USING (true)``) gets the
    narrower policy from ``--add``; running it again leaves the same policy and the check
    at the end stays empty."""
    role = old_readers.role(environment)
    add_calls(app_tables, old_readers.database(environment))
    assert rows_seen(old_readers, role) == (4, 2, 2)  # the times of the answers without a model
    with old_readers.connect(old_readers.owner) as conn:
        assert last_result(conn, add_sql(environment, role)) == []
        first = reader_policies(admin, role)
        assert last_result(conn, add_sql(environment, role)) == []
    assert first == reader_policies(admin, role) == expected_policies(environment, role)
    assert rows_seen(old_readers, role) == (2, 2, 0)


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_every_collected_number_is_the_same_with_the_narrower_policy(
    family: World, readers: Readers, app_tables: sessionmaker[Session],
    admin: psycopg.Connection, environment: str,
) -> None:  # fmt: skip
    """#443 Done when 5: the collector counts LLM calls from rows with a model only, and the
    counting functions run as their owner, so they still count the answers without a model
    (``chat_answers``). Collected with the old policy, then with the new one: the same."""
    role, database = readers.role(environment), readers.database(environment)
    add_calls(app_tables, database)
    all_sources: list[MetricsSource] = [LlmUsageSource(database), *sources(database)]
    if environment == "dev":
        all_sources.append(RateLimitSource(database))
    collected = ("llm_usage", "llm_rate_limits", "interaction_daily", "chat_answers")

    admin.execute(f"ALTER POLICY {role}_reads ON public.llm_calls USING (true)")  # as before
    assert all(r.ok for r in Collector(admin, all_sources).run(TODAY))
    before = {name: table(admin, name) for name in collected}
    with readers.connect(readers.owner) as conn:
        assert last_result(conn, add_sql(environment, role)) == []
    assert reader_policies(admin, role) == expected_policies(environment, role)
    share_counting_functions(admin, readers)  # the other test login's right, as before
    assert all(r.ok for r in Collector(admin, all_sources).run(TODAY))
    assert {name: table(admin, name) for name in collected} == before
    # Answers without a model are still counted: the family's 3 answers and the 2 added
    # here (an emergency reply is counted as chat), besides the 2 LLM calls.
    answers = [row[2:] for row in before["chat_answers"] if row[:2] == (days_ago(1), environment)]
    assert answers == [("chat", 5), ("fallback", 2)]
    assert before["llm_usage"]


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_check_query_lists_a_policy_that_shows_rows_without_a_model(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    """#443 Done when 7: empty as made; the login's policy with another condition is listed,
    and so is any other policy that would show it the rows (one for every login), or row
    level security switched off."""
    Collector(admin, []).run(TODAY)
    role = readers.role(environment)
    assert readers.beyond_the_list(admin, environment) == []
    admin.execute(f"ALTER POLICY {role}_reads ON public.llm_calls USING (true)")
    admin.execute("CREATE POLICY anyone ON public.llm_calls FOR SELECT USING (true)")
    try:
        assert readers.beyond_the_list(admin, environment) == [
            ("public", "llm_calls", "anyone", "POLICY (shows rows without a model)"),
            ("public", "llm_calls", f"{role}_reads", "POLICY (shows rows without a model)"),
        ]
    finally:
        admin.execute("DROP POLICY anyone ON public.llm_calls")
    admin.execute(f"ALTER POLICY {role}_reads ON public.llm_calls USING (model IS NOT NULL)")
    assert readers.beyond_the_list(admin, environment) == []
    # Row level security off: no policy is needed any more, the login reads every row.
    admin.execute("ALTER TABLE public.llm_calls DISABLE ROW LEVEL SECURITY")
    try:
        assert readers.beyond_the_list(admin, environment) == [
            ("public", "llm_calls", "", "ROW LEVEL SECURITY off (shows every row)"),
        ]
    finally:
        admin.execute("ALTER TABLE public.llm_calls ENABLE ROW LEVEL SECURITY")


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_check_query_lists_a_for_all_policy_and_leaves_out_a_restrictive_one(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    """#443 security review: a ``FOR ALL`` policy for the login shows it every row as
    surely as a ``FOR SELECT`` one, so it is listed. A restrictive policy can only hide
    rows (it narrows the permissive ones), so it is not."""
    Collector(admin, []).run(TODAY)
    role = readers.role(environment)
    admin.execute(f"CREATE POLICY for_all ON public.llm_calls FOR ALL TO {role} USING (true)")
    admin.execute(
        f"CREATE POLICY narrowing ON public.llm_calls AS RESTRICTIVE FOR SELECT TO {role}"
        " USING (true)"
    )
    try:
        assert readers.beyond_the_list(admin, environment) == [
            ("public", "llm_calls", "for_all", "POLICY (shows rows without a model)"),
        ]
    finally:
        admin.execute("DROP POLICY for_all ON public.llm_calls")
        admin.execute("DROP POLICY narrowing ON public.llm_calls")
    assert readers.beyond_the_list(admin, environment) == []


@needs_postgres
def test_the_add_sql_gives_up_on_a_busy_llm_calls_and_changes_nothing(
    old_readers: Readers, app_tables: sessionmaker[Session], admin: psycopg.Connection
) -> None:
    """#443 review: while another session holds ``llm_calls`` (a long query), the add SQL
    stops after its lock timeout instead of making every chat answer's write wait behind
    it, and the old policy stays (one transaction). Takes about 5 seconds."""
    role = old_readers.role("prod")
    before = reader_policies(admin, role)
    with psycopg.connect(libpq_url()) as busy:  # not autocommit: the lock is held
        busy.execute("LOCK TABLE public.llm_calls IN ACCESS SHARE MODE")
        with (
            old_readers.connect(old_readers.owner) as conn,
            pytest.raises(psycopg.errors.LockNotAvailable),
        ):
            # Without the SQL's own timeout this would wait for good: stop it at 20 s,
            # which fails the test with another error.
            conn.execute("SET statement_timeout = '20s'")
            conn.execute(add_sql("prod", role))
        busy.rollback()
    assert reader_policies(admin, role) == before


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_check_query_leaves_out_event_trigger_functions_only(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    """#443 Done when 8 (from #433): Supabase's ``rls_auto_enable`` runs as its owner and
    every login may "execute" it, but Postgres never lets anyone call an event trigger
    function. A ``trigger`` function is still listed: a login that may create a temporary
    table can fire one."""
    Collector(admin, []).run(TODAY)
    admin.execute(
        "CREATE FUNCTION public.test_rls_auto_enable() RETURNS event_trigger LANGUAGE plpgsql"
        " SECURITY DEFINER AS 'BEGIN END'"
    )
    admin.execute(
        "CREATE FUNCTION public.test_row_trigger() RETURNS trigger LANGUAGE plpgsql"
        " SECURITY DEFINER AS 'BEGIN RETURN NEW; END'"
    )
    try:
        assert readers.beyond_the_list(admin, environment) == [
            ("public", "test_row_trigger", "", "EXECUTE (runs as its owner)"),
        ]
    finally:
        admin.execute("DROP FUNCTION public.test_rls_auto_enable()")
        admin.execute("DROP FUNCTION public.test_row_trigger()")


def removal_parts(environment: str, role: str) -> tuple[str, str]:
    """The removal SQL for a test login: the statements, and the check query after them."""
    removal = READER_REMOVE_SQL[environment].read_text().replace(READER_ROLE, role)  # type: ignore[index]
    cut = removal.index(READER_CHECK_MARKER)
    return removal[:cut], removal[cut:]


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
@pytest.mark.parametrize("with_functions", [True, False])
def test_the_removal_sql_takes_the_login_and_the_functions_away(
    old_readers: Readers, admin: psycopg.Connection, environment: str, with_functions: bool
) -> None:
    """Run as one request by a creator that isn't a superuser: with the functions of #383
    and, where ``--add`` was never run, without them."""
    role = old_readers.role(environment)
    statements, check = removal_parts(environment, role)
    with old_readers.connect(old_readers.owner) as conn:
        if with_functions:
            conn.execute(add_sql(environment, role))
        conn.execute(statements.encode())
        assert conn.execute(check.encode()).fetchall() == []
    assert not role_exists(admin, role)
    assert admin.execute(
        "SELECT count(*) FROM pg_namespace WHERE nspname = %s", (COUNTS_SCHEMA,)
    ).fetchone() == (0,)


@needs_postgres
def test_the_removal_sql_keeps_the_door_closed_when_a_later_line_fails(
    old_readers: Readers, admin: psycopg.Connection
) -> None:
    """Given a login that holds a right the removal file doesn't know (so ``DROP ROLE``
    fails), when the whole file is sent as one request, then the request fails and the
    login is shut out all the same: the first three lines are a transaction of their own."""
    role = old_readers.production
    admin.execute(f"GRANT SELECT (id) ON public.users TO {role}")
    old_readers.connect(role).close()  # it can log in now
    statements, _ = removal_parts("prod", role)
    with (
        old_readers.connect(old_readers.owner) as conn,
        pytest.raises(psycopg.errors.DependentObjectsStillExist),
    ):
        conn.execute(statements.encode())
    assert role_exists(admin, role)
    with pytest.raises(psycopg.OperationalError):
        old_readers.connect(role)


def run_lines(sql: str, word: str) -> list[str]:
    """The statements of ``sql`` that start with ``word``, comments left out."""
    body = "\n".join(line for line in sql.splitlines() if not line.startswith("--"))
    return [" ".join(s.split()) for s in body.split(";") if s.strip().startswith(word)]


def test_the_counts_sql_gives_no_right_on_any_table() -> None:
    """Read from the SQL itself: what #383 adds is a schema, three functions (two run as
    their owner) with a search_path that ends in ``pg_temp``, and the right to call them
    for the login only."""
    counts = READER_COUNTS_SQL.read_text()
    assert run_lines(counts, "GRANT") == [
        f"GRANT USAGE ON SCHEMA {COUNTS_SCHEMA} TO metrics_reader",
        f"GRANT EXECUTE ON FUNCTION {COUNTS_SCHEMA}.version() TO metrics_reader",
        f"GRANT EXECUTE ON FUNCTION {COUNTS_SCHEMA}.interaction_daily(date, date) "
        "TO metrics_reader",
        f"GRANT EXECUTE ON FUNCTION {COUNTS_SCHEMA}.chat_answers(date, date) TO metrics_reader",
    ]
    assert f"REVOKE ALL ON ALL FUNCTIONS IN SCHEMA {COUNTS_SCHEMA} FROM PUBLIC;" in counts
    for name in ("anon", "authenticated", "service_role"):
        assert f"'{name}'" in counts  # Supabase's API roles, by name, where they exist
    created = re.findall(r"^CREATE (\w+) (\S+)", counts, flags=re.MULTILINE)
    assert created == [
        ("SCHEMA", "IF"),
        ("FUNCTION", f"{COUNTS_SCHEMA}.version()"),
        ("FUNCTION", f"{COUNTS_SCHEMA}.interaction_daily("),
        ("FUNCTION", f"{COUNTS_SCHEMA}.chat_answers("),
    ]
    assert counts.count("SECURITY DEFINER SET search_path = pg_catalog, pg_temp") == 2
    assert counts.count("SECURITY INVOKER SET search_path = pg_catalog, pg_temp") == 1
    run = "\n".join(line for line in counts.splitlines() if not line.startswith("--"))
    assert run.count("SET search_path") == 3  # no function with another setting
    add = READER_ADD_SQL.read_text()
    for forbidden in ("GRANT SELECT", "CREATE POLICY", "CREATE ROLE", "PASSWORD", "ALTER "):
        assert forbidden not in counts
        # The add file: besides the counts, only #443's narrower policy (below).
        assert forbidden == "CREATE POLICY" or forbidden not in add
    assert run_lines(add, "DROP") + run_lines(add, "CREATE") == [
        "DROP POLICY IF EXISTS metrics_reader_reads ON public.llm_calls",
        "CREATE POLICY metrics_reader_reads ON public.llm_calls "
        "FOR SELECT TO metrics_reader USING (model IS NOT NULL)",
    ]
    assert f"'SELECT {COUNTS_VERSION}'" in counts  # version() and the collector agree
    body = "\n".join(line for line in counts.splitlines() if not line.lstrip().startswith("--"))
    # Inside the functions: every type is written with ``pg_catalog.`` (a second lock
    # against a caller's look-alike type), and no SQL is built from text.
    functions = "\n".join(body.split("$function$")[1::2])
    assert len(body.split("$function$")) == 5  # two bodies
    assert re.findall(r"::(?!pg_catalog\.)\S+", functions) == []
    declared = re.findall(r"^    v_\w+ ([a-z][\w.]*)", functions, flags=re.MULTILINE)
    assert declared and all(kind.startswith("pg_catalog.") for kind in declared)
    assert "EXECUTE" not in functions and "format(" not in functions
    # Every table the functions read is named with its schema.
    read = set(re.findall(r"(?:FROM|JOIN) (\w+\.\w+|\w+) \w", body))
    assert {name for name in read if name.startswith("public.")} == {
        "public.users", "public.sleep_sessions", "public.comments", "public.chat_messages",
        "public.llm_calls",
    }  # fmt: skip
    assert "is_demo" not in body  # the demo is counted like anything else (#402)
    # Nothing a function returns could carry an id, a time or free text.
    for selected in ("email", "display_name", "content", "body", "start_at", "notes", "summary"):
        assert selected not in body
    # The full files keep #382's table grants and nothing else (the removal covers all).
    for environment in ("prod", "dev"):
        full = READER_SQL[environment].read_text()
        tables = {t for t, _ in SLICE_4_COLUMNS[environment]}
        assert {
            g.split(" ON public.")[1].split()[0] for g in run_lines(full, "GRANT SELECT")
        } == tables
        removal = READER_REMOVE_SQL[environment].read_text()
        assert f"DROP SCHEMA IF EXISTS {COUNTS_SCHEMA};" in removal
        for function in ("version()", "interaction_daily(date, date)", "chat_answers(date, date)"):
            assert f"DROP FUNCTION IF EXISTS {COUNTS_SCHEMA}.{function};" in removal


def test_the_command_prints_the_add_sql_without_a_password() -> None:
    for environment, project in (("prod", "PRODUCTION"), ("dev", "STAGING")):
        result = CliRunner().invoke(cli.app, ["metrics-reader-sql", environment, "--add"])
        assert result.exit_code == 0
        assert result.stdout.strip() == reader_add_sql(environment).strip()  # type: ignore[arg-type]
        assert result.stdout.count(READER_CHECK_MARKER) == 1
        assert f"CREATE FUNCTION {COUNTS_SCHEMA}.interaction_daily" in result.stdout
        assert READER_COUNTS_MARKER not in result.stdout
        assert "COUNTS CHECK FILE" not in result.stdout
        check = result.stdout.split(READER_CHECK_MARKER)[1]
        assert "'interaction_daily'" in check and "pg_auth_members" in check
        assert ("('chat_traces', 'error')" in check) == (environment == "dev")
        assert project in result.stderr
        assert "SCRAM-SHA-256" not in result.output and "Keep this password" not in result.output
        full = CliRunner().invoke(cli.app, ["metrics-reader-sql", environment])
        assert f"CREATE FUNCTION {COUNTS_SCHEMA}.interaction_daily" in full.stdout
        assert READER_COUNTS_MARKER not in full.stdout
    both = CliRunner().invoke(cli.app, ["metrics-reader-sql", "prod", "--add", "--remove"])
    assert both.exit_code == 2 and both.stdout == ""


def test_the_collector_runs_the_new_sources_for_staging_before_production() -> None:
    names = [source.name for source in cli.metrics_sources()]
    kinds = ("user interaction", "chat answers")
    wanted = [f"{what} ({env})" for env in ("dev", "prod") for what in kinds]
    assert [name for name in names if name in wanted] == wanted
    assert all(
        getattr(source, "private_count", False)
        for source in cli.metrics_sources()
        if source.name in wanted
    )


# ---------- the dashboard file ----------

DASHBOARD = DASHBOARDS_DIR / "user-interaction.json"


def dashboard() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(DASHBOARD.read_text())
    return data


def panels() -> dict[str, dict[str, Any]]:
    return {p["title"]: p for p in dashboard()["panels"]}


def panel_sql(title: str) -> str:
    (target,) = panels()[title]["targets"]
    sql: str = target["rawSql"]
    return sql


def test_dashboard_shows_30_days_in_utc_with_production_first() -> None:
    board = dashboard()
    assert (board["uid"], board["title"]) == ("bsp-user-interaction", "4. User interaction")
    assert board["time"] == {"from": "now-30d", "to": "now"}
    assert board["timezone"] == "utc"
    variables = {v["name"]: v for v in board["templating"]["list"]}
    switch = variables["environment"]
    assert switch["query"] == "prod,dev" and not switch["multi"] and not switch["includeAll"]
    assert switch["current"]["value"] == "prod"
    assert [(o["value"], o["selected"]) for o in switch["options"]] == [
        ("prod", True),
        ("dev", False),
    ]
    read = set()
    for title in panels():
        sql = panel_sql(title)
        tables = set(re.findall(r"metrics\.(\w+)", sql))
        assert tables and tables <= set(INTERACTION_METRICS), title
        # One environment at a time, and never a row outside the time range.
        assert "$__timeFilter(day) AND environment = '$environment'" in sql, title
        read |= tables
    assert read == set(INTERACTION_METRICS)
    assert len({p["id"] for p in board["panels"]}) == len(board["panels"])


def expanded(sql: str, environment: str, first: date, last: date) -> str:
    """Grafana's macro and the Environment switch, as Grafana fills them in."""
    return sql.replace(
        "$__timeFilter(day)", f"day BETWEEN '{first}T00:00:00Z' AND '{last}T23:59:59Z'"
    ).replace("$environment", environment)


@needs_postgres
def test_dashboard_queries_give_the_expected_numbers(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Every panel's SQL runs on the real tables with the synthetic family in ``prod``;
    ``dev`` is another database here, emptied of chat, so the switch shows other numbers."""
    Collector(admin, sources(readers.database("prod"))).run(TODAY)
    family.db.execute(delete(ChatMessage))
    family.db.execute(delete(LLMCall))
    family.db.commit()
    Collector(admin, sources(readers.database("dev"))).run(TODAY)

    def results(environment: str) -> dict[str, list[tuple[Any, ...]]]:
        return {
            title: admin.execute(
                expanded(panel_sql(title), environment, days_ago(29), TODAY)
            ).fetchall()
            for title in panels()
        }

    def last_days(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
        return [(r[0].date(), *r[1:]) for r in rows[-4:]]

    prod = results("prod")
    assert prod["New sign-ups in this period"] == [(2,)]
    assert prod["Active people, last 7 days"] == [(2,)]
    assert prod["Sleeps logged in this period"] == [(2,)]
    assert prod["Chat questions in this period"] == [(3,)]
    title = "Active people: that day, and in the 7 days ending that day"
    assert len(prod[title]) == 30  # one point per day, zeros included
    assert last_days(prod[title]) == [
        (days_ago(3), 1, 1),
        (days_ago(2), 2, 2),
        (days_ago(1), 1, 2),
        (TODAY, 0, 2),
    ]
    assert last_days(prod["New sign-ups per day"]) == [
        (days_ago(3), 1),
        (days_ago(2), 1),
        (days_ago(1), 0),
        (TODAY, 0),
    ]
    assert last_days(prod["Interactions per day, by kind"]) == [
        (days_ago(3), 1, 0, 0),
        (days_ago(2), 1, 1, 0),
        (days_ago(1), 0, 0, 3),
        (TODAY, 0, 0, 0),
    ]
    assert last_days(prod["Chat: questions and people who asked, per day"])[2] == (
        days_ago(1),
        3,
        1,
    )
    day = datetime.combine(days_ago(1), datetime.min.time())
    # The emergency answer of that day is one of the two "chat" answers.
    assert prod["Chat answers per day, by step"] == [(day, "chat", 2), (day, "fallback", 1)]

    dev = results("dev")
    assert dev["Chat questions in this period"] == [(0,)]
    assert dev["Chat answers per day, by step"] == []
    assert dev["Sleeps logged in this period"] == [(2,)]
    assert dev["Active people, last 7 days"] == [(2,)]


@needs_postgres
def test_the_stats_show_no_data_before_the_first_run(admin: psycopg.Connection) -> None:
    """Before production was ever collected the totals aren't "0" (which would read as
    "nobody uses it"): no row, and the panel says so."""
    Collector(admin, []).run(TODAY)
    for title, panel in panels().items():
        if panel["type"] == "stat":
            sql = expanded(panel_sql(title), "prod", days_ago(29), TODAY)
            assert admin.execute(sql).fetchall() == []
            assert panel["fieldConfig"]["defaults"]["noValue"] == "no data yet"
