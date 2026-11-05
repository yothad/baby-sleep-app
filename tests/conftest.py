import os
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.config import Settings
from baby_sleep.db import get_db, make_engine
from baby_sleep.main import create_app
from baby_sleep.models import Baby, BabyMember, Base, Role, User
from baby_sleep.routers.auth import get_ip_throttle, get_throttle
from baby_sleep.security import hash_password

PASSWORD = "correct-horse-battery"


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
    get_throttle.cache_clear()  # fresh login-failure counters per test
    get_ip_throttle.cache_clear()
    app = create_app()

    def _db() -> Iterator[Session]:
        with db_session_factory() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    with TestClient(app) as c:
        yield c


@dataclass
class World:
    baby_id: str
    other_baby_id: str
    mom: dict[str, str]
    dad: dict[str, str]
    consultant: dict[str, str]
    stranger: dict[str, str]  # parent of a *different* baby


def _user(db: Session, email: str) -> User:
    u = User(email=email, display_name=email.split("@")[0], password_hash=hash_password(PASSWORD))
    db.add(u)
    return u


@pytest.fixture
def world(client, db_session_factory) -> World:
    with db_session_factory() as db:
        mom, dad = _user(db, "mom@x.com"), _user(db, "dad@x.com")
        cons, stranger = _user(db, "consultant@x.com"), _user(db, "stranger@x.com")
        baby, other = Baby(name="Gili"), Baby(name="Other")
        db.add_all([baby, other])
        db.flush()
        db.add_all(
            [
                BabyMember(baby_id=baby.id, user_id=mom.id, role=Role.PARENT),
                BabyMember(baby_id=baby.id, user_id=dad.id, role=Role.PARENT),
                BabyMember(baby_id=baby.id, user_id=cons.id, role=Role.CONSULTANT),
                BabyMember(baby_id=other.id, user_id=stranger.id, role=Role.PARENT),
            ]
        )
        db.commit()
        baby_id, other_id = str(baby.id), str(other.id)

    def headers(email: str) -> dict[str, str]:
        r = client.post("/api/auth/token", data={"username": email, "password": PASSWORD})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    return World(
        baby_id=baby_id,
        other_baby_id=other_id,
        mom=headers("mom@x.com"),
        dad=headers("dad@x.com"),
        consultant=headers("consultant@x.com"),
        stranger=headers("stranger@x.com"),
    )
