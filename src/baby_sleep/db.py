"""Database engine and session handling (SQLAlchemy 2.0)."""

from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.config import get_settings


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        # Make sure the folder for a file-based SQLite DB exists.
        db_path = url.split("///", 1)[-1]
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # type: ignore[no-untyped-def]
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")  # SQLite ignores FKs unless asked
            cur.close()

        return engine
    return create_engine(
        url,
        pool_pre_ping=True,  # survive connections dropped by the hosted DB / pooler
        pool_recycle=300,
        pool_size=3,
        max_overflow=2,  # 3 users don't need more; keeps us well under free-tier limits
        # Supabase's poolers don't support server-side prepared statements.
        connect_args={"prepare_threshold": None},
    )


@lru_cache
def get_engine() -> Engine:
    return make_engine(get_settings().database_url)


@lru_cache
def get_sessionmaker() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: one DB session per request."""
    with get_sessionmaker()() as session:
        yield session
