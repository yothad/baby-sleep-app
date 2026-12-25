"""Demo account (#54): the daily refresh of the demo baby's synthetic log.

Every test builds its own synthetic babies; nothing here talks to Supabase or to any
real database (SQLite by default, Postgres with TEST_DATABASE_URL).

The tests run on a fixed "today" (``TODAY``), not the real clock: the generated days
differ from date to date, so a test on the real clock passes on some days and fails on
others (#180).
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep import cli
from baby_sleep.devtools import ensure_app_user
from baby_sleep.models import (
    AccountType,
    Baby,
    Role,
    SleepDailyStats,
    SleepSession,
    SleepSource,
    User,
)
from baby_sleep.services import demo as demo_module
from baby_sleep.services.demo import (
    DEMO_BABY,
    DEMO_CONSULTANT_EMAIL,
    DEMO_DETAILS,
    DEMO_EMAIL,
    DemoError,
    DemoService,
)
from baby_sleep.sleepstats.daily import Interval, label_sleeps, sleep_day_of
from baby_sleep.sleepstats.fake import FAKE_NOTE
from baby_sleep.sleepstats.store import load_daily, recompute_all

TZ = ZoneInfo("Asia/Jerusalem")
WINDOW = 10
# The tests' "today". 8 Dec 2026 is a day the trimming bug of #180 showed on. Must be the
# real today or earlier, so the stats (which run up to the real today) cover it.
TODAY = date(2026, 12, 8)


def _morning(days_ago: int, today: date = TODAY) -> datetime:
    """08:00 Israel time, ``days_ago`` days before ``today``: a time when last night is
    over."""
    d = today - timedelta(days=days_ago)
    return datetime.combine(d, time(8, 0), tzinfo=TZ).astimezone(UTC)


def _today(now: datetime) -> date:
    return sleep_day_of(now.astimezone(TZ))


def _sleep_days(db: Session, baby: Baby) -> list[date]:
    """Sleep days in the log, by the app's one day rule (``label_sleeps``,
    docs/SLEEP_METRICS.md): a night segment after a 04:30 waking still belongs to the
    evening the night started on; an early-morning nap to the day it starts on."""
    rows = db.scalars(select(SleepSession).where(SleepSession.baby_id == baby.id))
    ivs = [Interval(r.start_at, r.end_at) for r in rows if r.end_at is not None]
    return sorted({label.sleep_day for label in label_sleeps(ivs, TZ).values()})


def _count(db: Session, baby: Baby) -> int:
    return db.scalar(select(func.count()).where(SleepSession.baby_id == baby.id)) or 0


@pytest.fixture
def db(db_session_factory: sessionmaker[Session]) -> Iterator[Session]:
    # Closed after the test, so Postgres can drop the tables for the next one.
    with db_session_factory() as s:
        yield s


@pytest.fixture
def demo(db: Session) -> Baby:
    """The demo baby, set up the way `baby-sleep demo-setup --no-login` does."""
    return DemoService(db).setup(birth=TODAY - timedelta(days=240))


@pytest.fixture
def pinned_clock(monkeypatch: pytest.MonkeyPatch) -> datetime:
    """Noon on ``TODAY`` for the demo service, for the CLI tests (the command takes no
    ``now``). Returns that moment."""
    noon = datetime.combine(TODAY, time(12, 0), tzinfo=TZ).astimezone(UTC)

    class _Pinned(datetime):
        # No return type: `datetime.now` is typed to return the subclass (`_Pinned`), but
        # this returns a plain `datetime`, which is all the demo service needs.
        @classmethod
        def now(cls, tz: tzinfo | None = None):
            return noon.astimezone(tz) if tz else noon.replace(tzinfo=None)

    monkeypatch.setattr(demo_module, "datetime", _Pinned)
    return noon


@pytest.fixture
def real_baby(db: Session) -> Baby:
    """A non-demo baby with an old fake sleep and a hand-logged one."""
    _, baby = ensure_app_user(db, "parent@x.com", "Parent", uuid.uuid4(), date(2026, 3, 1))
    old = _morning(100)
    for start, notes in ((old, FAKE_NOTE), (old + timedelta(hours=3), None)):
        db.add(
            SleepSession(
                baby_id=baby.id,
                start_at=start,
                end_at=start + timedelta(hours=1),
                source=SleepSource.MANUAL,
                notes=notes,
            )
        )
    db.flush()
    recompute_all(db, baby)
    return baby


# ---- setup ---------------------------------------------------------------------------


def test_setup_marks_the_baby_as_demo_and_is_repeatable(db: Session, demo: Baby) -> None:
    assert demo.is_demo and demo.name == DEMO_BABY
    again = DemoService(db).setup(birth=TODAY - timedelta(days=240))
    assert again.id == demo.id
    assert db.scalar(select(func.count()).select_from(Baby)) == 1
    roles = {(m.user.email, m.role) for m in demo.members}
    assert roles == {(DEMO_EMAIL, Role.PARENT), (DEMO_CONSULTANT_EMAIL, Role.CONSULTANT)}
    consultant = db.scalar(select(User).where(User.email == DEMO_CONSULTANT_EMAIL))
    assert consultant is not None and consultant.account_type == AccountType.CONSULTANT


def _details(baby: Baby) -> tuple[object, ...]:
    return (baby.sex, baby.milk, baby.feeding, baby.solids, baby.details_note)


def test_setup_gives_the_demo_baby_its_details(db: Session, demo: Baby) -> None:
    """The demo baby has every answer (#455), synthetic, and counts as answered."""
    assert _details(demo) == (
        DEMO_DETAILS.sex,
        DEMO_DETAILS.milk,
        DEMO_DETAILS.feeding,
        DEMO_DETAILS.solids,
        DEMO_DETAILS.note,
    )
    assert None not in _details(demo)
    assert demo.details_saved_at is not None


def test_refresh_keeps_the_details_and_undoes_a_demo_change(db: Session, demo: Baby) -> None:
    svc = DemoService(db, window_days=WINDOW)
    svc.refresh(demo, now=_morning(2))
    kept = _details(demo)
    demo.sex, demo.details_note = None, "typed during a demo"  # someone showing the form
    db.flush()
    svc.refresh(demo, now=_morning(1))
    assert _details(demo) == kept


def test_refresh_leaves_a_real_babys_details_alone(
    db: Session, demo: Baby, real_baby: Baby
) -> None:
    DemoService(db, window_days=WINDOW).refresh(demo, now=_morning(1))
    assert _details(real_baby) == (None,) * 5


def test_new_babies_are_not_demo(db: Session, real_baby: Baby) -> None:
    assert real_baby.is_demo is False


# ---- refresh -------------------------------------------------------------------------


def test_first_refresh_fills_the_whole_window_up_to_last_night(db: Session, demo: Baby) -> None:
    now = _morning(2)
    res = DemoService(db, window_days=WINDOW).refresh(demo, now=now)
    today = _today(now)
    assert _sleep_days(db, demo) == [today - timedelta(days=k) for k in range(WINDOW, 0, -1)]
    assert res.added == _count(db, demo) > WINDOW  # naps + nights
    # Last night is complete: the latest sleep ended this morning, before `now`.
    last_end = db.scalar(
        select(func.max(SleepSession.end_at)).where(SleepSession.baby_id == demo.id)
    )
    assert last_end is not None and last_end.astimezone(TZ).date() == now.astimezone(TZ).date()


def test_refresh_adds_one_day(db: Session, demo: Baby) -> None:
    svc = DemoService(db, window_days=WINDOW)
    svc.refresh(demo, now=_morning(2))
    before = _sleep_days(db, demo)
    res = svc.refresh(demo, now=_morning(1))
    after = _sleep_days(db, demo)
    assert res.added > 0
    assert after[-1] == before[-1] + timedelta(days=1)
    assert len(after) == WINDOW  # one day in, one day out


def test_refresh_twice_the_same_day_changes_nothing(db: Session, demo: Baby) -> None:
    svc = DemoService(db, window_days=WINDOW)
    now = _morning(1)
    svc.refresh(demo, now=now)
    sleeps = set(db.scalars(select(SleepSession.id).where(SleepSession.baby_id == demo.id)))
    stats = load_daily(db, demo.id, date(2000, 1, 1), date(2100, 1, 1))
    res = svc.refresh(demo, now=now + timedelta(hours=2))
    assert res.added == 0 and res.removed == 0
    assert set(db.scalars(select(SleepSession.id).where(SleepSession.baby_id == demo.id))) == sleeps
    assert load_daily(db, demo.id, date(2000, 1, 1), date(2100, 1, 1)) == stats


def test_refresh_trims_the_rolling_window(db: Session, demo: Baby) -> None:
    svc = DemoService(db, window_days=WINDOW)
    svc.refresh(demo, now=_morning(5))
    now = _morning(1)
    res = svc.refresh(demo, now=now)  # four days later
    first_kept = _today(now) - timedelta(days=WINDOW)
    days = _sleep_days(db, demo)
    assert res.removed > 0
    assert days[0] == first_kept and len(days) == WINDOW
    old_stats = db.scalar(
        select(func.count()).where(
            SleepDailyStats.baby_id == demo.id, SleepDailyStats.date < first_kept
        )
    )
    assert old_stats == 0


# Days on which the window used to be off by one (#180), with ordinary days in between.
_SWEEP_DAYS = [date(2026, 9, 5), date(2026, 9, 26), date(2026, 9, 27), date(2026, 10, 1)]
_SWEEP_DAYS += [date(2026, 11, 1), date(2026, 11, 30), date(2026, 12, 7), TODAY]


@pytest.mark.parametrize("at", [time(8, 0), time(13, 0), time(23, 30)], ids=str)
@pytest.mark.parametrize("today", _SWEEP_DAYS, ids=str)
@pytest.mark.parametrize("last_run_days_ago", [None, 4, 40], ids=["fresh", "trim", "stale"])
def test_the_window_is_exact_on_any_day(
    db: Session, demo: Baby, today: date, at: time, last_run_days_ago: int | None
) -> None:
    """#180: when the first day of the window starts with an early-morning nap (rule 4a),
    deleting the night before it turned that nap into a short "night" of the day before:
    a stray day, with its stats, just outside the window. Checked on a fresh build, on a
    refresh that trims, and on a refresh after a gap longer than the window ("stale"),
    at several dates and times of day."""
    svc = DemoService(db, window_days=WINDOW)
    if last_run_days_ago is not None:
        svc.refresh(demo, now=_morning(last_run_days_ago, today))
    now = datetime.combine(today, at, tzinfo=TZ).astimezone(UTC)
    svc.refresh(demo, now=now)
    first_kept = today - timedelta(days=WINDOW)
    assert _sleep_days(db, demo) == [first_kept + timedelta(days=k) for k in range(WINDOW)]
    old_stats = db.scalar(
        select(func.count()).where(
            SleepDailyStats.baby_id == demo.id, SleepDailyStats.date < first_kept
        )
    )
    assert old_stats == 0


def test_refresh_after_a_gap_longer_than_the_window_rebuilds_it(db: Session, demo: Baby) -> None:
    """QA, PR #186: the daily refresh didn't run for longer than the window (a paused
    workflow). One run must rebuild the whole window, not leave the log empty or short."""
    svc = DemoService(db, window_days=WINDOW)
    svc.refresh(demo, now=datetime.combine(date(2026, 11, 1), time(8), tzinfo=TZ))
    svc.refresh(demo, now=datetime.combine(TODAY, time(8), tzinfo=TZ))
    first_kept = TODAY - timedelta(days=WINDOW)
    assert _sleep_days(db, demo) == [first_kept + timedelta(days=k) for k in range(WINDOW)]


def test_refresh_recomputes_the_demo_babys_stats(db: Session, demo: Baby) -> None:
    now = _morning(1)
    DemoService(db, window_days=WINDOW).refresh(demo, now=now)
    stored = load_daily(db, demo.id, date(2000, 1, 1), date(2100, 1, 1))
    last_night = _today(now) - timedelta(days=1)
    assert last_night in {r.date for r in stored}
    recompute_all(db, demo)  # from scratch: must be what the refresh left
    assert load_daily(db, demo.id, date(2000, 1, 1), date(2100, 1, 1)) == stored


def test_refresh_resets_what_was_logged_by_hand_during_a_demo(db: Session, demo: Baby) -> None:
    svc = DemoService(db, window_days=WINDOW)
    svc.refresh(demo, now=_morning(2))
    # Someone showing the app pressed "asleep now" and left it open.
    db.add(
        SleepSession(
            baby_id=demo.id, start_at=_morning(2) + timedelta(hours=3), source=SleepSource.BUTTON
        )
    )
    db.flush()
    svc.refresh(demo, now=_morning(1))
    hand = db.scalar(
        select(func.count()).where(
            SleepSession.baby_id == demo.id,
            (SleepSession.notes.is_(None)) | (SleepSession.notes != FAKE_NOTE),
        )
    )
    assert hand == 0
    assert _sleep_days(db, demo)[-1] == _today(_morning(1)) - timedelta(days=1)


def test_refresh_refuses_a_baby_that_is_not_demo(db: Session, real_baby: Baby) -> None:
    before = _count(db, real_baby)
    with pytest.raises(DemoError, match="not a demo baby"):
        DemoService(db, window_days=WINDOW).refresh(real_baby, now=_morning(1))
    assert _count(db, real_baby) == before


def test_refresh_never_touches_other_babies(db: Session, demo: Baby, real_baby: Baby) -> None:
    sleeps = set(db.scalars(select(SleepSession.id).where(SleepSession.baby_id == real_baby.id)))
    stats = load_daily(db, real_baby.id, date(2000, 1, 1), date(2100, 1, 1))
    DemoService(db, window_days=WINDOW).refresh(demo, now=_morning(1))
    assert (
        set(db.scalars(select(SleepSession.id).where(SleepSession.baby_id == real_baby.id)))
        == sleeps
    )
    assert load_daily(db, real_baby.id, date(2000, 1, 1), date(2100, 1, 1)) == stats


def test_days_vary_but_are_the_same_on_every_run(db: Session, demo: Baby) -> None:
    """Realistic, varied days (the odd bad night), chosen by the date so reruns agree."""
    svc = DemoService(db)
    plans = [svc.day_plan(date(2026, 1, 1) + timedelta(days=k)) for k in range(60)]
    assert len({p for p, _ in plans}) >= 3
    assert plans == [svc.day_plan(date(2026, 1, 1) + timedelta(days=k)) for k in range(60)]


# ---- command line (the ``run_cli`` fixture is in conftest.py) -------------------------


def test_cli_demo_setup_then_refresh(run_cli, db_session_factory, pinned_clock) -> None:
    r = run_cli("demo-setup", "--no-login")
    assert r.exit_code == 0, r.output
    r = run_cli("demo-refresh", "--window-days", "5")
    assert r.exit_code == 0, r.output
    assert "Demo Baby" in r.output
    with db_session_factory() as s:
        baby = s.scalar(select(Baby).where(Baby.is_demo.is_(True)))
        assert baby is not None
        days = _sleep_days(s, baby)
    today = _today(pinned_clock)  # noon, so last night is over
    assert days == [today - timedelta(days=k) for k in range(5, 0, -1)]


def test_cli_demo_refresh_without_a_demo_baby_fails(run_cli) -> None:
    r = run_cli("demo-refresh")
    assert r.exit_code != 0
    assert "No demo baby" in r.output


def test_cli_demo_refresh_refuses_a_real_baby(run_cli, db_session_factory) -> None:
    with db_session_factory() as s:
        _, baby = ensure_app_user(s, "parent@x.com", "Parent", None, date(2026, 3, 1))
        s.commit()
        baby_id = str(baby.id)
    r = run_cli("demo-refresh", "--baby-id", baby_id)
    assert r.exit_code != 0
    assert "not a demo baby" in r.output


@pytest.mark.parametrize("early_at", [time(4, 5), time(4, 30), time(5, 30), time(6, 25)])
def test_refresh_while_the_baby_is_still_asleep_does_not_lose_last_night(
    db: Session, demo: Baby, early_at: time
) -> None:
    """QA, PR #63: a run at 04:30 (after the 04:00 day boundary, before the wake-up)
    used to add the day's naps, drop its night, and never add that night later."""
    svc = DemoService(db, window_days=WINDOW)
    svc.refresh(demo, now=_morning(3))
    early = datetime.combine(_morning(2).astimezone(TZ).date(), early_at, tzinfo=TZ)
    svc.refresh(demo, now=early.astimezone(UTC))  # the baby may still be asleep
    # Whatever that run added, no sleep may end after it ran (nothing half-added).
    latest = db.scalar(select(func.max(SleepSession.end_at)).where(SleepSession.baby_id == demo.id))
    assert latest is not None and latest <= early.astimezone(UTC)
    svc.refresh(demo, now=_morning(2))
    svc.refresh(demo, now=_morning(1))
    last_night = early.date() - timedelta(days=1)
    rows = db.scalars(select(SleepSession).where(SleepSession.baby_id == demo.id)).all()
    nights = {
        r.start_at.astimezone(TZ).date() for r in rows if r.start_at.astimezone(TZ).hour >= 17
    }
    assert last_night in nights


# ---- round 4: 90 days, --from-scratch, no printed passwords (Yotam, 6 Dec) ------------


def test_the_demo_keeps_90_days() -> None:
    """90 days on the demo baby. The window limits the demo baby only."""
    from baby_sleep.services.demo import WINDOW_DAYS

    assert WINDOW_DAYS == 90


def _sleeps(db: Session, baby: Baby) -> list[tuple[datetime, datetime | None, str | None]]:
    rows = db.scalars(select(SleepSession).where(SleepSession.baby_id == baby.id))
    return sorted((r.start_at, r.end_at, r.notes) for r in rows)


def test_from_scratch_undoes_every_edit_made_during_a_demo(db: Session, demo: Baby) -> None:
    svc = DemoService(db, window_days=WINDOW)
    svc.refresh(demo, now=_morning(1))
    fresh = _sleeps(db, demo)
    # During a demo someone deleted one generated sleep and edited another. A normal
    # refresh keeps both changes (they still carry the [fake] note)...
    rows = db.scalars(
        select(SleepSession).where(SleepSession.baby_id == demo.id).order_by(SleepSession.start_at)
    ).all()
    db.delete(rows[3])
    edited = rows[5]
    assert edited.end_at is not None  # a generated sleep always has an end
    edited.end_at = edited.end_at + timedelta(minutes=17)
    db.flush()
    svc.refresh(demo, now=_morning(1))
    assert _sleeps(db, demo) != fresh
    # ...--from-scratch puts the log back exactly as a fresh build.
    res = svc.refresh(demo, now=_morning(1), from_scratch=True)
    assert _sleeps(db, demo) == fresh
    assert res.removed == len(fresh) - 1 and res.added == len(fresh)


def test_from_scratch_refuses_a_baby_that_is_not_demo(db: Session, real_baby: Baby) -> None:
    before = _count(db, real_baby)
    with pytest.raises(DemoError, match="not a demo baby"):
        DemoService(db, window_days=WINDOW).refresh(real_baby, now=_morning(1), from_scratch=True)
    assert _count(db, real_baby) == before


def test_from_scratch_never_touches_other_babies(db: Session, demo: Baby, real_baby: Baby) -> None:
    sleeps = _sleeps(db, real_baby)
    DemoService(db, window_days=WINDOW).refresh(demo, now=_morning(1), from_scratch=True)
    assert _sleeps(db, real_baby) == sleeps


def test_cli_demo_refresh_from_scratch(run_cli, db_session_factory, pinned_clock) -> None:
    assert run_cli("demo-setup", "--no-login").exit_code == 0
    assert run_cli("demo-refresh", "--window-days", "5").exit_code == 0
    r = run_cli("demo-refresh", "--window-days", "5", "--from-scratch")
    assert r.exit_code == 0, r.output
    assert "removed" in r.output
    with db_session_factory() as s:
        _, baby = ensure_app_user(s, "parent@x.com", "Parent", None, date(2026, 3, 1))
        s.commit()
        baby_id = str(baby.id)
    r = run_cli("demo-refresh", "--baby-id", baby_id, "--from-scratch")
    assert r.exit_code != 0
    assert "not a demo baby" in r.output


def test_cli_demo_setup_never_prints_a_password(run_cli, monkeypatch) -> None:
    """The demo logins get long random passwords that nobody sees; Yotam sets his own
    with "Forgot password?". Rerunning setup must not reset the password he chose."""
    calls: list[dict[str, object]] = []

    def fake_auth_user(s, email, password, name, account_type="parent", reset_password=True):
        calls.append({"email": email, "password": password, "reset": reset_password})
        return uuid.uuid4()

    monkeypatch.setattr(cli, "ensure_auth_user", fake_auth_user)
    r = run_cli("demo-setup")
    assert r.exit_code == 0, r.output
    assert [c["email"] for c in calls] == [DEMO_EMAIL, DEMO_CONSULTANT_EMAIL]
    for c in calls:
        assert len(str(c["password"])) >= 40
        assert str(c["password"]) not in r.output
        assert c["reset"] is False
    assert "Password:" not in r.output
    assert len({c["password"] for c in calls}) == 2


def test_ensure_auth_user_can_leave_an_existing_password_alone(monkeypatch) -> None:
    import httpx

    from baby_sleep import devtools
    from baby_sleep.config import Settings

    seen: list[str] = []
    uid = str(uuid.uuid4())

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req.method)
        if req.method == "POST":
            return httpx.Response(422, json={"msg": "already registered"})
        if req.method == "GET":
            return httpx.Response(200, json={"users": [{"id": uid, "email": DEMO_EMAIL}]})
        return httpx.Response(200, json={})

    monkeypatch.setattr(
        devtools,
        "_admin",
        lambda s: httpx.Client(base_url="https://x.test", transport=httpx.MockTransport(handler)),
    )
    s = Settings()
    got = devtools.ensure_auth_user(s, DEMO_EMAIL, "pw", "Demo", reset_password=False)
    assert str(got) == uid and "PUT" not in seen
    seen.clear()
    devtools.ensure_auth_user(s, DEMO_EMAIL, "pw", "Demo")  # the test user: reset as before
    assert "PUT" in seen
