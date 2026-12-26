"""Synthetic families for QA and the browser tests (#42): ``uv run baby-sleep qa-seed``.

Two families, all synthetic (``@example.com`` addresses, made-up names):

* **Full Baby** (about 7 months old): two parents, an active consultant (access for
  ``ACTIVE_CONSULTANT_DAYS`` more days) and a consultant whose access ended yesterday,
  with ``FULL_LOG_DAYS`` days of fake sleeps up to last night.
* **Sparse Baby** (about 4 months old): one parent and only three logged sleeps in the
  last week, for the empty-ish screens.

Both babies have their baby details saved (Full Baby with answers, Sparse Baby all blank),
so the "Tell us about {baby}" pop-up never covers the QA parents' screens.

Each person gets a fixed Supabase id (``auth_id``), worked out from their email
(``qa_auth_id``). The browser tests and the QA agents sign a test token with that id
(the fake sign-in, ``tests/e2e/``), so no real Supabase account is needed. A real sign-up
with the same email would simply be linked to the row (deps.py, rule 2).

Running it again adds nothing new: people, babies and memberships are found by email and
name; the full log is only topped up to last night, and the sparse log is only written
once. The baby details are only filled in while no parent has saved any. It never deletes
anything and never changes a row that is already there otherwise: a QA email already linked
to a different Supabase account stops the seed with ``QASeedError``.

Where it may run (``check_target``, called by ``QASeeder.seed`` itself, so no caller can
skip it): never with ``ENVIRONMENT=prod``, and otherwise only on SQLite or a Postgres on this
machine (localhost or a local socket, worked out from what the Postgres driver would
receive, never by connecting). A remote database (Supabase staging or production, reached
from a laptop whose shell or ``.env`` holds its ``DATABASE_URL`` but not ``ENVIRONMENT=prod``) is
refused unless ``allow_remote_db=True`` (``--allow-remote-db``), for a throwaway remote
database on purpose. Production is refused even then.
"""

import os
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import URL, select
from sqlalchemy.orm import Session

from baby_sleep.config import Settings
from baby_sleep.devtools import add_fake_days, birth_date_for_age, ensure_app_user
from baby_sleep.models import (
    AccountType,
    Baby,
    BabyFeeding,
    BabyMember,
    BabyMilk,
    BabySex,
    Role,
    SleepSession,
    SleepSource,
    User,
)
from baby_sleep.schemas import BabyDetailsIn
from baby_sleep.services.baby_details import BabyDetailsService
from baby_sleep.sleepstats.fake import Profile
from baby_sleep.sleepstats.store import recompute_all

# Fixed namespace for the QA people's Supabase ids, so the same email always gets the same
# id on every machine (the browser tests sign tokens for it). Any constant UUID would do.
QA_NAMESPACE = uuid.UUID("6f0c2a52-3c1e-4f43-9a51-6a1f42e2b042")
QA_TIMEZONE = "Asia/Jerusalem"
FULL_LOG_DAYS = 30
ACTIVE_CONSULTANT_DAYS = 30
FULL_BABY = "Full Baby"
SPARSE_BABY = "Sparse Baby"
# The QA babies' baby details (#455): Full Baby has answers; Sparse Baby's parent was
# asked and skipped every question (all blank, but saved, so neither is asked again).
FULL_DETAILS = BabyDetailsIn(
    sex=BabySex.GIRL, milk=BabyMilk.BOTH, feeding=BabyFeeding.BOTH, solids=True, note=None
)
SKIPPED_DETAILS = BabyDetailsIn(sex=None, milk=None, feeding=None, solids=None, note=None)
# Written on the sparse log's sleeps, so they are recognisable as test data.
QA_NOTE = "qa-seed"
# Postgres hosts counted as "this machine". An empty host is a local Unix socket.
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
# libpq settings that can send the connection somewhere other than the URL's host (#198).
REDIRECTING_PARAMS = ("hostaddr", "service")
REDIRECTING_ENV = ("PGHOSTADDR", "PGSERVICE")


class QASeedError(RuntimeError):
    """The seed refused to run, or stopped before writing anything it shouldn't."""


def check_target(
    settings: Settings,
    url: URL,
    allow_remote_db: bool = False,
    environ: Mapping[str, str] | None = None,
) -> None:
    """Raise ``QASeedError`` unless synthetic QA data may be written to the database at
    ``url`` (the session's real connection, not only what the settings say).

    Always refused with ``ENVIRONMENT=prod``. Otherwise SQLite and a Postgres on this
    machine are fine; anything else only with ``allow_remote_db``. Nothing is connected to:
    the decision comes from the arguments the driver would receive (``environ``: the
    process environment, read by libpq; a parameter for tests)."""
    if settings.is_prod:
        raise QASeedError("qa-seed never runs in production (ENVIRONMENT=prod)")
    problem = _remote_reason(url, os.environ if environ is None else environ)
    if problem and not allow_remote_db:
        raise QASeedError(
            f"qa-seed only writes to SQLite or a Postgres on this machine: {problem}. "
            "This may be staging or production. For a throwaway remote database, add "
            "--allow-remote-db."
        )


def _remote_reason(url: URL, environ: Mapping[str, str]) -> str | None:
    """Why ``url`` may reach another machine, or None when it is surely local.

    For Postgres it reads what psycopg will actually be given
    (``dialect.create_connect_args``): a ``?host=`` in the query string wins over the
    URL's host, there may be several hosts, and ``hostaddr``, ``service`` and the PG*
    environment variables can redirect the connection."""
    backend = url.get_backend_name()
    if backend == "sqlite":
        return None
    if backend != "postgresql":
        return f"{backend} is not SQLite or Postgres"
    _, kwargs = url.get_dialect()().create_connect_args(url)
    for key in REDIRECTING_PARAMS:
        if kwargs.get(key):
            return f"the connection sets {key}"
    for var in REDIRECTING_ENV:
        if environ.get(var):
            return f"{var} is set"
    for host in str(kwargs.get("host") or "").split(","):
        host = host.strip()
        if not host:
            # No host: libpq takes PGHOST / PGHOSTADDR, else the local socket.
            if environ.get("PGHOST") or environ.get("PGHOSTADDR"):
                return "no host in the URL and PGHOST is set"
        elif host not in LOCAL_HOSTS and not host.startswith("/"):  # "/…" = a local socket
            return f"host {host}"
    return None


@dataclass(frozen=True)
class QAPerson:
    """One synthetic person. ``key`` is the short name the tests use (``parent1``...)."""

    key: str
    email: str
    name: str
    account_type: AccountType

    @property
    def auth_id(self) -> uuid.UUID:
        """The fixed Supabase id the fake sign-in puts in this person's token."""
        return qa_auth_id(self.email)


PEOPLE: tuple[QAPerson, ...] = (
    QAPerson("parent1", "qa.parent1@example.com", "Parent One", AccountType.PARENT),
    QAPerson("parent2", "qa.parent2@example.com", "Parent Two", AccountType.PARENT),
    QAPerson(
        "consultant", "qa.consultant@example.com", "Active Consultant", AccountType.CONSULTANT
    ),
    QAPerson(
        "ended_consultant",
        "qa.consultant.ended@example.com",
        "Ended Consultant",
        AccountType.CONSULTANT,
    ),
    QAPerson("sparse_parent", "qa.sparse@example.com", "Sparse Parent", AccountType.PARENT),
)
PERSON = {p.key: p for p in PEOPLE}


def qa_auth_id(email: str) -> uuid.UUID:
    """The Supabase id of a QA person: the same for the same email, everywhere."""
    return uuid.uuid5(QA_NAMESPACE, email.strip().lower())


@dataclass(frozen=True)
class QASeedResult:
    """What ``QASeeder.seed`` left in the database: the babies' ids, and how many sleeps it
    added this time (0 on a rerun the same day)."""

    full_baby_id: uuid.UUID
    sparse_baby_id: uuid.UUID
    sleeps_added: int

    def as_json(self) -> dict[str, object]:
        """Everything a test or a QA script needs to sign in as each person (JSON-ready)."""
        return {
            "babies": {"full": str(self.full_baby_id), "sparse": str(self.sparse_baby_id)},
            "people": {
                p.key: {
                    "email": p.email,
                    "name": p.name,
                    "account_type": p.account_type.value,
                    "auth_id": str(p.auth_id),
                }
                for p in PEOPLE
            },
            "sleeps_added": self.sleeps_added,
        }


class QASeeder:
    """Creates (or tops up) the QA families in one database session. Doesn't commit.

    ``settings`` and ``allow_remote_db`` decide where it may write (``check_target``)."""

    def __init__(self, db: Session, settings: Settings, allow_remote_db: bool = False) -> None:
        self.db = db
        self.settings = settings
        self.allow_remote_db = allow_remote_db

    def seed(self, now: datetime | None = None, days: int = FULL_LOG_DAYS) -> QASeedResult:
        """Create the two families and their logs; ``now`` is for tests (default: now, UTC).
        Checks the target first, before a single query."""
        check_target(self.settings, self.db.get_bind().engine.url, self.allow_remote_db)
        now = now or datetime.now(UTC)
        today = now.astimezone(ZoneInfo(QA_TIMEZONE)).date()
        users = {p.key: self._person(p) for p in PEOPLE}

        p1, full = ensure_app_user(
            self.db,
            PERSON["parent1"].email,
            PERSON["parent1"].name,
            None,  # the id is set (or checked) by _person, never overwritten
            birth_date_for_age(today, 7),
            FULL_BABY,
        )
        self._member(full, users["parent2"], Role.PARENT, None)
        self._member(
            full, users["consultant"], Role.CONSULTANT, now + timedelta(days=ACTIVE_CONSULTANT_DAYS)
        )
        # Ended yesterday: the "consultant whose access ended" case (sees nothing any more).
        self._member(full, users["ended_consultant"], Role.CONSULTANT, now - timedelta(days=1))
        added, _, _ = add_fake_days(
            self.db, full, p1, days, Profile.NORMAL, seed=42, now=now, whole_days_only=True
        )

        sp, sparse = ensure_app_user(
            self.db,
            PERSON["sparse_parent"].email,
            PERSON["sparse_parent"].name,
            None,
            birth_date_for_age(today, 4),
            SPARSE_BABY,
        )
        added += self._sparse_log(sparse, sp, today)
        # Both babies count as answered, so the "Tell us about {baby}" pop-up (#486) never
        # covers the QA parents' screens. Tests that need an unasked baby make their own.
        self._details(full, FULL_DETAILS)
        self._details(sparse, SKIPPED_DETAILS)
        self.db.flush()
        return QASeedResult(full.id, sparse.id, added)

    def _person(self, p: QAPerson) -> User:
        """Find the person by email (or create them), with their fixed Supabase id.

        An existing row keeps everything it has. Its Supabase id is only filled in when it
        has none; one linked to a different Supabase account stops the seed, because
        re-linking it would sign that account out of its data."""
        user = self.db.scalar(select(User).where(User.email == p.email))
        if user is None:
            user = User(email=p.email, display_name=p.name, account_type=p.account_type)
            self.db.add(user)
        if user.auth_id is None:
            user.auth_id = p.auth_id
        elif user.auth_id != p.auth_id:
            raise QASeedError(
                f"{p.email} is already linked to another Supabase account; qa-seed leaves "
                "it alone. Use a fresh database, or remove that user first."
            )
        self.db.flush()
        return user

    def _details(self, baby: Baby, details: BabyDetailsIn) -> None:
        """Save ``details`` for ``baby`` the way a parent's Save does, unless a parent has
        already saved some (a rerun keeps what a tester typed since). ``apply``, not
        ``save``: the seeder leaves the commit to its caller."""
        if baby.details_saved_at is None:
            BabyDetailsService(self.db).apply(baby, details)

    def _member(self, baby: Baby, user: User, role: Role, until: datetime | None) -> None:
        """Add ``user`` to ``baby`` unless they are already a member (a rerun keeps the
        first run's end date, so nothing is overwritten)."""
        exists = self.db.scalar(
            select(BabyMember).where(BabyMember.baby_id == baby.id, BabyMember.user_id == user.id)
        )
        if exists is None:
            self.db.add(BabyMember(baby_id=baby.id, user_id=user.id, role=role, access_until=until))
            self.db.flush()

    def _sparse_log(self, baby: Baby, user: User, today: date) -> int:
        """Three sleeps in the last week (a nap, a night, a nap), written once only."""
        if self.db.scalar(select(SleepSession.id).where(SleepSession.baby_id == baby.id)):
            return 0
        tz = ZoneInfo(baby.timezone)

        def at(days_ago: int, hh: int, mm: int = 0) -> datetime:
            return datetime.combine(today - timedelta(days=days_ago), time(hh, mm), tzinfo=tz)

        sleeps = [(at(6, 13), at(6, 14)), (at(4, 19, 30), at(3, 6, 30)), (at(2, 10), at(2, 11))]
        for start, end in sleeps:
            self.db.add(
                SleepSession(
                    baby_id=baby.id,
                    start_at=start,
                    end_at=end,
                    source=SleepSource.MANUAL,
                    notes=QA_NOTE,
                    created_by_id=user.id,
                )
            )
        self.db.flush()
        recompute_all(self.db, baby)
        return len(sleeps)
