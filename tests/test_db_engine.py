"""The database engine's connection settings (``db.make_engine``).

#484: a Postgres connection that can't be opened must fail after a limit, with an error,
instead of waiting forever. The container runs ``alembic upgrade head`` (which goes through
``make_engine`` in ``migrations/env.py``) before uvicorn, so a hung connection there used to
leave a deploy silent for 15 minutes until Render gave up.
"""

import socket
import threading
from typing import Any

import pytest
from sqlalchemy import Engine, event
from sqlalchemy.exc import OperationalError

from baby_sleep import tuning
from baby_sleep.db import make_engine


class _Captured(Exception):
    """Raised by the test hook so no real connection is attempted."""


def _connect_params(engine: Engine) -> dict[str, Any]:
    """The keyword arguments the engine hands to the database driver's ``connect()``."""
    seen: dict[str, Any] = {}

    @event.listens_for(engine, "do_connect")
    def _capture(_dialect, _rec, _cargs, cparams):  # type: ignore[no-untyped-def]
        seen.update(cparams)
        raise _Captured

    with pytest.raises(_Captured):
        engine.connect()
    return seen


def test_postgres_engine_has_a_connect_timeout() -> None:
    engine = make_engine("postgresql+psycopg://u:p@db.example.invalid:5432/app")
    params = _connect_params(engine)
    assert params["connect_timeout"] == tuning.DB_CONNECT_TIMEOUT_SECONDS
    # The setting that was already there stays (Supabase's poolers, see db.py).
    assert params["prepare_threshold"] is None


def test_connect_timeout_is_ten_seconds() -> None:
    """The value Yotam chose on #484 (option A)."""
    assert tuning.DB_CONNECT_TIMEOUT_SECONDS == 10


def test_sqlite_engine_is_unchanged(tmp_path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'x.db'}")
    params = _connect_params(engine)
    assert "connect_timeout" not in params
    assert params["check_same_thread"] is False


def test_hung_postgres_server_fails_after_the_timeout(monkeypatch) -> None:
    """A server that accepts the TCP connection but never answers (what a stuck database or
    pooler looks like) makes ``connect()`` raise, instead of waiting without limit.

    The socket listens but nobody reads from it: the kernel completes the handshake, and
    the driver then waits for a reply that never comes. The timeout is lowered to 1 s for
    the test; the connect runs in a thread so a missing timeout fails the test instead of
    hanging it.
    """
    # raising=False: without the setting at all, the test shows the hang, not a missing name.
    monkeypatch.setattr(tuning, "DB_CONNECT_TIMEOUT_SECONDS", 1, raising=False)
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen(1)
    port = silent.getsockname()[1]
    outcome: list[BaseException | None] = []

    def _try_connect() -> None:
        engine = make_engine(f"postgresql+psycopg://u:p@127.0.0.1:{port}/app?sslmode=disable")
        try:
            with engine.connect():
                outcome.append(None)
        except BaseException as exc:  # the test inspects whatever was raised
            outcome.append(exc)

    worker = threading.Thread(target=_try_connect, daemon=True)
    try:
        worker.start()
        worker.join(timeout=8)
    finally:
        silent.close()
    assert not worker.is_alive(), "connect() was still waiting after 8 s: no timeout"
    assert len(outcome) == 1
    assert isinstance(outcome[0], OperationalError)
