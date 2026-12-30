"""Database engine and session handling (SQLAlchemy 2.0)."""

from collections.abc import Iterator
from functools import lru_cache
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep import tuning
from baby_sleep.config import get_settings


def make_engine(url: str) -> Engine:
    """The app's engine for ``url`` (SQLite locally, Postgres in production).

    ``hide_parameters=True`` on both: by default SQLAlchemy writes a failed statement's
    values into the error message ("[parameters: ...]"), and that message reaches Sentry
    and the server log. The values can be a parent's free text (the baby details note,
    sleep notes, comments, chat), so they are left out; the error type and SQL stay (#455).

    Postgres also gets a connect timeout (``tuning.DB_CONNECT_TIMEOUT_SECONDS``, #484): a
    connection that can't be opened raises ``OperationalError`` after that many seconds per
    address the host name resolves to, instead of psycopg's default of 130 s per address.
    The container runs ``alembic upgrade head`` (through this function, ``migrations/env.py``)
    before uvicorn, so a connect that hangs at start fails sooner, with the error in the log.
    """
    if url.startswith("sqlite"):
        # Make sure the folder for a file-based SQLite DB exists.
        db_path = url.split("///", 1)[-1]
        if db_path and db_path != ":memory:":
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        engine = create_engine(url, hide_parameters=True, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_conn, _record):  # type: ignore[no-untyped-def]
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")  # SQLite ignores FKs unless asked
            cur.close()

        return engine
    return create_engine(
        url,
        hide_parameters=True,  # see the docstring: no parent text in error messages
        pool_pre_ping=True,  # survive connections dropped by the hosted DB / pooler
        pool_recycle=300,
        pool_size=3,
        max_overflow=2,  # 3 users don't need more; keeps us well under free-tier limits
        # Supabase's poolers don't support server-side prepared statements.
        # connect_timeout: give up opening a connection after this many seconds (#484).
        connect_args={
            "prepare_threshold": None,
            "connect_timeout": tuning.DB_CONNECT_TIMEOUT_SECONDS,
        },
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
