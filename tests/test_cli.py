"""The ``baby-sleep`` admin commands (``cli.py``) that support work relies on.

Each test runs the real command against the test database (the ``run_cli`` fixture in
conftest.py). Nothing talks to Supabase: the test-user commands run with ``--no-login``.
Synthetic people and babies only.
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker
from typer.testing import Result

from baby_sleep.devtools import TEST_EMAIL
from baby_sleep.models import (
    AccountType,
    Baby,
    BabyMember,
    Role,
    SleepSession,
    SleepSource,
    User,
)
from tests.conftest import ClockAt, count_stats_rows, today_at

RunCli = Callable[..., Result]


def _ok(r: Result) -> str:
    assert r.exit_code == 0, r.output
    return r.output


def _baby(factory: sessionmaker[Session], name: str, **kw: object) -> str:
    kw.setdefault("timezone", "Asia/Jerusalem")
    with factory() as db:
        b = Baby(name=name, **kw)
        db.add(b)
        db.commit()
        return str(b.id)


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
        # The end date is the whole last day on the baby's clock (Israel, winter: UTC+2, #183).
        assert m.access_until == datetime(2027, 1, 31, 21, 59, 59, tzinfo=UTC)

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


def _consultant_has_access(factory: sessionmaker[Session], email: str) -> bool:
    """Whether the consultant with this email may open their baby right now."""
    with factory() as db:
        m = db.scalars(
            select(BabyMember).join(User, User.id == BabyMember.user_id).where(User.email == email)
        ).one()
        return m.has_access()


def test_until_is_the_last_day_on_the_babys_clock_not_utc(
    run_cli: RunCli,
    client: TestClient,
    signup: Callable[..., dict[str, str]],
    clock_at: ClockAt,
    db_session_factory: sessionmaker[Session],
) -> None:
    """#183: at 22:30 UTC it is already 00:30 the next day in Israel. A consultant whose
    last day was yesterday on the baby's clock has no access any more, and their seat is
    free for the next consultant. Before the fix their access ran until 23:59 UTC."""
    moment = datetime.combine(datetime.now(UTC).date(), time(22, 30), tzinfo=UTC)
    clock_at(moment)
    israel_yesterday = (moment.astimezone(ZoneInfo("Asia/Jerusalem")) - timedelta(days=1)).date()
    baby_id = _baby(db_session_factory, "Gili")
    first = signup("coach1@x.com", account_type="consultant")
    signup("coach2@x.com", account_type="consultant")

    _ok(
        run_cli(
            "add-member", baby_id, "coach1@x.com", "consultant", "--until", f"{israel_yesterday}"
        )
    )
    assert not _consultant_has_access(db_session_factory, "coach1@x.com")
    assert client.get(f"/api/babies/{baby_id}/sleep", headers=first).status_code == 404

    # The only consultant seat (the default cap is 1) is free again.
    _ok(run_cli("add-member", baby_id, "coach2@x.com", "consultant", "--until", "2099-01-31"))
    assert _consultant_has_access(db_session_factory, "coach2@x.com")


def test_until_today_on_the_babys_clock_still_gives_access_tonight(
    run_cli: RunCli, clock_at: ClockAt, db_session_factory: sessionmaker[Session]
) -> None:
    """Late in the evening in Israel, "--until today" still lets the consultant in."""
    clock_at(today_at(23, 30))
    today = datetime.now(ZoneInfo("Asia/Jerusalem")).date()
    baby_id = _baby(db_session_factory, "Gili")
    _ok(run_cli("create-user", "coach@x.com", "Dana", "--type", "consultant"))
    _ok(run_cli("add-member", baby_id, "coach@x.com", "consultant", "--until", f"{today}"))
    assert _consultant_has_access(db_session_factory, "coach@x.com")


@pytest.mark.parametrize(
    ("bad", "tz"),
    [
        ("31/01/2027", "Asia/Jerusalem"),
        ("2027-02-30", "Asia/Jerusalem"),
        ("20270131", "Asia/Jerusalem"),
        ("2027-01-31T10:00", "Asia/Jerusalem"),
        # An unset shell variable: would otherwise mean "no end date", access for good.
        ("", "Asia/Jerusalem"),
        # Past the last date Python can hold (QA on #464).
        ("9999-12-31", "America/New_York"),
        ("9999-12-31", "Asia/Jerusalem"),
    ],
)
def test_until_that_is_not_a_yyyy_mm_dd_date_is_refused_without_a_traceback(
    run_cli: RunCli, db_session_factory: sessionmaker[Session], bad: str, tz: str
) -> None:
    baby_id = _baby(db_session_factory, "Gili", timezone=tz)
    _ok(run_cli("create-user", "coach@x.com", "Dana", "--type", "consultant"))
    r = run_cli("add-member", baby_id, "coach@x.com", "consultant", "--until", bad)
    # Typer's usual "Invalid value" error (exit code 2), not a traceback (exit code 1).
    assert r.exit_code == 2, r.output
    assert "Invalid value" in r.output and "--until" in r.output
    with db_session_factory() as db:
        assert db.scalars(select(BabyMember)).all() == []


def test_parents_and_consultants_without_until_have_no_end_date(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    baby_id = _baby(db_session_factory, "Gili")
    _ok(run_cli("create-user", "mom@x.com", "Mom"))
    _ok(run_cli("create-user", "coach@x.com", "Dana", "--type", "consultant"))
    _ok(run_cli("add-member", baby_id, "mom@x.com", "parent"))
    _ok(run_cli("add-member", baby_id, "coach@x.com", "consultant"))
    with db_session_factory() as db:
        assert [m.access_until for m in db.scalars(select(BabyMember))] == [None, None]


def test_list_shows_the_end_date_on_the_babys_clock(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    """New York is behind UTC: the last day 2099-01-31 ends at 04:59:59 UTC on 1 February,
    so printing the UTC date would show the day after. The end is stored directly, so this
    tests ``list`` on its own, not together with ``add-member`` (review on #464)."""
    baby_id = _baby(db_session_factory, "Sam", timezone="America/New_York")
    _ok(run_cli("create-user", "coach@x.com", "Dana", "--type", "consultant"))
    _ok(run_cli("add-member", baby_id, "coach@x.com", "consultant"))
    with db_session_factory() as db:
        m = db.scalars(select(BabyMember)).one()
        m.access_until = datetime(2099, 2, 1, 4, 59, 59, tzinfo=UTC)
        db.commit()
    line = next(ln for ln in _ok(run_cli("list")).splitlines() if "coach@x.com" in ln)
    assert "(until 2099-01-31)" in line


def test_list_survives_an_end_at_the_end_of_pythons_range(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    """The old CLI stored 9999-12-31 23:59 UTC for ``--until 9999-12-31``. On an Israeli
    clock that is past year 9999; ``list`` prints the UTC date instead of crashing."""
    baby_id = _baby(db_session_factory, "Gili")
    _ok(run_cli("create-user", "coach@x.com", "Dana", "--type", "consultant"))
    _ok(run_cli("add-member", baby_id, "coach@x.com", "consultant"))
    with db_session_factory() as db:
        m = db.scalars(select(BabyMember)).one()
        m.access_until = datetime(9999, 12, 31, 23, 59, tzinfo=UTC)
        db.commit()
    line = next(ln for ln in _ok(run_cli("list")).splitlines() if "coach@x.com" in ln)
    assert "(until 9999-12-31)" in line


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
    assert count_stats_rows(db_session_factory, a) > 0
    assert count_stats_rows(db_session_factory, b) == 0


def test_recompute_stats_for_one_baby_leaves_the_others_alone(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    a, b = _baby(db_session_factory, "Ada"), _baby(db_session_factory, "Ben")
    _sleep_without_stats(db_session_factory, a)
    _sleep_without_stats(db_session_factory, b)
    out = _ok(run_cli("recompute-stats", "--baby-id", a))
    assert "Ada: " in out and "Ben" not in out
    assert count_stats_rows(db_session_factory, a) > 0
    assert count_stats_rows(db_session_factory, b) == 0


# ---------- test user and fake data (local, --no-login) ----------


def test_seed_add_and_remove_fake_days_without_supabase(
    run_cli: RunCli, db_session_factory: sessionmaker[Session]
) -> None:
    out = _ok(run_cli("seed-test-user", "--no-login", "--days", "3"))
    assert "Test Baby" in out and "Password" not in out
    with db_session_factory() as db:
        baby_id = str(db.scalars(select(Baby.id)).one())
        seeded = db.scalar(select(func.count()).select_from(SleepSession))
    assert seeded and count_stats_rows(db_session_factory, baby_id) > 0

    out = _ok(run_cli("remove-fake-days"))
    assert f"removed {seeded} fake sleeps" in out
    with db_session_factory() as db:
        assert db.scalar(select(func.count()).select_from(SleepSession)) == 0
    assert count_stats_rows(db_session_factory, baby_id) == 0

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
