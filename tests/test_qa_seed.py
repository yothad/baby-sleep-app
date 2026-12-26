"""``baby-sleep qa-seed`` (#42): the synthetic QA families the browser tests and QA use."""

import json
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, make_url, select
from sqlalchemy.orm import sessionmaker

from baby_sleep import cli
from baby_sleep.config import Settings, get_settings
from baby_sleep.db import make_engine
from baby_sleep.models import Baby, BabyMember, SleepSession, User
from baby_sleep.schemas import BabyDetailsIn
from baby_sleep.services.baby_details import BabyDetailsService
from baby_sleep.services.qa_seed import PERSON, QASeeder, QASeedError, check_target, qa_auth_id
from tests.conftest import auth_headers


def _headers(key: str) -> dict[str, str]:
    """A test token for a QA person: their fixed Supabase id and email (the fake sign-in)."""
    p = PERSON[key]
    return auth_headers(p.auth_id, p.email)


def _sleeps(factory, baby_id: str) -> int:
    with factory() as db:
        q = select(func.count()).where(SleepSession.baby_id == uuid.UUID(baby_id))
        return db.scalar(q) or 0


def test_qa_seed_builds_both_families(run_cli, client, db_session_factory, tmp_path: Path) -> None:
    out = tmp_path / "qa.json"
    r = run_cli("qa-seed", "--json", str(out))
    assert r.exit_code == 0, r.output
    seed = json.loads(out.read_text())
    full, sparse = seed["babies"]["full"], seed["babies"]["sparse"]

    # Both parents see Full Baby; its full log is about 30 days, the sparse one 3 sleeps.
    for key in ("parent1", "parent2"):
        me = client.get("/api/me", headers=_headers(key)).json()
        assert [(b["name"], b["role"]) for b in me["babies"]] == [("Full Baby", "parent")]
    assert _sleeps(db_session_factory, full) > 100
    assert _sleeps(db_session_factory, sparse) == 3

    # The active consultant reads the log; the one whose access ended gets nothing.
    assert (
        client.get(f"/api/babies/{full}/sleep", headers=_headers("consultant")).status_code == 200
    )
    ended = client.get(f"/api/babies/{full}/sleep", headers=_headers("ended_consultant"))
    assert ended.status_code in (403, 404)
    assert client.get(f"/api/babies/{sparse}/sleep", headers=_headers("parent1")).status_code == 404

    # The file has every person's fixed id, so a script can sign in as them.
    assert seed["people"]["consultant"]["auth_id"] == str(qa_auth_id("qa.consultant@example.com"))
    assert all(p["email"].endswith("@example.com") for p in seed["people"].values())


def test_qa_seed_again_adds_nothing(run_cli, db_session_factory) -> None:
    assert run_cli("qa-seed").exit_code == 0
    with db_session_factory() as db:
        before = (
            db.scalar(select(func.count()).select_from(SleepSession)),
            db.scalar(select(func.count()).select_from(BabyMember)),
            db.scalar(select(func.count()).select_from(Baby)),
        )
    again = run_cli("qa-seed")
    assert again.exit_code == 0, again.output
    assert "Sleeps added: 0" in again.output
    with db_session_factory() as db:
        after = (
            db.scalar(select(func.count()).select_from(SleepSession)),
            db.scalar(select(func.count()).select_from(BabyMember)),
            db.scalar(select(func.count()).select_from(Baby)),
        )
    assert after == before


def test_qa_seed_consultant_dates(db_session_factory) -> None:
    now = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)
    with db_session_factory() as db:
        res = QASeeder(db, get_settings()).seed(now=now, days=3)
        members = db.scalars(select(BabyMember).where(BabyMember.baby_id == res.full_baby_id))
        until = {m.user.email: m.access_until for m in members}
    assert until[PERSON["consultant"].email] == now + timedelta(days=30)
    assert until[PERSON["ended_consultant"].email] == now - timedelta(days=1)
    assert until[PERSON["parent2"].email] is None


def test_qa_seed_saves_details_for_both_babies_and_a_rerun_keeps_them(db_session_factory) -> None:
    """#486: both QA babies count as answered, so the "Tell us about {baby}" pop-up never
    covers the QA parents' screens; a rerun keeps what a tester saved since."""
    now = datetime(2026, 12, 8, 6, 0, tzinfo=UTC)  # 08:00 in Israel, when no log question shows
    with db_session_factory() as db:
        res = QASeeder(db, get_settings()).seed(now=now, days=3)
        db.commit()
        full, sparse = db.get(Baby, res.full_baby_id), db.get(Baby, res.sparse_baby_id)
        assert full is not None and sparse is not None
        assert full.details_saved_at is not None and sparse.details_saved_at is not None
        assert full.sex is not None  # Full Baby has answers, Sparse Baby was asked and skipped
        assert (sparse.sex, sparse.milk, sparse.feeding, sparse.solids) == (None,) * 4
        # A tester changes Full Baby's answers; the next seed must leave them alone.
        BabyDetailsService(db).save(
            full, BabyDetailsIn(sex=None, milk=None, feeding=None, solids=None, note="kept")
        )
        saved_at = full.details_saved_at
    with db_session_factory() as db:
        QASeeder(db, get_settings()).seed(now=now + timedelta(hours=1), days=3)
        db.commit()
        full = db.get(Baby, res.full_baby_id)
        assert full is not None
        assert (full.sex, full.details_note) == (None, "kept")
        assert full.details_saved_at == saved_at


# A Supabase pooler address, as in a staging or production .env (never contacted here).
POOLER_URL = "postgresql://postgres.abcd:pw@aws-1-eu-central-1.pooler.supabase.com:5432/postgres"


@pytest.fixture
def fresh_settings(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """Lets a test change the settings through the environment, read again afterwards."""
    get_settings.cache_clear()
    yield monkeypatch
    get_settings.cache_clear()


def test_remote_database_refused_without_environment_prod(run_cli, fresh_settings) -> None:
    """The setup the docs describe for `usage` / `demo-refresh`: a shell or .env with the
    staging or production DATABASE_URL, and ENVIRONMENT not set (so "dev")."""
    fresh_settings.delenv("ENVIRONMENT", raising=False)
    fresh_settings.setenv("DATABASE_URL", POOLER_URL)
    fresh_settings.setattr(cli, "get_sessionmaker", lambda: sessionmaker(make_engine(POOLER_URL)))
    r = run_cli("qa-seed")
    assert r.exit_code == 1
    assert "pooler.supabase.com" in r.output and "--allow-remote-db" in r.output


def test_check_target_rules() -> None:
    dev, prod = (
        Settings(environment="dev"),
        Settings(
            environment="prod",
            database_url=POOLER_URL,
            supabase_url="https://x.supabase.co",
            supabase_publishable_key="k",
            app_base_url="https://app.test",
        ),
    )
    clean: dict[str, str] = {}  # no PG* variables

    def ok(url: str, env: dict[str, str] = clean) -> None:
        check_target(dev, make_url(url), environ=env)

    def refused(url: str, env: dict[str, str] = clean) -> None:
        with pytest.raises(QASeedError, match="allow-remote-db"):
            check_target(dev, make_url(url), environ=env)
        check_target(dev, make_url(url), allow_remote_db=True, environ=env)  # the flag allows it
        with pytest.raises(QASeedError, match="production"):  # prod: never, even with the flag
            check_target(prod, make_url(url), allow_remote_db=True, environ=env)

    for local in (
        "sqlite:///x.db",
        "postgresql://u@localhost/t",
        "postgresql://u@127.0.0.1:5442/t",
        "postgresql://u@[::1]/t",
        "postgresql://u@/t",  # the local socket
        "postgresql://u@/t?host=/var/run/postgresql",
        "postgresql://u@localhost/t?host=localhost&host=/tmp",
    ):
        ok(local)
    # What psycopg really receives decides (review on #198), not only the URL's host part.
    for remote in (
        POOLER_URL,
        "postgresql://u:p@/x?host=db.example.com",
        "postgresql://u:p@localhost/x?host=db.example.com",
        "postgresql://u:p@localhost/x?host=localhost&host=db.example.com",
        "postgresql://u:p@localhost/x?hostaddr=203.0.113.5",
        "postgresql://u:p@localhost/x?service=staging",
        "mysql://u:p@localhost/x",
    ):
        refused(remote)
    # No host in the URL: local only while libpq has no host from the environment either.
    for var, value in (("PGHOST", "db.example.com"), ("PGHOSTADDR", "203.0.113.5")):
        refused("postgresql://u@/t", {var: value})
    refused("postgresql://u@localhost/t", {"PGSERVICE": "staging"})
    refused("postgresql://u@localhost/t", {"PGHOSTADDR": "203.0.113.5"})
    with pytest.raises(QASeedError, match="production"):
        check_target(prod, make_url("sqlite:///x.db"), allow_remote_db=True, environ=clean)


def test_seed_checks_the_target_itself(fresh_settings) -> None:
    """Any caller of QASeeder gets the check, not only the CLI; nothing is queried."""
    fresh_settings.delenv("ENVIRONMENT", raising=False)
    with sessionmaker(make_engine(POOLER_URL))() as db, pytest.raises(QASeedError):
        QASeeder(db, get_settings()).seed()


def test_production_refused_even_with_the_flag(run_cli, fresh_settings) -> None:
    fresh_settings.setenv("ENVIRONMENT", "prod")
    fresh_settings.setenv("DATABASE_URL", "postgresql://u:p@db.invalid:5432/x")
    fresh_settings.setenv("SUPABASE_URL", "https://x.supabase.co")
    r = run_cli("qa-seed", "--allow-remote-db")
    assert r.exit_code == 1
    assert "never runs in production" in r.output


def test_incomplete_production_settings_get_a_plain_refusal(run_cli, fresh_settings) -> None:
    """QA on #198: ENVIRONMENT=prod with a SQLite URL fails the settings' own check; the
    command says it refused instead of showing a traceback."""
    fresh_settings.setenv("ENVIRONMENT", "prod")
    fresh_settings.setenv("DATABASE_URL", "sqlite:///x.db")
    r = run_cli("qa-seed")
    assert r.exit_code == 1
    assert "qa-seed refused" in r.output and "nothing was written" in r.output
    assert r.exception is None or isinstance(r.exception, SystemExit)


def test_seed_never_relinks_a_person_to_another_account(db_session_factory) -> None:
    other = uuid.uuid4()
    with db_session_factory() as db:
        db.add(User(email=PERSON["parent1"].email, display_name="Someone", auth_id=other))
        db.commit()
    with db_session_factory() as db, pytest.raises(QASeedError, match="another Supabase"):
        QASeeder(db, get_settings()).seed(days=1)
    with db_session_factory() as db:
        user = db.scalar(select(User).where(User.email == PERSON["parent1"].email))
        assert user is not None
        assert (user.auth_id, user.display_name) == (other, "Someone")
        assert db.scalar(select(func.count()).select_from(Baby)) == 0


def test_seed_fills_in_a_missing_supabase_id(db_session_factory) -> None:
    """A QA person made earlier without an id (e.g. by create-user) gets the fixed one."""
    with db_session_factory() as db:
        db.add(User(email=PERSON["parent2"].email, display_name="Made by hand"))
        db.commit()
        QASeeder(db, get_settings()).seed(days=1)
        db.commit()
        user = db.scalar(select(User).where(User.email == PERSON["parent2"].email))
        assert user is not None
        assert user.auth_id == PERSON["parent2"].auth_id
        assert user.display_name == "Made by hand"  # nothing else changed
