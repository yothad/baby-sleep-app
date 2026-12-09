"""``baby-sleep qa-seed`` (#42): the synthetic QA families the browser tests and QA use."""

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select

from baby_sleep.config import get_settings
from baby_sleep.models import Baby, BabyMember, SleepSession
from baby_sleep.services.qa_seed import PERSON, QASeeder, qa_auth_id
from tests.conftest import auth_headers


def _headers(key: str) -> dict[str, str]:
    """A test token for a QA person: their fixed Supabase id and email (the fake sign-in)."""
    p = PERSON[key]
    return auth_headers(p.auth_id, p.email)


def _sleeps(factory, baby_id: str) -> int:  # type: ignore[no-untyped-def]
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
        res = QASeeder(db).seed(now=now, days=3)
        members = db.scalars(select(BabyMember).where(BabyMember.baby_id == res.full_baby_id))
        until = {m.user.email: m.access_until for m in members}
    assert until[PERSON["consultant"].email] == now + timedelta(days=30)
    assert until[PERSON["ended_consultant"].email] == now - timedelta(days=1)
    assert until[PERSON["parent2"].email] is None


def test_qa_seed_refuses_production(run_cli, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "prod")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db.invalid:5432/x")
    monkeypatch.setenv("APP_BASE_URL", "https://app.test")
    get_settings.cache_clear()
    try:
        r = run_cli("qa-seed")
    finally:
        get_settings.cache_clear()
    assert r.exit_code == 1
    assert "never runs in production" in r.output
