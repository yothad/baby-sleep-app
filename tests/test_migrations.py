"""Migrations on a database that has data: nothing may be lost going up or down.

SQLite can't change most columns in place, so Alembic's batch mode copies a table,
drops the old one and renames the copy. If foreign keys were on, that drop would
cascade and delete every child row (members, sleeps, stats): QA found exactly that
for c51da4fd6bed in PR #63.

``test_every_migration_keeps_rows_going_down_and_up`` is generic: it fills a database
at head with synthetic data, then steps down ONE revision at a time to the base, and at
each step goes back up that one revision and down again, checking that every table
that exists on both sides of the step keeps all its rows. Then it climbs back to head
one revision at a time. Every future migration is covered without editing this file.

Runs on SQLite by default, and on Postgres with TEST_DATABASE_URL (CI does both; that
database's public schema is wiped, so only a local database is accepted).
"""

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, inspect, make_url, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.db import make_engine
from baby_sleep.devtools import add_fake_days, ensure_app_user
from baby_sleep.models import (
    AccountType,
    BabyMember,
    ChatRequest,
    ChatRequestStatus,
    Role,
    User,
)
from baby_sleep.sleepstats.fake import Profile

ROOT = Path(__file__).resolve().parents[1]
# Tables the synthetic data must fill at head, so the test really moves rows around.
FILLED = ("users", "babies", "baby_members", "sleep_sessions", "sleep_daily_stats")


def _alembic(url: str) -> Config:
    """An Alembic config pointed at ``url`` (env.py reads ``-x url=...``), without
    alembic.ini's logging setup, which would take over pytest's logging."""
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={url}"]})()  # type: ignore[assignment]
    return cfg


@pytest.fixture
def db_url(tmp_path: Path) -> Iterator[str]:
    pg = os.environ.get("TEST_DATABASE_URL")
    if not pg:
        yield f"sqlite:///{tmp_path}/m.db"
        return
    url = Settings(database_url=pg).database_url
    # DROP SCHEMA wipes everything, so only ever on a local test database.
    host = make_url(url).host
    if host not in ("localhost", "127.0.0.1", "::1"):
        pytest.fail(f"TEST_DATABASE_URL must be a local database, not {host}")
    engine = make_engine(url)

    def wipe() -> None:
        with engine.begin() as c:
            c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))

    wipe()
    yield url
    wipe()  # leave it empty for the other tests, which create tables from the models
    engine.dispose()


def _counts(engine: Engine) -> dict[str, int]:
    """Rows in every app table that exists right now (not Alembic's own bookkeeping)."""
    tables = [t for t in inspect(engine).get_table_names() if t != "alembic_version"]
    with engine.connect() as c:
        return {t: c.execute(text(f'SELECT count(*) FROM "{t}"')).scalar_one() for t in tables}  # noqa: S608


def _same_rows(before: dict[str, int], after: dict[str, int], step: str) -> None:
    """Every table present before and after ``step`` has the same number of rows."""
    lost = {t: (before[t], after[t]) for t in before.keys() & after.keys() if before[t] != after[t]}
    assert not lost, f"{step} changed row counts (before, after): {lost}"


def _fill(engine: Engine) -> None:
    """Two families' worth of synthetic data at head: babies, members, sleeps, stats."""
    with Session(engine) as db:
        now = datetime.combine(date.today() - timedelta(days=1), time(9), tzinfo=UTC)
        for i in range(2):
            user, baby = ensure_app_user(
                db, f"parent{i}@x.com", f"Parent {i}", None, date.today() - timedelta(days=200)
            )
            add_fake_days(db, baby, user, 5, Profile.NORMAL, seed=i, now=now)
        cons = User(email="c@x.com", display_name="C", account_type=AccountType.CONSULTANT)
        db.add(cons)
        db.flush()
        db.add(BabyMember(baby_id=baby.id, user_id=cons.id, role=Role.CONSULTANT))
        db.commit()


def test_every_migration_keeps_rows_going_down_and_up(db_url: str) -> None:
    cfg = _alembic(db_url)
    chain = list(ScriptDirectory.from_config(cfg).walk_revisions())  # head first
    assert len({r.revision for r in chain if not r.nextrev}) == 1, "more than one head"
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        at_head = _counts(engine)
        assert all(at_head[t] for t in FILLED), at_head  # the data really is there

        with engine.connect() as c:  # c51da4fd6bed's column: false for existing babies
            flags = c.execute(text("SELECT is_demo FROM babies")).scalars().all()
        assert [bool(f) for f in flags] == [False, False]

        for rev in chain:  # down one revision at a time, head -> base
            below = rev.down_revision or "base"
            assert isinstance(below, str), "merge revisions aren't expected here"
            upper = _counts(engine)
            command.downgrade(cfg, below)
            lower = _counts(engine)
            _same_rows(upper, lower, f"downgrade {rev.revision} -> {below}")
            command.upgrade(cfg, rev.revision)  # and back up this one step, with data
            _same_rows(lower, _counts(engine), f"upgrade {below} -> {rev.revision}")
            command.downgrade(cfg, below)

        assert _counts(engine) == {}  # at base: no app tables left
        for rev in reversed(chain):  # and back to head one revision at a time
            command.upgrade(cfg, rev.revision)
        assert set(_counts(engine)) == set(at_head)  # the same tables as at the start
    finally:
        engine.dispose()


def test_chat_request_question_id_is_add_only(db_url: str) -> None:
    """0f4a934e7a08 (#93) adds chat_requests.question_message_id: an existing request row
    survives down and up, comes back with null (nothing is backfilled, the replay falls
    back to finding the question by time), and Postgres keeps row level security on."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        with Session(engine) as db:
            user = db.scalars(select(User).where(User.email == "parent0@x.com")).one()
            baby_id = db.scalars(
                select(BabyMember.baby_id).where(BabyMember.user_id == user.id)
            ).first()
            assert baby_id is not None
            db.add(
                ChatRequest(
                    user_id=user.id,
                    baby_id=baby_id,
                    request_id=uuid.uuid4(),
                    question_hash="0" * 64,
                    status=ChatRequestStatus.DONE,
                )
            )
            db.commit()

        def columns() -> set[str]:
            return {c["name"] for c in inspect(engine).get_columns("chat_requests")}

        command.downgrade(cfg, "05bd2f33beb8")
        assert "question_message_id" not in columns()
        command.upgrade(cfg, "0f4a934e7a08")
        assert "question_message_id" in columns()
        with engine.connect() as c:
            rows = c.execute(text("SELECT question_message_id FROM chat_requests")).all()
            assert [r[0] for r in rows] == [None]
            if engine.dialect.name == "postgresql":
                rls = c.execute(
                    text("SELECT relrowsecurity FROM pg_class WHERE relname = 'chat_requests'")
                ).scalar_one()
                assert rls is True
        fks = inspect(engine).get_foreign_keys("chat_requests")
        assert any(
            fk["constrained_columns"] == ["question_message_id"]
            and fk["referred_table"] == "chat_messages"
            and fk["options"].get("ondelete") == "SET NULL"
            for fk in fks
        ), fks
    finally:
        engine.dispose()


TAGS_REV, BEFORE_TAGS = "78a46aac8a81", "0f4a934e7a08"


def test_sleep_tags_columns_are_add_only(db_url: str) -> None:
    """78a46aac8a81 (#21) adds sleep_sessions.fell_asleep_where / fell_asleep_how with a
    CHECK on the allowed values. Going down and up keeps every sleep and the table's
    indexes (SQLite rebuilds the table in batch mode), existing sleeps come back with no
    tags (nothing to backfill), unknown values are refused by the database, and Postgres
    keeps row level security on."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        with engine.begin() as c:  # one sleep with tags, set at head
            c.execute(
                text(
                    "UPDATE sleep_sessions SET fell_asleep_where = 'crib', "
                    "fell_asleep_how = 'on_their_own' WHERE id = "
                    "(SELECT id FROM sleep_sessions ORDER BY start_at LIMIT 1)"
                )
            )
        sleeps = _counts(engine)["sleep_sessions"]

        def columns() -> set[str]:
            return {c["name"] for c in inspect(engine).get_columns("sleep_sessions")}

        def indexes() -> set[str]:
            return {str(i["name"]) for i in inspect(engine).get_indexes("sleep_sessions")}

        def one_open_index_sql() -> str:
            """The one-open-sleep index as the database stores it: its WHERE must survive
            SQLite's table rebuild, or a baby could have two running sleeps."""
            sql = (
                "SELECT indexdef FROM pg_indexes WHERE indexname = :n"
                if engine.dialect.name == "postgresql"
                else "SELECT sql FROM sqlite_master WHERE name = :n"
            )
            with engine.connect() as c:
                found = c.execute(text(sql), {"n": "uq_sleep_sessions_one_open_per_baby"})
                return str(found.scalar_one())

        def assert_partial_unique(definition: str) -> None:
            normal = " ".join(definition.replace('"', "").split()).upper()
            assert normal.startswith("CREATE UNIQUE INDEX"), definition
            assert "WHERE" in normal and "END_AT IS NULL" in normal, definition

        indexes_at_head = indexes()
        assert_partial_unique(one_open_index_sql())
        assert {"ix_sleep_sessions_baby_start", "uq_sleep_sessions_one_open_per_baby"} <= (
            indexes_at_head
        )

        command.downgrade(cfg, BEFORE_TAGS)
        assert not {"fell_asleep_where", "fell_asleep_how"} & columns()
        assert _counts(engine)["sleep_sessions"] == sleeps
        assert indexes() == indexes_at_head
        assert_partial_unique(one_open_index_sql())

        command.upgrade(cfg, TAGS_REV)
        assert {"fell_asleep_where", "fell_asleep_how"} <= columns()
        assert indexes() == indexes_at_head
        assert_partial_unique(one_open_index_sql())
        checks = {str(ck["name"]) for ck in inspect(engine).get_check_constraints("sleep_sessions")}
        assert {
            "ck_sleep_sessions_fell_asleep_where",
            "ck_sleep_sessions_fell_asleep_how",
            "ck_sleep_sessions_end_after_start",
        } <= checks, checks
        with engine.connect() as c:
            tags = c.execute(
                text("SELECT fell_asleep_where, fell_asleep_how FROM sleep_sessions")
            ).all()
            assert len(tags) == sleeps and set(tags) == {(None, None)}  # no backfill
            if engine.dialect.name == "postgresql":
                rls = c.execute(
                    text("SELECT relrowsecurity FROM pg_class WHERE relname = 'sleep_sessions'")
                ).scalar_one()
                assert rls is True

        for column, bad in (("fell_asleep_where", "sofa"), ("fell_asleep_how", "fed")):
            with pytest.raises(IntegrityError), engine.begin() as c:
                c.execute(text(f"UPDATE sleep_sessions SET {column} = :v"), {"v": bad})  # noqa: S608
        with engine.begin() as c:  # allowed values are fine
            for good in ("breast", "bottle", "rocked"):
                c.execute(text("UPDATE sleep_sessions SET fell_asleep_how = :v"), {"v": good})
    finally:
        engine.dispose()
