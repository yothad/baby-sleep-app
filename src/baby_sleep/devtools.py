"""Test user + fake sleep data (used by the CLI and the chatbot eval).

The test login is a real Supabase Auth user, created through the Auth admin API with
``SUPABASE_SECRET_KEY`` (from your local .env; the server also uses it, only to send invitation
emails through Supabase, #172).
"""

import secrets
import uuid
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.models import AccountType, Baby, BabyMember, Role, SleepSession, SleepSource, User
from baby_sleep.sleepstats.daily import sleep_day_of
from baby_sleep.sleepstats.fake import FAKE_NOTE, Profile, generate
from baby_sleep.sleepstats.store import recompute_all

TEST_EMAIL = "test.parent@example.com"
TEST_BABY = "Test Baby"


class DevError(RuntimeError):
    pass


def birth_date_for_age(today: date, months: float) -> date:
    """A birth date that makes a baby ``months`` old on ``today``: ``months`` average months of
    30.4375 days (365.25 / 12) before it, rounded to a whole day. Used for the test, demo and
    QA babies (#129: it was written out in three places)."""
    return today - timedelta(days=round(months * 30.4375))


def new_password() -> str:
    return secrets.token_urlsafe(12)


def unknown_password() -> str:
    """A long random password that nobody ever sees (the demo logins, #54): it is never
    printed or stored. The owner sets a real one through "Forgot password?"."""
    return secrets.token_urlsafe(48)


def _admin(s: Settings) -> httpx.Client:
    key = s.supabase_secret_key.get_secret_value()
    if not (s.supabase_url and key):
        raise DevError("Set SUPABASE_URL and SUPABASE_SECRET_KEY in your local .env")
    if not s.supabase_url.startswith("https://"):
        raise DevError(
            "SUPABASE_URL must be the project address, https://<project-ref>.supabase.co "
            "(not the postgresql:// database connection string)"
        )
    return httpx.Client(
        base_url=f"{s.supabase_url}/auth/v1",
        headers={"apikey": key, "Authorization": f"Bearer {key}"},
        timeout=20,
    )


def ensure_auth_user(
    s: Settings,
    email: str,
    password: str,
    name: str,
    account_type: str = "parent",
    reset_password: bool = True,
) -> uuid.UUID:
    """Create the Supabase Auth user (email already confirmed), or reset its password.

    ``account_type`` ("parent" / "consultant") goes into the user metadata, where the
    app reads it on the first sign-in. ``reset_password=False`` leaves an existing
    user's password alone (the demo logins: rerunning setup must not undo the password
    the owner chose)."""
    with _admin(s) as c:
        r = c.post(
            "/admin/users",
            json={
                "email": email,
                "password": password,
                "email_confirm": True,
                "user_metadata": {"display_name": name, "account_type": account_type},
            },
        )
        if r.status_code in (200, 201):
            return uuid.UUID(r.json()["id"])
        if r.status_code not in (400, 409, 422):
            raise DevError(f"Supabase admin API: {r.status_code} {r.text[:200]}")
        # Already exists: find it and set the new password.
        page = 1
        while True:
            lst = c.get("/admin/users", params={"page": page, "per_page": 200})
            lst.raise_for_status()
            users = lst.json().get("users", [])
            for u in users:
                if (u.get("email") or "").lower() == email:
                    if not reset_password:
                        return uuid.UUID(u["id"])
                    upd = c.put(f"/admin/users/{u['id']}", json={"password": password})
                    upd.raise_for_status()
                    return uuid.UUID(u["id"])
            if len(users) < 200:
                raise DevError(f"Could not create or find {email}: {r.text[:200]}")
            page += 1


def ensure_app_user(
    db: Session,
    email: str,
    name: str,
    auth_id: uuid.UUID | None,
    birth: date,
    baby_name: str = TEST_BABY,
    is_demo: bool = False,
) -> tuple[User, Baby]:
    """Find or create the app user ``email`` and their baby called ``baby_name``.

    ``is_demo`` marks a newly created baby as the demo baby (#54). Doesn't commit.
    """
    user = db.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email, display_name=name, account_type=AccountType.PARENT)
        db.add(user)
    if auth_id is not None:
        user.auth_id = auth_id
    db.flush()
    baby = db.scalar(
        select(Baby)
        .join(BabyMember, BabyMember.baby_id == Baby.id)
        .where(BabyMember.user_id == user.id, Baby.name == baby_name)
    )
    if baby is None:
        baby = Baby(
            name=baby_name,
            birth_date=datetime.combine(birth, datetime.min.time(), tzinfo=UTC),
            timezone="Asia/Jerusalem",
            created_by_id=user.id,
            is_demo=is_demo,
        )
        db.add(baby)
        db.flush()
        db.add(BabyMember(baby_id=baby.id, user_id=user.id, role=Role.PARENT))
    db.flush()
    return user, baby


def baby_for(db: Session, email: str) -> tuple[User, Baby]:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        raise DevError(f"No user {email}")
    baby = db.scalar(
        select(Baby)
        .join(BabyMember, BabyMember.baby_id == Baby.id)
        .where(BabyMember.user_id == user.id)
        .order_by(Baby.created_at)
    )
    if baby is None:
        raise DevError(f"{email} has no baby")
    return user, baby


def next_fake_day(db: Session, baby: Baby) -> tuple[date, datetime | None] | None:
    """Where fake data would continue after the baby's last logged sleep.

    Returns (the next sleep day to generate, its morning wake-up if the last sleep was a
    night that ended that morning), or None when nothing is logged yet.
    """
    tz = ZoneInfo(baby.timezone)
    last = db.scalar(
        select(SleepSession)
        .where(SleepSession.baby_id == baby.id)
        .order_by(SleepSession.start_at.desc())
        .limit(1)
    )
    if last is None:
        return None
    if last.end_at is None:
        raise DevError("The baby is marked as sleeping right now; stop that sleep first")
    # A morning wake starts the day it falls on (calendar date), even before the
    # 07:00 sleep-day cut: a night ending at 06:15 is followed by that day's naps.
    first_day = last.end_at.astimezone(tz).date()
    if last.end_at.astimezone(tz).hour >= 12:  # last sleep was a nap/evening: next day
        return first_day + timedelta(days=1), None
    return first_day, last.end_at


def add_fake_days(
    db: Session,
    baby: Baby,
    user: User,
    days: int,
    profile: Profile = Profile.NORMAL,
    seed: int | None = None,
    now: datetime | None = None,
    recompute: bool = True,
    whole_days_only: bool = False,
) -> tuple[int, date | None, date | None]:
    """Append fake sleep days after the last logged sleep (or ending last night).

    Never overlaps existing sleeps and never goes into the future. ``recompute=False``
    skips rebuilding the baby's stats, for callers that add many days and recompute
    once at the end. ``whole_days_only=True`` adds nothing at all if any generated sleep
    would end after ``now`` (e.g. the baby is still asleep at 04:30): otherwise the day's
    naps would go in without its night, and the next call would skip that night for good
    (QA, PR #63). Returns (sleeps added, first sleep day, last sleep day).
    """
    now = now or datetime.now(UTC)
    tz = ZoneInfo(baby.timezone)
    today = sleep_day_of(now.astimezone(tz))
    resume = next_fake_day(db, baby)
    if resume is not None:
        first_day, morning = resume
    else:
        first_day, morning = today - timedelta(days=days), None
    # Leave today (not finished) alone: the last generated night is last night.
    days = min(days, (today - first_day).days)
    if days <= 0:
        return 0, None, None
    birth = (
        baby.birth_date.astimezone(tz).date()
        if baby.birth_date
        else first_day - timedelta(days=210)
    )
    months = max(0.5, (first_day - birth).days / 30.4375)
    sleeps = generate(first_day, days, months, tz, profile, seed, morning)
    if whole_days_only and any(sl.end > now for sl in sleeps):
        return 0, None, None
    added = 0
    for sl in sleeps:
        if sl.end > now:
            break
        db.add(
            SleepSession(
                baby_id=baby.id,
                start_at=sl.start,
                end_at=sl.end,
                source=SleepSource.MANUAL,
                notes=FAKE_NOTE,
                created_by_id=user.id,
            )
        )
        added += 1
    db.flush()
    if recompute:
        recompute_all(db, baby)
    return added, first_day, first_day + timedelta(days=days - 1)


def remove_fake(db: Session, baby: Baby) -> int:
    fake = select(SleepSession.id).where(
        SleepSession.baby_id == baby.id, SleepSession.notes == FAKE_NOTE
    )
    n = len(db.scalars(fake).all())
    db.execute(delete(SleepSession).where(SleepSession.id.in_(fake)))
    db.flush()
    recompute_all(db, baby)
    return n
