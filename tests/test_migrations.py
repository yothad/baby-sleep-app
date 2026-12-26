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

import logging
import os
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, String, Uuid, column, inspect, make_url, select, table, text, update
from sqlalchemy import Enum as SAEnum
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.db import make_engine
from baby_sleep.devtools import add_fake_days, ensure_app_user
from baby_sleep.models import (
    AccountType,
    Baby,
    BabyMember,
    ChatRequest,
    ChatRequestStatus,
    Role,
    User,
    UTCDateTime,
)
from baby_sleep.sleepstats.fake import Profile
from tests.helpers import ROOT

# Tables the synthetic data must fill at head, so the test really moves rows around.
FILLED = ("users", "babies", "baby_members", "sleep_sessions", "sleep_daily_stats")


def _alembic(url: str) -> Config:
    """An Alembic config pointed at ``url`` (env.py reads ``-x url=...``), without
    alembic.ini's logging setup, which would take over pytest's logging."""
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={url}"]})()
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
            # A schema made by CREATE SCHEMA has no rights for anyone but its owner, while
            # the `public` schema of a real database (and of Supabase) lets every login
            # look inside it. Without this line the database is left unlike a real one
            # for every later test of this worker: the tests of the project-metrics logins
            # (non-superusers) were then refused on `public` itself (#382).
            c.execute(text("GRANT USAGE ON SCHEMA public TO PUBLIC"))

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


def test_sleep_end_reason_backfill_and_round_trip(db_url: str) -> None:
    """3cbada8c26ac (#29) adds sleep_sessions.end_reason and fills existing rows from how
    they were logged: typed in -> manual; WAKE UP (ended_by set) -> button; a button sleep
    ended without ended_by (an end typed in an edit) -> manual; open -> NULL. It survives
    down and up (refilled by the same rule), and code from before the column (a deploy
    window, a Render rollback) can still end a sleep without it: no check yet (PR #157).

    Rows are read and written through explicit columns, never the ORM model, so a later
    migration adding columns doesn't break this test. #154's named CHECKs survive
    SQLite's table rebuilds both ways."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)  # synthetic sleeps from devtools (typed in), with the head models
        command.downgrade(cfg, "78a46aac8a81")  # then the rows as the old schema had them
        start = datetime(2026, 11, 1, 10, tzinfo=UTC)
        hour = timedelta(hours=1)
        with engine.begin() as c:
            baby_id, user_id = c.execute(
                text("SELECT baby_id, user_id FROM baby_members LIMIT 1")
            ).one()
            ids = {k: uuid.uuid4() for k in ("wake_up", "edited_end", "typed", "open")}
            rows = [
                ("wake_up", "button", start, start + hour, user_id),
                ("edited_end", "button", start - 3 * hour, start - 2 * hour, None),
                ("typed", "manual", start - 5 * hour, start - 4 * hour, user_id),
                ("open", "button", start + 2 * hour, None, None),
            ]
            # The old table, with only the columns this revision has (the app's types, so
            # ids and times are stored as each database expects).
            old = table(
                "sleep_sessions",
                *(column(n, Uuid()) for n in ("id", "baby_id", "ended_by_id")),
                *(
                    column(n, UTCDateTime())
                    for n in ("start_at", "end_at", "created_at", "updated_at")
                ),
                column("source", SAEnum("button", "manual", name="sleep_source")),
            )
            c.execute(
                old.insert(),
                [
                    {
                        "id": ids[key],
                        "baby_id": uuid.UUID(str(baby_id)),
                        "start_at": s,
                        "end_at": e,
                        "source": source,
                        "ended_by_id": uuid.UUID(str(ender)) if ender else None,
                        "created_at": s,
                        "updated_at": s,
                    }
                    for key, source, s, e, ender in rows
                ],
            )

        def reasons() -> dict[str, str | None]:
            now = table("sleep_sessions", column("id", Uuid()), column("end_reason", String()))
            with engine.connect() as c:
                got = {i: r for i, r in c.execute(select(now.c.id, now.c.end_reason))}
            return {k: got[v] for k, v in ids.items()}

        def columns() -> set[str]:
            return {c["name"] for c in inspect(engine).get_columns("sleep_sessions")}

        expected = {"wake_up": "button", "edited_end": "manual", "typed": "manual", "open": None}
        named_checks = {
            "ck_sleep_sessions_fell_asleep_where",
            "ck_sleep_sessions_fell_asleep_how",
            "ck_sleep_sessions_end_after_start",
        }

        def checks() -> set[str]:
            found = inspect(engine).get_check_constraints("sleep_sessions")
            return {str(ck["name"]) for ck in found}

        for _ in range(2):  # upgrade, then down and up again
            command.upgrade(cfg, "3cbada8c26ac")
            assert "end_reason" in columns()
            assert named_checks <= checks()  # SQLite's table rebuild keeps #154's CHECKs
            assert reasons() == expected
            with engine.connect() as c:  # the devtools rows (typed in) too
                left = c.execute(
                    text(
                        "SELECT count(*) FROM sleep_sessions WHERE (end_at IS NULL)"
                        " <> (end_reason IS NULL)"
                    )
                ).scalar_one()
                manual = c.execute(
                    text(
                        "SELECT count(*) FROM sleep_sessions WHERE source = 'manual'"
                        " AND end_reason <> 'manual'"
                    )
                ).scalar_one()
            assert (left, manual) == (0, 0)
            command.downgrade(cfg, "78a46aac8a81")
            assert "end_reason" not in columns()
            assert named_checks <= checks()
            if engine.dialect.name == "postgresql":
                with engine.connect() as c:
                    assert (
                        c.execute(
                            text("SELECT count(*) FROM pg_type WHERE typname = 'sleep_end_reason'")
                        ).scalar_one()
                        == 0
                    )

        command.upgrade(cfg, "3cbada8c26ac")
        with engine.begin() as c:  # old code's WAKE UP: sets end_at, knows no end_reason
            c.execute(update(old).where(old.c.id == ids["open"]).values(end_at=start + 3 * hour))
        assert reasons()["open"] is None
    finally:
        engine.dispose()


PROMPTS_REV, BEFORE_PROMPTS = "9d15c4e74b9a", "3cbada8c26ac"


def test_prompt_columns_and_table_are_add_only(db_url: str) -> None:
    """9d15c4e74b9a (#30) adds sleep_sessions.reviewed_at (existing rows NULL: their
    automatic stops are asked about once) and the prompt_dismissals table, with its CHECK on
    the kinds, its unique (baby, kind, gap) and, on Postgres, row level security. Down
    removes both and keeps every sleep (and #154's CHECKs); up again works.

    Rows are written through explicit SQL, never the ORM model, so a later migration adding
    columns doesn't break this test."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)

        def columns() -> set[str]:
            return {c["name"] for c in inspect(engine).get_columns("sleep_sessions")}

        def tables() -> set[str]:
            return set(inspect(engine).get_table_names())

        def count(sql: str) -> int:
            with engine.connect() as c:
                return int(c.execute(text(sql)).scalar_one())

        sleeps = count("SELECT count(*) FROM sleep_sessions")
        assert sleeps > 0
        assert count("SELECT count(*) FROM sleep_sessions WHERE reviewed_at IS NOT NULL") == 0
        command.downgrade(cfg, BEFORE_PROMPTS)
        assert "reviewed_at" not in columns() and "prompt_dismissals" not in tables()
        assert count("SELECT count(*) FROM sleep_sessions") == sleeps
        checks = {str(ck["name"]) for ck in inspect(engine).get_check_constraints("sleep_sessions")}
        assert {
            "ck_sleep_sessions_fell_asleep_where",
            "ck_sleep_sessions_end_after_start",
        } <= checks
        command.upgrade(cfg, PROMPTS_REV)
        assert "reviewed_at" in columns() and "prompt_dismissals" in tables()
        assert count("SELECT count(*) FROM sleep_sessions") == sleeps

        with engine.connect() as c:
            baby_id, user_id = c.execute(
                text("SELECT baby_id, user_id FROM baby_members LIMIT 1")
            ).one()
        dismissals = table(
            "prompt_dismissals",
            *(column(n, Uuid()) for n in ("id", "baby_id", "dismissed_by_id")),
            column("kind", String()),
            column("gap_key", String()),
            column("dismissed_at", UTCDateTime()),
        )

        def insert(kind: str, gap: str) -> None:
            with engine.begin() as c:
                c.execute(
                    dismissals.insert().values(
                        id=uuid.uuid4(),
                        baby_id=uuid.UUID(str(baby_id)),
                        dismissed_by_id=uuid.UUID(str(user_id)),
                        kind=kind,
                        gap_key=gap,
                        dismissed_at=datetime(2026, 12, 7, 8, tzinfo=UTC),
                    )
                )

        insert("missing_night", "2026-12-06")
        insert("forgot_sleep", "2026-12-06")  # another kind, same key: fine
        with pytest.raises(IntegrityError):
            insert("missing_night", "2026-12-06")  # the same question twice
        with pytest.raises(IntegrityError):
            insert("not_a_kind", "x")
        assert count("SELECT count(*) FROM prompt_dismissals") == 2
        if engine.dialect.name == "postgresql":
            rls = count(
                "SELECT CASE WHEN relrowsecurity THEN 1 ELSE 0 END FROM pg_class"
                " WHERE relname = 'prompt_dismissals'"
            )
            assert rls == 1
        fks = inspect(engine).get_foreign_keys("prompt_dismissals")
        ondelete = {fk["referred_table"]: fk["options"].get("ondelete") for fk in fks}
        assert ondelete == {"babies": "CASCADE", "users": "SET NULL"}
    finally:
        engine.dispose()


UNREAD_REV, BEFORE_UNREAD = "8dfc8ba11f56", "9d15c4e74b9a"


def test_unread_comments_backfill_and_round_trip(db_url: str) -> None:
    """8dfc8ba11f56 (#20) adds baby_members.comments_seen_at and the comment_reads table.
    Existing members are filled with the time the migration runs (so nobody sees the old
    comments as new after the deploy) and the column is then NOT NULL; every member
    survives down and up; comment_reads keeps its two partial unique indexes (one marker
    per member and thread) and, on Postgres, row level security."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        members = _counts(engine)["baby_members"]
        assert members >= 3

        def columns(name: str) -> dict[str, bool]:
            return {c["name"]: c["nullable"] for c in inspect(engine).get_columns(name)}

        for _ in range(2):  # down and up twice: the second time with the column refilled
            command.downgrade(cfg, BEFORE_UNREAD)
            assert "comments_seen_at" not in columns("baby_members")
            assert "comment_reads" not in inspect(engine).get_table_names()
            assert _counts(engine)["baby_members"] == members
            before = datetime.now(UTC)
            command.upgrade(cfg, UNREAD_REV)
            after = datetime.now(UTC)
            assert columns("baby_members")["comments_seen_at"] is False  # NOT NULL
            seen_col = table("baby_members", column("comments_seen_at", UTCDateTime()))
            with engine.connect() as c:
                seen = c.execute(select(seen_col.c.comments_seen_at)).scalars().all()
            assert len(seen) == members
            assert all(before - timedelta(seconds=1) <= s <= after for s in seen), seen

        uniques = {
            str(i["name"]): i["column_names"]
            for i in inspect(engine).get_indexes("comment_reads")
            if i["unique"]
        }
        assert uniques == {
            "uq_comment_reads_member_general": ["member_id"],
            "uq_comment_reads_member_sleep": ["member_id", "sleep_session_id"],
        }
        plain = {str(i["name"]) for i in inspect(engine).get_indexes("comment_reads")}
        assert "ix_comment_reads_member_id" in plain, plain
        if engine.dialect.name == "postgresql":
            with engine.connect() as c:
                rls = c.execute(
                    text("SELECT relrowsecurity FROM pg_class WHERE relname = 'comment_reads'")
                ).scalar_one()
            assert rls is True
    finally:
        engine.dispose()


SEEN_DEFAULT_REV, BEFORE_SEEN_DEFAULT = "9608866f05a9", "8dfc8ba11f56"


def test_comments_seen_at_has_a_database_default(db_url: str) -> None:
    """9608866f05a9 (#266) gives baby_members.comments_seen_at a database default (now).
    Code that doesn't know the column (v0.2.1, after a Render rollback) inserts members
    without it; that insert must work, with the column set to about now and still NOT NULL.
    Down removes only the default (the column and its values stay); up puts it back."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        members = table(
            "baby_members",
            column("id", Uuid()),
            column("baby_id", Uuid()),
            column("user_id", Uuid()),
            column("role", SAEnum("parent", "consultant", name="member_role")),
            column("created_at", UTCDateTime()),
            column("updated_at", UTCDateTime()),
            column("comments_seen_at", UTCDateTime()),
        )
        with Session(engine) as db:
            baby_id = db.scalars(select(BabyMember.baby_id)).first()
            assert baby_id is not None

        def add_member_like_v021() -> uuid.UUID:
            """A new user, then a baby_members row with only the columns v0.2.1 knows."""
            with Session(engine) as db:
                user = User(email=f"{uuid.uuid4().hex}@x.com", display_name="New")
                db.add(user)
                db.commit()
                user_id = user.id
            member_id = uuid.uuid4()
            now = datetime.now(UTC)
            with engine.begin() as c:
                c.execute(
                    members.insert().values(
                        id=member_id,
                        baby_id=baby_id,
                        user_id=user_id,
                        role="consultant",
                        created_at=now,
                        updated_at=now,
                    )
                )
            return member_id

        def seen_at(member_id: uuid.UUID) -> datetime:
            with engine.connect() as c:
                seen: datetime = c.execute(
                    select(members.c.comments_seen_at).where(members.c.id == member_id)
                ).scalar_one()
                return seen

        def nullable() -> bool:
            cols = {c["name"]: c for c in inspect(engine).get_columns("baby_members")}
            return bool(cols["comments_seen_at"]["nullable"])

        before = datetime.now(UTC)
        new_id = add_member_like_v021()
        after = datetime.now(UTC)
        # CURRENT_TIMESTAMP on SQLite has whole seconds only, hence the one-second leeway.
        assert before - timedelta(seconds=1) <= seen_at(new_id) <= after + timedelta(seconds=1)
        assert nullable() is False

        count = _counts(engine)["baby_members"]
        command.downgrade(cfg, BEFORE_SEEN_DEFAULT)
        assert _counts(engine)["baby_members"] == count
        assert nullable() is False  # the column and NOT NULL stay; only the default goes
        with pytest.raises(IntegrityError):
            add_member_like_v021()
        command.upgrade(cfg, SEEN_DEFAULT_REV)
        add_member_like_v021()
        assert _counts(engine)["baby_members"] == count + 1
    finally:
        engine.dispose()


CHECK_REV, BEFORE_CHECK = "8a1ea4885878", "9608866f05a9"
END_REASON_CHECK = "ck_sleep_sessions_end_reason_iff_ended"


def test_end_reason_check_backfill_and_round_trip(
    db_url: str, caplog: pytest.LogCaptureFixture
) -> None:
    """8a1ea4885878 (#158) first fills the rows the check would refuse (left by code older
    than the end_reason column, during a deploy or after a rollback): a finished sleep
    without a reason gets 3cbada8c26ac's rule (WAKE UP -> button, else manual), an open
    sleep with a reason loses it; other rows don't change, and the counts are logged. Then
    the CHECK refuses a finished row without a reason and an open row with one. Down and
    up keep every row, the other named CHECKs and the one-open-sleep partial index.

    Rows are written through explicit columns, never the ORM model, so a later migration
    adding columns doesn't break this test."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        command.downgrade(cfg, BEFORE_CHECK)  # the schema old code could still write to
        sleeps = table(
            "sleep_sessions",
            *(column(n, Uuid()) for n in ("id", "baby_id", "ended_by_id")),
            *(column(n, UTCDateTime()) for n in ("start_at", "end_at", "created_at", "updated_at")),
            column("source", SAEnum("button", "manual", name="sleep_source")),
            column("end_reason", SAEnum("button", "manual", "auto_limit", name="sleep_end_reason")),
        )
        with engine.connect() as c:
            fill_reasons = dict(c.execute(select(sleeps.c.id, sleeps.c.end_reason)).all())
            # A baby with no open sleep, so the open row below doesn't hit the
            # one-open-sleep index.
            baby_id, user_id = c.execute(
                text(
                    "SELECT m.baby_id, m.user_id FROM baby_members m WHERE NOT EXISTS ("
                    "SELECT 1 FROM sleep_sessions s WHERE s.baby_id = m.baby_id"
                    " AND s.end_at IS NULL) LIMIT 1"
                )
            ).one()
        start = datetime(2026, 11, 1, 10, tzinfo=UTC)
        hour = timedelta(hours=1)
        # key: (source, start, end, ended_by set?, reason before)
        rows = {
            "wake_up": ("button", start, start + hour, True, None),
            "edited_end": ("button", start - 3 * hour, start - 2 * hour, False, None),
            "typed": ("manual", start - 5 * hour, start - 4 * hour, True, None),
            "auto": ("button", start - 7 * hour, start - 6 * hour, False, "auto_limit"),
            "reopened": ("button", start + 2 * hour, None, False, "button"),
        }
        ids = {k: uuid.uuid4() for k in rows}
        with engine.begin() as c:
            c.execute(
                sleeps.insert(),
                [
                    {
                        "id": ids[k],
                        "baby_id": uuid.UUID(str(baby_id)),
                        "ended_by_id": uuid.UUID(str(user_id)) if ender else None,
                        "start_at": s,
                        "end_at": e,
                        "created_at": s,
                        "updated_at": s,
                        "source": source,
                        "end_reason": reason,
                    }
                    for k, (source, s, e, ender, reason) in rows.items()
                ],
            )

        def reasons() -> dict[uuid.UUID, str | None]:
            with engine.connect() as c:
                return dict(c.execute(select(sleeps.c.id, sleeps.c.end_reason)).all())

        def checks() -> set[str]:
            found = inspect(engine).get_check_constraints("sleep_sessions")
            return {str(ck["name"]) for ck in found}

        def one_open_index_is_partial() -> bool:
            sql = (
                "SELECT indexdef FROM pg_indexes WHERE indexname = :n"
                if engine.dialect.name == "postgresql"
                else "SELECT sql FROM sqlite_master WHERE name = :n"
            )
            with engine.connect() as c:
                found = c.execute(text(sql), {"n": "uq_sleep_sessions_one_open_per_baby"})
                normal = " ".join(str(found.scalar_one()).replace('"', "").split()).upper()
            # Postgres writes the predicate in brackets: "WHERE (end_at IS NULL)".
            partial = "WHERE" in normal and "END_AT IS NULL" in normal
            return normal.startswith("CREATE UNIQUE INDEX") and partial

        other_checks = {
            "ck_sleep_sessions_end_after_start",
            "ck_sleep_sessions_fell_asleep_where",
            "ck_sleep_sessions_fell_asleep_how",
        }
        expected = {
            ids["wake_up"]: "button",
            ids["edited_end"]: "manual",
            ids["typed"]: "manual",
            ids["auto"]: "auto_limit",
            ids["reopened"]: None,
            **fill_reasons,  # the app's own rows already keep the rule: untouched
        }
        count = _counts(engine)["sleep_sessions"]

        with caplog.at_level(logging.INFO, logger="alembic.runtime.migration"):
            command.upgrade(cfg, CHECK_REV)
        logged = [r.getMessage() for r in caplog.records if "end_reason backfill" in r.message]
        assert any(m.endswith("'button': 1") for m in logged), logged
        assert any(m.endswith("'manual': 2") for m in logged), logged
        assert any(m.endswith("cleared: 1") for m in logged), logged
        assert reasons() == expected

        for _ in range(2):  # at the new revision, then after down and up again
            assert _counts(engine)["sleep_sessions"] == count
            assert {END_REASON_CHECK, *other_checks} <= checks()
            assert one_open_index_is_partial()
            for broken in (
                update(sleeps).where(sleeps.c.id == ids["typed"]).values(end_reason=None),
                update(sleeps).where(sleeps.c.id == ids["reopened"]).values(end_reason="button"),
            ):
                with pytest.raises(IntegrityError), engine.begin() as c:
                    c.execute(broken)
            assert reasons() == expected

            command.downgrade(cfg, BEFORE_CHECK)
            assert _counts(engine)["sleep_sessions"] == count
            assert END_REASON_CHECK not in checks()
            assert other_checks <= checks()
            assert one_open_index_is_partial()
            assert reasons() == expected  # the backfilled reasons stay
            command.upgrade(cfg, CHECK_REV)
    finally:
        engine.dispose()


DROP_HASH_REV, BEFORE_DROP_HASH = "d5a8e9370f6e", "8a1ea4885878"


def test_password_hash_is_dropped_and_comes_back_empty(db_url: str) -> None:
    """d5a8e9370f6e (#132) drops users.password_hash, left over from the old built-in login
    (sign-in is Supabase Auth). Up removes the column and keeps every user, the unique
    email index and the unique auth_id; down adds the column back, nullable and empty: a
    dropped value can't come back. Down and up twice, the second time with a value written
    at the old revision, so the drop is shown to take it.

    Rows are read through explicit columns, never the ORM model, which no longer has it."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        users = _counts(engine)["users"]
        assert users >= 3

        def columns() -> dict[str, bool]:
            return {c["name"]: c["nullable"] for c in inspect(engine).get_columns("users")}

        def email_index_and_auth_id_are_unique() -> bool:
            indexes = inspect(engine).get_indexes("users")
            email = [i for i in indexes if i["column_names"] == ["email"] and i["unique"]]
            uniques = inspect(engine).get_unique_constraints("users")
            auth = [u for u in uniques if u["column_names"] == ["auth_id"]]
            return bool(email) and bool(auth)

        hashes = table("users", column("password_hash", String(255)))
        for write_a_value in (False, True):
            assert "password_hash" not in columns()
            assert _counts(engine)["users"] == users
            assert email_index_and_auth_id_are_unique()

            command.downgrade(cfg, BEFORE_DROP_HASH)
            assert columns()["password_hash"] is True  # back, nullable
            with engine.connect() as c:
                assert set(c.execute(select(hashes.c.password_hash)).scalars()) == {None}
            assert _counts(engine)["users"] == users
            assert email_index_and_auth_id_are_unique()
            if write_a_value:
                with engine.begin() as c:
                    c.execute(update(hashes).values(password_hash="legacy"))
            command.upgrade(cfg, DROP_HASH_REV)

        command.downgrade(cfg, BEFORE_DROP_HASH)  # the value written above is gone for good
        with engine.connect() as c:
            assert set(c.execute(select(hashes.c.password_hash)).scalars()) == {None}
    finally:
        engine.dispose()


DETAILS_REV, BEFORE_DETAILS = "a4254ae1825a", "d5a8e9370f6e"
DETAILS_COLUMNS = {"sex", "milk", "feeding", "solids", "details_note", "details_saved_at"}


def test_baby_details_columns_are_add_only(db_url: str) -> None:
    """a4254ae1825a (#455) adds six nullable columns to babies. A baby saved before it comes
    back with all of them empty (no backfill) and loads through the model; going down and
    up keeps every baby and its children (SQLite rebuilds babies in batch mode); the CHECKs
    refuse values outside the lists; Postgres keeps row level security on."""
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        at_head = _counts(engine)

        def columns() -> dict[str, bool]:
            return {c["name"]: c["nullable"] for c in inspect(engine).get_columns("babies")}

        command.downgrade(cfg, BEFORE_DETAILS)  # babies as they were before #455
        assert not DETAILS_COLUMNS & columns().keys()
        _same_rows(at_head, _counts(engine), "down")

        command.upgrade(cfg, DETAILS_REV)
        assert all(columns()[c] for c in DETAILS_COLUMNS)  # all there, all nullable
        _same_rows(at_head, _counts(engine), "up")
        with engine.connect() as c:
            rows = c.execute(
                text(
                    "SELECT sex, milk, feeding, solids, details_note, details_saved_at FROM babies"
                )
            ).all()
            assert len(rows) == at_head["babies"]
            assert set(rows) == {(None,) * 6}  # no backfill
            if engine.dialect.name == "postgresql":
                rls = c.execute(
                    text("SELECT relrowsecurity FROM pg_class WHERE relname = 'babies'")
                ).scalar_one()
                assert rls is True
        with Session(engine) as db:  # an old baby loads through the model: "not answered"
            baby = db.scalars(select(Baby)).first()
            assert baby is not None
            assert (baby.sex, baby.milk, baby.feeding, baby.solids, baby.details_note) == (
                None,
            ) * 5

        for col, bad in (
            ("sex", "other"),
            ("milk", "bottle"),  # a feeding answer
            ("feeding", "formula"),  # a milk answer
        ):
            with pytest.raises(IntegrityError), engine.begin() as c:
                c.execute(text(f"UPDATE babies SET {col} = :v"), {"v": bad})  # noqa: S608
        with engine.begin() as c:  # allowed values are fine
            c.execute(
                text(
                    "UPDATE babies SET sex = 'girl', milk = 'breast_milk', feeding = 'both',"
                    " solids = :t, details_note = 'n'"
                ),
                {"t": True},
            )
    finally:
        engine.dispose()
