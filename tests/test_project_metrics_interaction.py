"""User interaction: the collector's counts of how the app is used (#383, PRD 0004).

Everything runs on a local throwaway Postgres (``TEST_DATABASE_URL``) with a synthetic
database of known people and events: never a real database, never a real family. Without
``TEST_DATABASE_URL`` the database tests are skipped; the checks of the SQL files, the
command and the dashboard file still run.

The app tables have row level security on, as on Supabase (``app_tables`` in
``tests/metrics_db.py``), and the read-only logins are made from the PR's own SQL
(``readers``).
"""

# S608: the SQL here is built from the test's own constants, never from outside input.
# ruff: noqa: S608

import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import psycopg
import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import CliRunner

from baby_sleep import cli, tuning
from baby_sleep.models import Baby, ChatMessage, Comment, LLMCall, SleepSession, SleepSource, User
from baby_sleep.project_metrics.app_interaction import (
    CHAT_ANSWER_TABLES,
    INTERACTION_TABLES,
    ChatAnswersSource,
    InteractionRow,
    InteractionSource,
)
from baby_sleep.project_metrics.app_usage import AppDatabase
from baby_sleep.project_metrics.collector import Collector, MetricsSource
from baby_sleep.project_metrics.grafana import DASHBOARDS_DIR
from baby_sleep.project_metrics.logins import (
    READER_ADD_SQL,
    READER_CHECK_MARKER,
    READER_REMOVE_SQL,
    READER_ROLE,
    READER_SQL,
    reader_add_sql,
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
)

TODAY = date(2026, 12, 20)
WINDOW = tuning.METRICS_RECOMPUTE_DAYS
INTERACTION_METRICS = ("interaction_daily", "chat_answers")
# The counts of one day, in the table's order after day and environment:
# new sign-ups, active, active in 7 days, sleeps, comments, questions, people who asked.
NOTHING = (0, 0, 0, 0, 0, 0, 0)


def at(day: date, hour: int = 12, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=UTC)


def days_ago(n: int) -> date:
    return TODAY - timedelta(days=n)


class World:
    """Adds synthetic people, babies and events to the app's tables."""

    def __init__(self, db: Session) -> None:
        self.db = db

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


@pytest.fixture
def world(app_tables: sessionmaker[Session]) -> Iterator[World]:
    with app_tables() as db:
        yield World(db)


def superuser(environment: str = "dev") -> AppDatabase:
    """The test database read as its superuser: the counting rules, without the logins."""
    return AppDatabase(environment, libpq_url())  # type: ignore[arg-type]


def counts(day: date, database: AppDatabase | None = None) -> tuple[int, ...]:
    """The seven counts of one day, computed for that day only."""
    (row,) = InteractionSource(database or superuser()).rows(day, day)
    return tuple(row.model_dump().values())[2:]


def answers(first: date, last: date) -> list[tuple[date, str, int]]:
    rows = ChatAnswersSource(superuser()).rows(first, last)
    return [(r.day, r.step, r.answers) for r in rows]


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
    world.db.commit()
    assert (counts(day1)[0], counts(day2)[0]) == (1, 0)

    later.auth_id = uuid.uuid4()  # signs in a few days after the account was made
    world.db.commit()
    # It appears on the day the account was created, at the next run.
    assert (counts(day1)[0], counts(day2)[0]) == (1, 1)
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
    world.db.commit()
    #                     new, active, 7d, sleeps, comments, questions, askers
    assert counts(day) == (0, 1, 1, 3, 0, 2, 1)


@needs_postgres
def test_two_people_and_every_kind_of_interaction(world: World) -> None:
    day = days_ago(3)
    parent, consultant, baby = world.person(day), world.person(days_ago(9)), world.baby()
    sleep = world.sleep(baby, parent, at(day, 8))
    world.comment(baby, consultant, at(day, 9))
    world.comment(baby, consultant, at(day, 10))
    world.question(baby, parent, at(day, 11))
    world.db.commit()
    assert counts(day) == (1, 2, 2, 1, 2, 1, 1)
    # Ending the sleep later isn't an interaction: only creating a row is counted.
    sleep.end_at = at(days_ago(2), 6)
    sleep.ended_by_id = consultant.id
    world.db.commit()
    assert counts(days_ago(2)) == (0, 0, 2, 0, 0, 0, 0)


@needs_postgres
def test_the_seven_day_count_holds_a_person_for_seven_days(world: World) -> None:
    """Active on day 1 only: counted on days 1 to 7, not on day 8."""
    day1 = days_ago(20)
    world.sleep(world.baby(), world.person(days_ago(30)), at(day1))
    world.db.commit()
    rows = InteractionSource(superuser()).rows(day1 - timedelta(days=1), day1 + timedelta(days=8))
    assert [(r.active_people, r.active_people_7d) for r in rows] == [
        (0, 0),  # the day before
        (1, 1),  # day 1
        *[(0, 1)] * 6,  # days 2 to 7
        (0, 0),  # day 8
        (0, 0),
    ]
    # The same when a run starts in the middle of those days: the 6 days before the
    # first day asked are read too.
    assert counts(day1 + timedelta(days=6))[2] == 1
    assert counts(day1 + timedelta(days=7))[2] == 0


@needs_postgres
def test_the_seven_day_count_counts_a_person_once(world: World) -> None:
    baby, one, other = world.baby(), world.person(days_ago(30)), world.person(days_ago(30))
    for n in (9, 8, 7):
        world.sleep(baby, one, at(days_ago(n)))
    world.comment(baby, other, at(days_ago(8)))
    world.db.commit()
    assert [counts(days_ago(n))[1:3] for n in (9, 8, 7, 6)] == [(1, 1), (2, 2), (1, 2), (0, 2)]


@needs_postgres
def test_a_day_is_the_utc_day_not_the_sleep_day(world: World) -> None:
    """23:59 UTC and 00:01 UTC are different days (the 07:00 sleep day would join them)."""
    baby, person = world.baby(), world.person(days_ago(30))
    world.sleep(baby, person, at(days_ago(6), 23, 59))
    world.sleep(baby, person, at(days_ago(5), 0, 1))
    world.question(baby, person, at(days_ago(6), 23, 59))
    world.question(baby, person, at(days_ago(5), 0, 1), step="fallback")
    world.db.commit()
    assert counts(days_ago(6)) == (0, 1, 1, 1, 0, 1, 1)
    assert counts(days_ago(5)) == (0, 1, 1, 1, 0, 1, 1)
    assert answers(days_ago(6), days_ago(5)) == [
        (days_ago(6), "chat", 1),
        (days_ago(5), "fallback", 1),
    ]


@needs_postgres
def test_a_demo_baby_is_in_no_count_and_the_demo_account_is_nobody(world: World) -> None:
    day = days_ago(2)
    demo_parent, demo_baby = world.person(day), world.baby(demo=True)
    parent, baby = world.person(days_ago(30)), world.baby()
    world.sleep(demo_baby, demo_parent, at(day, 8))
    world.comment(demo_baby, demo_parent, at(day, 9))
    world.question(demo_baby, demo_parent, at(day, 10))
    world.sleep(baby, parent, at(day, 11))
    world.db.commit()
    # Only the real family's sleep; the demo parent is neither new nor active.
    assert counts(day) == (0, 1, 1, 1, 0, 0, 0)
    assert answers(day, day) == []
    # A real person who commented on the demo baby long ago stays out of the demo's
    # events, and (the documented limit) counts as a demo account from then on.
    world.comment(demo_baby, parent, at(days_ago(40)))
    world.db.commit()
    assert counts(day) == (0, 0, 0, 1, 0, 0, 0)


@needs_postgres
def test_an_event_of_a_deleted_account_is_an_interaction_but_not_an_active_person(
    world: World,
) -> None:
    day = days_ago(2)
    leaver, stayer, baby = world.person(day), world.person(days_ago(30)), world.baby()
    world.sleep(baby, leaver, at(day, 8))
    world.comment(baby, leaver, at(day, 9))
    world.sleep(baby, stayer, at(day, 10))
    world.db.commit()
    assert counts(day) == (1, 2, 2, 2, 1, 0, 0)
    world.db.execute(delete(User).where(User.id == leaver.id))  # the links become empty
    world.db.commit()
    assert counts(day) == (0, 1, 1, 2, 1, 0, 0)


@needs_postgres
def test_an_empty_database_gives_zeros_not_an_error(
    world: World, admin: psycopg.Connection
) -> None:
    rows = InteractionSource(superuser()).rows(days_ago(WINDOW - 1), TODAY)
    assert len(rows) == WINDOW
    assert {tuple(r.model_dump().values())[2:] for r in rows} == {NOTHING}
    assert answers(days_ago(WINDOW - 1), TODAY) == []
    assert all(r.ok for r in Collector(admin, sources(superuser())).run(TODAY))
    assert len(table(admin, "interaction_daily")) == WINDOW
    assert table(admin, "chat_answers") == []


@needs_postgres
def test_chat_answers_per_day_and_step(world: World) -> None:
    day, baby, person = days_ago(1), world.baby(), world.person(days_ago(30))
    world.question(baby, person, at(day, 8))
    world.question(baby, person, at(day, 9))
    world.question(baby, person, at(day, 10), step="emergency")
    world.answer(None, at(day, 11), "faq")  # its baby was deleted since: still an answer
    world.answer(baby, at(day, 12), "not a label!")
    world.answer(baby, at(day, 13), "a@example.test")
    world.db.commit()
    assert answers(days_ago(3), TODAY) == [
        (day, "chat", 2),
        (day, "emergency", 1),
        (day, "faq", 1),
        (day, "other", 2),  # text that isn't a label is never stored as it is
    ]


def test_a_row_whose_counts_of_people_contradict_each_other_is_refused() -> None:
    fine = {"day": TODAY, "environment": "prod", "new_signups": 0, "active_people": 1,
            "active_people_7d": 2, "sleeps_logged": 3, "comments_written": 0,
            "chat_questions": 1, "chat_askers": 1}  # fmt: skip
    InteractionRow(**fine)  # type: ignore[arg-type]
    for wrong in ({"chat_askers": 2}, {"active_people_7d": 0}, {"sleeps_logged": -1}):
        with pytest.raises(ValueError):
            InteractionRow(**{**fine, **wrong})  # type: ignore[arg-type]


# ---------- the collector: stored rows ----------


@pytest.fixture
def family(world: World) -> World:
    """A small known history: two real people, one family, a demo baby next to it."""
    parent, consultant = world.person(days_ago(3)), world.person(days_ago(2))
    world.person(days_ago(2), signed_in=False)
    baby, demo_baby, demo_parent = world.baby(), world.baby(demo=True), world.person(days_ago(3))
    world.sleep(demo_baby, demo_parent, at(days_ago(3)))
    world.question(demo_baby, demo_parent, at(days_ago(1)))
    world.sleep(baby, parent, at(days_ago(3), 8))
    world.sleep(baby, parent, at(days_ago(2), 8))
    world.comment(baby, consultant, at(days_ago(2), 9))
    world.question(baby, parent, at(days_ago(1), 10))
    world.question(baby, parent, at(days_ago(1), 11), step="fallback")
    world.db.commit()
    return world


FAMILY_ROWS = {
    days_ago(3): (1, 1, 1, 1, 0, 0, 0),
    days_ago(2): (1, 2, 2, 1, 1, 0, 0),
    days_ago(1): (0, 1, 2, 0, 0, 2, 1),
    TODAY: (0, 0, 2, 0, 0, 0, 0),
}
FAMILY_ANSWERS = [(days_ago(1), "chat", 1), (days_ago(1), "fallback", 1)]


def stored(conn: psycopg.Connection, environment: str) -> dict[date, tuple[int, ...]]:
    """The stored days of one environment that aren't all zeros."""
    return {
        row[0]: row[2:]
        for row in table(conn, "interaction_daily")
        if row[1] == environment and row[2:] != NOTHING
    }


@needs_postgres
def test_logins_made_from_the_prs_sql_run_every_query(
    family: World, readers: Readers, admin: psycopg.Connection
) -> None:
    """Done when: a login created from the PR's SQL can run every query. Row level
    security is on, so this also shows each table's policy lets the login see its rows."""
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
    first = {name: table(admin, name) for name in INTERACTION_METRICS}
    assert all(r.ok for r in Collector(admin, both).run(TODAY))
    assert {name: table(admin, name) for name in INTERACTION_METRICS} == first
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
    everything = json.dumps([table(admin, n) for n in INTERACTION_METRICS], default=str)
    with admin.cursor() as cursor:
        ids = cursor.execute(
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


@needs_postgres
@pytest.mark.parametrize("missing", sorted({*INTERACTION_TABLES, *CHAT_ANSWER_TABLES}))
def test_without_a_tables_policy_the_source_fails_and_keeps_its_rows(
    family: World, readers: Readers, admin: psycopg.Connection, missing: str
) -> None:
    """With row level security on and no policy, a grant reads zero rows without any
    error. The source must not take that for a quiet month: it fails, its rows stay."""
    production = readers.database("prod")
    Collector(admin, sources(production)).run(TODAY)
    before = {name: table(admin, name) for name in INTERACTION_METRICS}
    admin.execute(f"DROP POLICY {readers.production}_reads ON public.{missing}")
    results = Collector(admin, sources(production)).run(TODAY)
    message = f"no row-level-security policy lets this login read {missing}"
    failed = {r.name for r in results if r.error == message}
    assert failed == {
        name
        for name, tables in (
            ("user interaction (prod)", INTERACTION_TABLES),
            ("chat answers (prod)", CHAT_ANSWER_TABLES),
        )
        if missing in tables
    }
    assert {name: table(admin, name) for name in INTERACTION_METRICS} == before


# ---------- the read-only logins: what they may and may not read ----------

# The columns #383 lets the login read, and the ones next to them it must not.
GRANTED = {
    "users": ("id", "created_at", "auth_id"),
    "babies": ("id", "is_demo"),
    "sleep_sessions": ("created_at", "created_by_id", "baby_id"),
    "comments": ("created_at", "author_id", "baby_id"),
    "chat_messages": ("created_at", "user_id", "baby_id", "role"),
    "llm_calls": ("step", "baby_id"),
}
REFUSED = [
    "SELECT email FROM users",
    "SELECT display_name FROM users",
    "SELECT * FROM users",
    "SELECT name FROM babies",
    "SELECT birth_date FROM babies",
    "SELECT created_by_id FROM babies",
    "SELECT start_at FROM sleep_sessions",
    "SELECT end_at FROM sleep_sessions",
    "SELECT notes FROM sleep_sessions",
    "SELECT id FROM sleep_sessions",
    "SELECT body FROM comments",
    "SELECT * FROM comments",
    "SELECT content FROM chat_messages",
    "SELECT summary FROM chat_messages",
    "SELECT user_id FROM llm_calls",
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
    "CREATE VIEW public.leak AS SELECT id FROM users",
    "ALTER TABLE users DISABLE ROW LEVEL SECURITY",
]


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_logins_read_the_granted_columns_and_see_the_rows(
    family: World, readers: Readers, environment: str
) -> None:
    with readers.connect(readers.role(environment)) as conn:
        for name, columns in GRANTED.items():
            row = conn.execute(f"SELECT count(*) FROM (SELECT {', '.join(columns)} FROM {name}) t")
            assert row.fetchone() != (0,), name


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
@pytest.mark.parametrize("statement", REFUSED)
def test_the_logins_are_refused_names_text_sleep_times_and_any_write(
    readers: Readers, environment: str, statement: str
) -> None:
    with readers.connect(readers.role(environment)) as conn:
        # Its sessions start read-only; switching that off must not help it either.
        conn.execute("SET default_transaction_read_only = off")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute(statement)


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
def test_the_check_query_knows_the_new_columns_and_still_finds_a_leak(
    readers: Readers, admin: psycopg.Connection, environment: str
) -> None:
    Collector(admin, []).run(TODAY)
    with readers.connect(readers.owner) as conn:
        assert conn.execute(readers.check_query(environment)).fetchall() == []
    role = readers.role(environment)
    admin.execute(f"GRANT SELECT (email) ON public.users TO {role}")
    admin.execute(f"GRANT SELECT (start_at) ON public.sleep_sessions TO {role}")
    admin.execute(f"GRANT SELECT ON public.baby_members TO {role}")
    found = admin.execute(readers.check_query(environment)).fetchall()
    assert ("public", "users", "email", "SELECT") in found
    assert ("public", "sleep_sessions", "start_at", "SELECT") in found
    assert {row[2] for row in found if row[1] == "baby_members"} >= {"user_id", "baby_id"}
    assert len(found) == 2 + len([r for r in found if r[1] == "baby_members"])


# ---------- adding the rights to a login that #382's SQL already made ----------

# What #382's SQL ran (PR #397, as merged): the state of a project where Yotam already
# ran it. Kept here as text because the files now hold #383's rights too.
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


@dataclass
class OldReaders:
    """Logins as #382 left them (``names``), next to logins made from today's full SQL."""

    names: Readers
    full: Readers


@pytest.fixture
def old_readers(readers: Readers, admin: psycopg.Connection) -> Iterator[OldReaders]:
    names = reader_names(admin)  # a second owner; the tables become its own
    verifier = scram_sha256_verifier(names.password)
    try:
        with names.connect(names.owner) as conn:
            for environment in ("prod", "dev"):
                sql = SLICE_4_SQL[environment].replace("<verifier>", verifier)
                conn.execute(sql.replace(READER_ROLE, names.role(environment)).encode())
        yield OldReaders(names=names, full=readers)
    finally:
        # The tables go back to the first owner, so that ``readers`` can tidy up after.
        admin.execute(f"REASSIGN OWNED BY {names.owner} TO {readers.owner}")
        drop_readers(admin, names)


def rights(admin: psycopg.Connection, role: str) -> dict[str, list[tuple[Any, ...]]]:
    """Everything a login was given: column rights, table rights, policies, settings."""
    queries = {
        "columns": "SELECT table_name, column_name, privilege_type "
        "FROM information_schema.column_privileges WHERE grantee = %s ORDER BY 1, 2, 3",
        "tables": "SELECT table_name, privilege_type "
        "FROM information_schema.table_privileges WHERE grantee = %s ORDER BY 1, 2",
        "policies": "SELECT tablename, cmd, qual FROM pg_policies "
        "WHERE %s = ANY (roles) ORDER BY 1",
        "settings": "SELECT unnest(rolconfig) FROM pg_roles WHERE rolname = %s ORDER BY 1",
    }
    return {what: admin.execute(query, (role,)).fetchall() for what, query in queries.items()}


def add_sql(environment: str, role: str) -> bytes:
    return reader_add_sql(environment).replace(READER_ROLE, role).encode()  # type: ignore[arg-type]


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_add_sql_brings_an_existing_login_to_exactly_the_full_sqls_rights(
    family: World, old_readers: OldReaders, admin: psycopg.Connection, environment: str
) -> None:
    """Given a project where #382's SQL was run, when Yotam runs the ``--add`` SQL (twice,
    by mistake), then the login has exactly the rights of one made from the full SQL, its
    password is unchanged, and the check query at the end returns no rows."""
    old, full = old_readers.names.role(environment), old_readers.full.role(environment)
    assert rights(admin, old) != rights(admin, full)
    # Before the SQL is run the new sources fail (and say why); nothing is written.
    database = old_readers.names.database(environment)
    before_add = Collector(admin, sources(database)).run(TODAY)
    assert [r.error for r in before_add] == [
        "no row-level-security policy lets this login read users",
        "no row-level-security policy lets this login read babies",
    ]
    assert stored(admin, environment) == {}
    (before,) = admin.execute("SELECT rolpassword FROM pg_authid WHERE rolname = %s", (old,))
    with old_readers.names.connect(old_readers.names.owner) as conn:
        for _ in range(2):
            with conn.cursor() as cursor:
                cursor.execute(add_sql(environment, old))
                while cursor.nextset():  # the last result is the check query's
                    pass
                assert cursor.fetchall() == []
    assert rights(admin, old) == rights(admin, full)
    assert (
        admin.execute("SELECT rolpassword FROM pg_authid WHERE rolname = %s", (old,)).fetchone()
        == before
    )
    # ...and the collector's queries run with it.
    assert all(r.ok for r in Collector(admin, sources(database)).run(TODAY))
    assert stored(admin, environment) == FAMILY_ROWS


@needs_postgres
def test_the_add_sql_stops_and_changes_nothing_where_the_login_is_missing(
    readers: Readers, admin: psycopg.Connection
) -> None:
    missing = f"{READER_ROLE}_none_{uuid.uuid4().hex[:8]}"
    with (
        readers.connect(readers.owner) as conn,
        pytest.raises(psycopg.errors.RaiseException, match="run the full SQL"),
    ):
        conn.execute(add_sql("prod", missing))
    assert not role_exists(admin, missing)
    assert admin.execute(
        "SELECT count(*) FROM pg_policies WHERE policyname = %s", (f"{missing}_reads",)
    ).fetchone() == (0,)


@needs_postgres
@pytest.mark.parametrize("environment", ["prod", "dev"])
def test_the_removal_sql_also_works_where_the_new_rights_were_never_added(
    old_readers: OldReaders, admin: psycopg.Connection, environment: str
) -> None:
    role = old_readers.names.role(environment)
    removal = READER_REMOVE_SQL[environment].read_text().replace(READER_ROLE, role)  # type: ignore[index]
    with old_readers.names.connect(old_readers.names.owner) as conn:
        for statement in removal[: removal.index(READER_CHECK_MARKER)].split(";"):
            lines = [x for x in statement.splitlines() if x.strip() and not x.startswith("--")]
            if lines:
                conn.execute("\n".join(lines).encode())
        assert conn.execute(removal[removal.index(READER_CHECK_MARKER) :].encode()).fetchall() == []
    assert not role_exists(admin, role)


def run_lines(sql: str, word: str) -> list[str]:
    """The statements of ``sql`` (before its check query) that start with ``word``."""
    end = sql.index(READER_CHECK_MARKER) if READER_CHECK_MARKER in sql else len(sql)
    body = "\n".join(line for line in sql[:end].splitlines() if not line.startswith("--"))
    return [" ".join(s.split()) for s in body.split(";") if s.strip().startswith(word)]


def test_the_add_sql_grants_what_the_issue_lists_and_the_full_files_hold_the_same() -> None:
    add = READER_ADD_SQL.read_text()
    grants = run_lines(add, "GRANT")
    assert grants == [
        f"GRANT SELECT ({', '.join(columns)}) ON public.{name} TO metrics_reader"
        for name, columns in GRANTED.items()
    ]
    new_tables = [name for name in GRANTED if name != "llm_calls"]
    policy = (
        "CREATE POLICY metrics_reader_reads ON public.{} FOR SELECT TO metrics_reader USING (true)"
    )
    assert run_lines(add, "CREATE") == [policy.format(name) for name in new_tables]
    assert run_lines(add, "DROP") == [
        f"DROP POLICY IF EXISTS metrics_reader_reads ON public.{name}" for name in new_tables
    ]
    # Nothing else runs: no login, no password, no other kind of statement.
    assert "CREATE ROLE" not in add and "PASSWORD" not in add and "ALTER" not in add
    for environment in ("prod", "dev"):
        full = READER_SQL[environment].read_text()  # type: ignore[index]
        assert run_lines(full, "GRANT")[-len(grants) :] == grants
        assert run_lines(full, "CREATE POLICY")[-len(new_tables) :] == [
            policy.format(name) for name in new_tables
        ]
        # The removal SQL covers every table that has a policy or a grant.
        removal = READER_REMOVE_SQL[environment].read_text()  # type: ignore[index]
        for name in GRANTED:
            assert f"ON public.{name} FROM metrics_reader" in removal
            drop = rf"DROP POLICY (IF EXISTS )?metrics_reader_reads ON public\.{name};"
            assert re.search(drop, removal)


def test_the_command_prints_the_add_sql_without_a_password() -> None:
    for environment, project in (("prod", "PRODUCTION"), ("dev", "STAGING")):
        result = CliRunner().invoke(cli.app, ["metrics-reader-sql", environment, "--add"])
        assert result.exit_code == 0
        assert result.stdout.strip() == reader_add_sql(environment).strip()  # type: ignore[arg-type]
        assert result.stdout.count(READER_CHECK_MARKER) == 1
        assert "('users', 'auth_id')" in result.stdout.split(READER_CHECK_MARKER)[1]
        assert ("('chat_traces', 'error')" in result.stdout) == (environment == "dev")
        assert project in result.stderr
        assert "SCRAM-SHA-256" not in result.output and "Keep this password" not in result.output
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
    assert prod["Chat questions in this period"] == [(2,)]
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
        (days_ago(1), 0, 0, 2),
        (TODAY, 0, 0, 0),
    ]
    assert last_days(prod["Chat: questions and people who asked, per day"])[2] == (
        days_ago(1),
        2,
        1,
    )
    day = datetime.combine(days_ago(1), datetime.min.time())
    assert prod["Chat answers per day, by step"] == [(day, "chat", 1), (day, "fallback", 1)]

    dev = results("dev")
    assert dev["Chat questions in this period"] == [(0,)]
    assert dev["Chat answers per day, by step"] == []
    assert dev["Sleeps logged in this period"] == [(2,)]
    # The parent's only activity on the last days was chat, so the 7-day count still
    # holds them (the sleep of 3 days ago).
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
