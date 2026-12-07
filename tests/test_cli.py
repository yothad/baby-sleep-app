"""The ``baby-sleep`` admin commands (``cli.py``) that support work relies on.

Each test runs the real command against the test database (the ``run_cli`` fixture in
conftest.py). Nothing talks to Supabase: the test-user commands run with ``--no-login``.
Synthetic people and babies only.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import Result

from baby_sleep.devtools import TEST_EMAIL
from baby_sleep.models import (
    AccountType,
    Baby,
    BabyMember,
    Role,
    SleepDailyStats,
    SleepSession,
    SleepSource,
    User,
)

RunCli = Callable[..., Result]


def _ok(r: Result) -> str:
    assert r.exit_code == 0, r.output
    return r.output


def _baby(factory: sessionmaker[Session], name: str, **kw: object) -> str:
    with factory() as db:
        b = Baby(name=name, timezone="Asia/Jerusalem", **kw)
        db.add(b)
        db.commit()
        return str(b.id)


def _stats_rows(factory: sessionmaker[Session], baby_id: str) -> int:
    with factory() as db:
        n = db.scalar(
            select(func.count())
            .select_from(SleepDailyStats)
            .where(SleepDailyStats.baby_id == uuid.UUID(baby_id))
        )
        return n or 0


# ---------- people and memberships ----------


def test_create_user_stores_a_lowercase_email_and_refuses_duplicates(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    out = _ok(run_cli("create-user", " Coach@X.com ", "Dana", "--type", "consultant"))
    assert "coach@x.com (consultant)" in out
    with db_session_factory() as db:
        u = db.scalars(select(User)).one()
        assert (u.email, u.account_type, u.auth_id) == ("coach@x.com", AccountType.CONSULTANT, None)
    r = run_cli("create-user", "coach@x.com", "Again")
    assert r.exit_code != 0 and "already exists" in r.output


def test_add_member_with_an_end_date_then_remove(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    baby_id = _baby(db_session_factory, "Gili")
    _ok(run_cli("create-user", "coach@x.com", "Dana", "--type", "consultant"))
    out = _ok(run_cli("add-member", baby_id, "Coach@x.com", "consultant", "--until", "2027-01-31"))
    assert "consultant of Gili" in out
    with db_session_factory() as db:
        m = db.scalars(select(BabyMember)).one()
        # The end date is the whole last day, in UTC.
        assert m.access_until == datetime(2027, 1, 31, 23, 59, tzinfo=UTC)

    r = run_cli("add-member", baby_id, "coach@x.com", "consultant")
    assert r.exit_code != 0 and "already a member" in r.output

    _ok(run_cli("remove-member", baby_id, "coach@x.com"))
    with db_session_factory() as db:
        assert db.scalars(select(BabyMember)).all() == []
    r = run_cli("remove-member", baby_id, "coach@x.com")
    assert r.exit_code != 0 and "Not a member" in r.output


def test_add_member_refuses_unknown_baby_unknown_user_and_a_full_family(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    baby_id = _baby(db_session_factory, "Gili")
    for email in ("mom@x.com", "dad@x.com", "aunt@x.com"):
        _ok(run_cli("create-user", email, email.split("@")[0]))

    r = run_cli("add-member", str(uuid.uuid4()), "mom@x.com", "parent")
    assert r.exit_code != 0 and "No such baby" in r.output
    r = run_cli("add-member", baby_id, "nobody@x.com", "parent")
    assert r.exit_code != 0 and "No such user" in r.output

    _ok(run_cli("add-member", baby_id, "mom@x.com", "parent"))
    _ok(run_cli("add-member", baby_id, "dad@x.com", "parent"))
    r = run_cli("add-member", baby_id, "aunt@x.com", "parent")  # the default cap is 2
    assert r.exit_code != 0 and "already has 2 active parent" in r.output


def test_list_shows_roles_end_dates_and_who_has_not_signed_up(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    gili = _baby(db_session_factory, "Gili")
    _baby(db_session_factory, "Demo Baby", is_demo=True)
    with db_session_factory() as db:
        mom = User(email="mom@x.com", display_name="Mom", auth_id=uuid.uuid4())
        old = User(email="old@x.com", display_name="Old", account_type=AccountType.CONSULTANT)
        new = User(email="new@x.com", display_name="New", account_type=AccountType.CONSULTANT)
        db.add_all([mom, old, new])
        db.flush()
        now = datetime.now(UTC)
        db.add_all(
            [
                BabyMember(baby_id=uuid.UUID(gili), user_id=mom.id, role=Role.PARENT),
                BabyMember(
                    baby_id=uuid.UUID(gili),
                    user_id=old.id,
                    role=Role.CONSULTANT,
                    access_until=now - timedelta(days=1),
                ),
                BabyMember(
                    baby_id=uuid.UUID(gili),
                    user_id=new.id,
                    role=Role.CONSULTANT,
                    access_until=now + timedelta(days=30),
                ),
            ]
        )
        db.commit()

    lines = _ok(run_cli("list")).splitlines()
    assert lines[0].startswith("Demo Baby") and lines[0].endswith("[DEMO]")
    by_email = {ln.split()[1]: ln for ln in lines if ln.strip().startswith("- ")}
    assert "parent" in by_email["mom@x.com"] and "not signed up" not in by_email["mom@x.com"]
    assert "(ENDED " in by_email["old@x.com"] and "[not signed up yet]" in by_email["old@x.com"]
    assert "(until " in by_email["new@x.com"]


# ---------- recompute-stats ----------


def _sleep_without_stats(factory: sessionmaker[Session], baby_id: str) -> None:
    """A sleep written straight to the table, as after a migration: no stats rows yet."""
    start = datetime.now(UTC).replace(microsecond=0) - timedelta(days=2)
    with factory() as db:
        db.add(
            SleepSession(
                baby_id=uuid.UUID(baby_id),
                start_at=start,
                end_at=start + timedelta(hours=2),
                source=SleepSource.MANUAL,
            )
        )
        db.commit()


def test_recompute_stats_rebuilds_every_baby(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    a, b = _baby(db_session_factory, "Ada"), _baby(db_session_factory, "Ben")
    _sleep_without_stats(db_session_factory, a)
    out = _ok(run_cli("recompute-stats"))
    assert "Ada: " in out and "Ben: 0 days" in out
    assert _stats_rows(db_session_factory, a) > 0
    assert _stats_rows(db_session_factory, b) == 0


def test_recompute_stats_for_one_baby_leaves_the_others_alone(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    a, b = _baby(db_session_factory, "Ada"), _baby(db_session_factory, "Ben")
    _sleep_without_stats(db_session_factory, a)
    _sleep_without_stats(db_session_factory, b)
    out = _ok(run_cli("recompute-stats", "--baby-id", a))
    assert "Ada: " in out and "Ben" not in out
    assert _stats_rows(db_session_factory, a) > 0
    assert _stats_rows(db_session_factory, b) == 0


# ---------- test user and fake data (local, --no-login) ----------


def test_seed_add_and_remove_fake_days_without_supabase(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    out = _ok(run_cli("seed-test-user", "--no-login", "--days", "3"))
    assert "Test Baby" in out and "Password" not in out
    with db_session_factory() as db:
        baby_id = str(db.scalars(select(Baby.id)).one())
        seeded = db.scalar(select(func.count()).select_from(SleepSession))
    assert seeded and _stats_rows(db_session_factory, baby_id) > 0

    out = _ok(run_cli("remove-fake-days"))
    assert f"removed {seeded} fake sleeps" in out
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(SleepSession)) == 0
    assert _stats_rows(db_session_factory, baby_id) == 0

    # With the log empty, add-fake-days starts again from a few nights ago.
    assert "added" in _ok(run_cli("add-fake-days", "--days", "2", "--seed", "1"))


def test_fake_day_commands_need_an_existing_test_user(run_cli: RunCli) -> None:
    for cmd in ("add-fake-days", "remove-fake-days"):
        r = run_cli(cmd, "--email", "nobody@x.com")
        assert r.exit_code != 0 and "No user" in r.output, cmd


def test_add_fake_days_without_a_baby_is_refused(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    _ok(run_cli("create-user", TEST_EMAIL, "Test Parent"))
    r = run_cli("add-fake-days")
    assert r.exit_code != 0 and "has no baby" in r.output
