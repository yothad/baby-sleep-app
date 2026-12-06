"""Migrations on a database that has data: nothing may be lost going up or down.

SQLite can't change most columns in place, so Alembic's batch mode copies a table,
drops the old one and renames the copy. If foreign keys were on, that drop would
cascade and delete every child row (members, sleeps, stats): QA found exactly that
for c51da4fd6bed in PR #63. This test fills a database at head with synthetic data,
then goes down and up again, and checks every row is still there.

Runs on SQLite by default, and on Postgres with TEST_DATABASE_URL (that database's
public schema is wiped).
"""

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, make_url, text
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.db import make_engine
from baby_sleep.devtools import add_fake_days, ensure_app_user
from baby_sleep.models import AccountType, BabyMember, Role, User
from baby_sleep.sleepstats.fake import Profile

ROOT = Path(__file__).resolve().parents[1]
TABLES = ("users", "babies", "baby_members", "sleep_sessions", "sleep_daily_stats")
# The migrations this test steps over: the demo flag and the one before it.
STEPS = ("c51da4fd6bed", "e85f47ec2211")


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
    with engine.connect() as c:
        return {t: c.execute(text(f"SELECT count(*) FROM {t}")).scalar_one() for t in TABLES}  # noqa: S608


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


def test_migrations_keep_every_row_going_down_and_up(db_url: str) -> None:
    cfg = _alembic(db_url)
    command.upgrade(cfg, "head")
    engine = make_engine(db_url)
    try:
        _fill(engine)
        before = _counts(engine)
        assert all(before.values()), before  # every table really has rows

        command.downgrade(cfg, STEPS[1])
        assert _counts(engine) == before
        command.upgrade(cfg, "head")
        assert _counts(engine) == before
        command.downgrade(cfg, STEPS[1])
        command.upgrade(cfg, "head")
        assert _counts(engine) == before

        with engine.connect() as c:  # the new column: false for the existing babies
            flags = c.execute(text("SELECT is_demo FROM babies")).scalars().all()
        assert [bool(f) for f in flags] == [False, False]
    finally:
        engine.dispose()
