import json
import os
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo
from datetime import time as dt_time
from pathlib import Path
from zoneinfo import ZoneInfo

# Tests sign Supabase-style tokens with a shared secret (HS256). Must be set before the
# app reads its settings.
TEST_JWT_SECRET = "test-supabase-jwt-secret-that-is-long-enough-1234567890"
TEST_SUPABASE_URL = "https://testproject.supabase.co"
os.environ.update(
    SUPABASE_JWT_SECRET=TEST_JWT_SECRET,
    SUPABASE_URL=TEST_SUPABASE_URL,
    SUPABASE_PUBLISHABLE_KEY="sb_publishable_test",
    # No secret key: invitations never call the real Supabase from tests (#172).
    SUPABASE_SECRET_KEY="",
    APP_BASE_URL="https://app.test",
    # Never report to Sentry or call a real LLM from tests, even with keys in a local .env
    # (environment variables win over .env). QA on #198 saw test events sent to Sentry.
    SENTRY_DSN="",
    LLM_API_KEY="",
    LLM_FALLBACK_API_KEY="",
)

import jwt  # noqa: E402
import pytest  # noqa: E402
import sentry_sdk  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sentry_sdk.envelope import Envelope  # noqa: E402
from sentry_sdk.transport import Transport  # noqa: E402
from sqlalchemy import func, select  # noqa: E402
from sqlalchemy.orm import Session, configure_mappers, sessionmaker  # noqa: E402
from typer.testing import CliRunner, Result  # noqa: E402

from baby_sleep import cli  # noqa: E402
from baby_sleep.chat.llm import NamedProvider  # noqa: E402
from baby_sleep.chat.pipeline import ChatDeps  # noqa: E402
from baby_sleep.chateval.scenarios import World as ScenarioWorld  # noqa: E402
from baby_sleep.config import Settings, get_settings  # noqa: E402
from baby_sleep.db import get_db, make_engine  # noqa: E402
from baby_sleep.llm.provider import FakeProvider, LLMError, LLMResult  # noqa: E402
from baby_sleep.main import create_app, sentry_options  # noqa: E402
from baby_sleep.models import (  # noqa: E402
    AccountType,
    Baby,
    BabyMember,
    Base,
    Role,
    SleepDailyStats,
    User,
)
from baby_sleep.routers.babies import get_invite_limiter  # noqa: E402
from baby_sleep.routers.chat import get_chat_deps  # noqa: E402
from baby_sleep.sleepstats.store import recompute_all  # noqa: E402
from tests.metrics_db import (  # noqa: E402, F401 (fixtures)
    admin_fixture,
    app_tables_fixture,
    logins_fixture,
    readers_fixture,
)

get_settings.cache_clear()


def pytest_configure(config: pytest.Config) -> None:
    """Give each parallel test worker its own Postgres database.

    CI runs the tests in parallel with pytest-xdist (``pytest -n auto``) to use less
    GitHub Actions time. On SQLite every test already has its own file, but with
    TEST_DATABASE_URL every test would share one Postgres database and wipe it under the
    other worker's feet. So worker ``gw0`` gets ``<name>_gw0``, ``gw1`` gets ``<name>_gw1``,
    and so on, created fresh here. A plain ``pytest`` (no ``-n``) is unchanged.
    """
    worker = os.environ.get("PYTEST_XDIST_WORKER")
    pg_url = os.environ.get("TEST_DATABASE_URL")
    if not worker or not pg_url:
        return
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    url = make_url(Settings(database_url=pg_url).database_url)
    # Only ever on a local test database: this drops and creates whole databases.
    if url.host not in ("localhost", "127.0.0.1", "::1"):
        raise pytest.UsageError(f"TEST_DATABASE_URL must be a local database, not {url.host}")
    name = f"{url.database}_{worker}"
    admin = create_engine(url, isolation_level="AUTOCOMMIT")  # CREATE DATABASE needs it
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{name}"'))
    admin.dispose()
    os.environ["TEST_DATABASE_URL"] = url.set(database=name).render_as_string(hide_password=False)


def make_token(
    auth_id: uuid.UUID | str,
    email: str,
    *,
    name: str | None = None,
    account_type: str | None = None,
    expires_in: int = 3600,
    secret: str = TEST_JWT_SECRET,
    aud: str = "authenticated",
    role: str = "authenticated",
    iss: str = f"{TEST_SUPABASE_URL}/auth/v1",
    clock_ahead: int = 0,
    with_nbf: bool = False,
) -> str:
    """Sign a Supabase-style test token (HS256).

    ``clock_ahead`` pretends the issuer's clock runs that many seconds ahead of ours, so
    ``iat`` (and ``nbf`` when ``with_nbf``) lies in our future (#104). ``exp`` is still
    ``iat + expires_in``.
    """
    now = int(time.time()) + clock_ahead
    meta = {}
    if name:
        meta["display_name"] = name
    if account_type:
        meta["account_type"] = account_type
    payload = {
        "sub": str(auth_id),
        "email": email,
        "aud": aud,
        "role": role,
        "iss": iss,
        "iat": now,
        "exp": now + expires_in,
        "user_metadata": meta,
    }
    if with_nbf:
        payload["nbf"] = now
    return jwt.encode(payload, secret, algorithm="HS256")


def auth_headers(auth_id: uuid.UUID | str, email: str, **kw: object) -> dict[str, str]:
    return {"Authorization": f"Bearer {make_token(auth_id, email, **kw)}"}  # type: ignore[arg-type]


@pytest.fixture
def db_session_factory(tmp_path) -> Iterator[sessionmaker[Session]]:
    """SQLite by default. To run against Postgres (like production):
    TEST_DATABASE_URL=postgresql://user:pass@localhost:5432/test_db uv run pytest
    (that database is wiped before each test.)"""
    pg_url = os.environ.get("TEST_DATABASE_URL")
    url = Settings(database_url=pg_url).database_url if pg_url else f"sqlite:///{tmp_path}/t.db"
    engine = make_engine(url)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def client(db_session_factory) -> Iterator[TestClient]:
    get_invite_limiter.cache_clear()
    app = create_app()

    def _db() -> Iterator[Session]:
        with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    with TestClient(app) as c:
        yield c


@pytest.fixture
def run_cli(
    db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Result]:
    """Run a ``baby-sleep`` command against the test database:
    ``run_cli("recompute-stats", "--baby-id", id)``. Shared by test_demo.py and test_cli.py."""
    monkeypatch.setattr(cli, "get_sessionmaker", lambda: db_session_factory)
    runner = CliRunner()
    # Plain, wide output whatever the terminal: CI sets FORCE_COLOR and a narrow width, and
    # Rich then colours and cuts Typer's error box, so a test looking for "Invalid value"
    # passed locally and failed in CI (#464). ``None`` removes the variable for the run.
    plain = {
        "FORCE_COLOR": None,
        "GITHUB_ACTIONS": None,
        "NO_COLOR": "1",
        "COLUMNS": "200",
        "TERMINAL_WIDTH": "200",
    }
    return lambda *args: runner.invoke(cli.app, list(args), env=plain)


@pytest.fixture
def signup(client) -> Callable[..., dict[str, str]]:
    """Simulate a brand-new Supabase sign-up: returns auth headers for a new identity.
    The user row is created on their first API call (GET /api/me)."""

    def _signup(email: str, name: str = "", account_type: str = "parent") -> dict[str, str]:
        h = auth_headers(
            uuid.uuid4(), email, name=name or email.split("@")[0], account_type=account_type
        )
        r = client.get("/api/me", headers=h)
        assert r.status_code == 200, r.text
        return h

    return _signup


@dataclass
class World:
    baby_id: str
    other_baby_id: str
    mom: dict[str, str]
    dad: dict[str, str]
    consultant: dict[str, str]
    stranger: dict[str, str]  # parent of a *different* baby
    consultant_member_id: str


def _user(db: Session, email: str, account_type: AccountType = AccountType.PARENT) -> User:
    u = User(
        auth_id=uuid.uuid4(),
        email=email,
        display_name=email.split("@")[0],
        account_type=account_type,
    )
    db.add(u)
    return u


@pytest.fixture
def world(client, db_session_factory) -> World:
    with db_session_factory() as db:
        mom, dad = _user(db, "mom@x.com"), _user(db, "dad@x.com")
        cons = _user(db, "consultant@x.com", AccountType.CONSULTANT)
        stranger = _user(db, "stranger@x.com")
        baby, other = Baby(name="Gili"), Baby(name="Other")
        db.add_all([baby, other])
        db.flush()
        cm = BabyMember(baby_id=baby.id, user_id=cons.id, role=Role.CONSULTANT)
        db.add_all(
            [
                BabyMember(baby_id=baby.id, user_id=mom.id, role=Role.PARENT),
                BabyMember(baby_id=baby.id, user_id=dad.id, role=Role.PARENT),
                cm,
                BabyMember(baby_id=other.id, user_id=stranger.id, role=Role.PARENT),
            ]
        )
        db.commit()
        ids: dict[str, uuid.UUID] = {}
        for u in (mom, dad, cons, stranger):
            assert u.auth_id is not None  # _user always sets one
            ids[u.email] = u.auth_id
        baby_id, other_id, cm_id = str(baby.id), str(other.id), str(cm.id)

    return World(
        baby_id=baby_id,
        other_baby_id=other_id,
        mom=auth_headers(ids["mom@x.com"], "mom@x.com"),
        dad=auth_headers(ids["dad@x.com"], "dad@x.com"),
        consultant=auth_headers(ids["consultant@x.com"], "consultant@x.com"),
        stranger=auth_headers(ids["stranger@x.com"], "stranger@x.com"),
        consultant_member_id=cm_id,
    )


class FailingProvider:
    """An LLM provider that is always down (the chain moves on to the next one)."""

    def complete(self, messages, model, max_tokens=400, temperature=0.2) -> LLMResult:
        raise LLMError("429 rate limit")


@pytest.fixture
def chat(client):
    """Returns a function that installs fake LLM providers for the chat endpoint.

    ``chat("reply 1", "reply 2")`` answers with those replies in order; ``fail_first`` puts a
    provider that is down in front; ``provider=`` installs any object with ``complete()``;
    ``now=`` fixes the chatbot's clock (``ChatDeps.now``).
    Shared by test_chat.py and test_chat_requests.py."""

    def _install(
        *replies: str,
        fail_first: bool = False,
        provider: object = None,
        now: datetime | None = None,
    ) -> FakeProvider:
        fake = FakeProvider(list(replies) or ["Fine.\n<summary>Fine.</summary>"])
        chain = [NamedProvider("fake", provider or fake, "fake-model")]  # type: ignore[arg-type]
        if fail_first:
            chain.insert(0, NamedProvider("down", FailingProvider(), "m"))
        deps = ChatDeps(settings=get_settings(), chain=chain, now=now)
        client.app.dependency_overrides[get_chat_deps] = lambda: deps
        return fake

    return _install


@pytest.fixture(scope="module")
def scenarios() -> Iterator[ScenarioWorld]:
    """The chatbot's synthetic babies (chateval/scenarios.py), in their own throwaway
    database. Shared by the stats API tests (#31, #32)."""
    with tempfile.TemporaryDirectory() as tmp:
        w = ScenarioWorld(str(Path(tmp) / "scenarios.db"))
        yield w
        w.close()


# ---------- a fixed time of day for the app's clock (#202) ----------

ISRAEL = ZoneInfo("Asia/Jerusalem")


def today_at(hh: int, mm: int = 0) -> datetime:
    """``hh:mm`` Israel time on today's date (Israel), as UTC, to the second."""
    local_day = datetime.now(ISRAEL).date()
    return datetime.combine(local_day, dt_time(hh, mm), tzinfo=ISRAEL).astimezone(UTC)


ClockAt = Callable[[datetime], None]


class _CountsRealDatetimes(type):
    """Metaclass of ``ShiftedDatetime``: an ordinary ``datetime`` still counts as one, so
    the app's ``isinstance(x, datetime)`` checks (the CSV export, the upload) answer as they
    do without ``clock_at`` (freezegun does the same)."""

    def __instancecheck__(cls, obj: object) -> bool:
        return isinstance(obj, datetime)

    def __subclasscheck__(cls, sub: type) -> bool:
        return issubclass(sub, datetime)


class ShiftedDatetime(datetime, metaclass=_CountsRealDatetimes):
    """``datetime`` whose ``now()`` is the real time plus ``offset`` (set by ``clock_at``)."""

    offset = timedelta(0)

    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:  # type: ignore[override]
        utc = datetime.now(UTC) + cls.offset
        return utc.astimezone(tz) if tz else utc.astimezone().replace(tzinfo=None)


@pytest.fixture
def clock_at(monkeypatch: pytest.MonkeyPatch) -> ClockAt:
    """Moves the app's clock to a given moment; it keeps ticking from there.

    ``clock_at(today_at(14))`` makes "now" 14:00 Israel time for every ``datetime.now`` the
    app calls (``clock.server_now``, which ``services.sleep._now``, ``routers.stats.get_now``
    and the automatic stop read; ``models.utcnow``, the schema checks, ...), whatever the
    real time is. Without it, a test
    that logs a sleep "2 hours ago" is a night before 07:00, and its 09:00 clock cap stops it
    when the suite runs around 09:00 (#202).

    It uses the same tool as the other clock tests (``monkeypatch`` on the module's clock,
    like ``chat_requests.utcnow`` in test_chat_requests.py), on every ``baby_sleep`` module
    at once, so a new ``datetime.now`` in the app is covered too.

    What stays on the real clock:
    * the tests' own ``datetime`` (this file and the test modules);
    * token expiry: ``time.time()`` in ``security`` and PyJWT's own clock, which is what the
      tests sign tokens with;
    * ``time.monotonic()`` in ``services.rate_limit``;
    * ``date.today()`` (in ``cli.py``);
    * a ``baby_sleep`` module first imported after ``clock_at`` is called."""
    # Resolve every model's column types now, with the real ``datetime`` class.
    configure_mappers()

    def move_to(moment: datetime) -> None:
        monkeypatch.setattr(ShiftedDatetime, "offset", moment - datetime.now(UTC))
        for name, module in list(sys.modules.items()):
            if name.startswith("baby_sleep") and getattr(module, "datetime", None) is datetime:
                monkeypatch.setattr(module, "datetime", ShiftedDatetime)

    return move_to


# ---------- sleep_daily_stats helpers (shared by the tests that write sleeps) ----------


def count_stats_rows(factory: sessionmaker[Session], baby_id: str) -> int:
    """How many ``sleep_daily_stats`` rows the baby has right now."""
    with factory() as db:
        n = db.scalar(
            select(func.count())
            .select_from(SleepDailyStats)
            .where(SleepDailyStats.baby_id == uuid.UUID(baby_id))
        )
        return n or 0


def stats_rows(db: Session, baby_id: str) -> list[tuple[object, ...]]:
    """Every stored stats row of the baby as plain tuples, without the row id and the time
    it was written."""
    rows = db.scalars(
        select(SleepDailyStats)
        .where(SleepDailyStats.baby_id == uuid.UUID(baby_id))
        .order_by(SleepDailyStats.date)
    )
    skip = ("id", "computed_at")
    cols = [c.name for c in SleepDailyStats.__table__.columns if c.name not in skip]
    return [tuple(getattr(r, c) for c in cols) for r in rows]


def assert_stats_match_recompute(factory: sessionmaker[Session], baby_id: str) -> None:
    """The rows an endpoint left are exactly what ``recompute-stats`` writes from scratch."""
    with factory() as db:
        after_change = stats_rows(db, baby_id)
        baby = db.get(Baby, uuid.UUID(baby_id))
        assert baby is not None
        recompute_all(db, baby)
        db.flush()
        assert stats_rows(db, baby_id) == after_change
        db.rollback()


# ---------- Sentry, kept local ----------


class KeepEvents(Transport):
    """A Sentry transport that keeps every envelope instead of sending it."""

    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)

    def text(self) -> str:
        return "\n".join(
            json.dumps(item.payload.json, default=str)
            for env in self.envelopes
            for item in env.items
            if item.payload.json is not None
        )


@pytest.fixture
def sentry() -> Iterator[KeepEvents]:
    """Sentry started with the app's own options; events are kept locally, never sent."""
    keep = KeepEvents()
    options = sentry_options(get_settings().model_copy(update={"sentry_dsn": ""}))
    options["dsn"] = "https://public@sentry.invalid/1"  # never contacted: the transport keeps all
    sentry_sdk.init(**options, transport=keep)
    try:
        yield keep
    finally:
        sentry_sdk.flush()
        sentry_sdk.get_client().close()
        sentry_sdk.init()  # an inactive client again, as without SENTRY_DSN
