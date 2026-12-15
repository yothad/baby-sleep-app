"""The real app as its own process, on a fresh database (#42).

Shared by the smoke tests (the app really starts, migrations apply to an empty database)
and the browser tests in ``tests/e2e/`` (which drive this server with Chromium).

``LiveServer`` makes an empty SQLite file, runs ``alembic upgrade head`` on it (as Render
does on deploy), then starts uvicorn on a free local port and waits for ``/api/health``.
The server runs in a temporary folder, so a developer's own ``.env`` (real keys, a real
database) is never read; every setting it needs is passed explicitly:

* Supabase: a made-up project URL that is never contacted, and the tests' shared HS256
  secret, so tokens signed by the tests are accepted (the fake sign-in).
* No Supabase secret key (invitations give the copy link, never an email), no LLM
  (chat off), no Sentry.
"""

import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from types import TracebackType
from typing import IO, Self

import httpx
from alembic import command
from alembic.config import Config

from tests.conftest import TEST_JWT_SECRET, TEST_SUPABASE_URL

ROOT = Path(__file__).resolve().parents[1]
STARTUP_TIMEOUT_S = 30
# The only variables passed on from the test's own environment: what Python, uv and a
# subprocess need to run. Everything the app reads comes from LiveServer.env, so a key in a
# developer's shell (today's or one added later) never reaches the server under test.
PASSED_ON = (
    *("PATH", "HOME", "LANG", "TMPDIR", "TEMP", "TMP", "VIRTUAL_ENV"),
    # Windows: Python and uv look for their folders here.
    *("SYSTEMROOT", "USERPROFILE", "LOCALAPPDATA", "APPDATA"),
    # A test run under a fake clock (libfaketime, #202): without these the server runs on
    # the real clock while pytest signs tokens on the fake one, and every sign-in is a 401.
    # FAKETIME_SHARED (set by libfaketime) and FAKETIME_DONT_RESET=1 keep the server's fake
    # clock in step with pytest's instead of restarting it. All unset in a normal run and CI.
    *("TZ", "LD_PRELOAD", "FAKETIME", "FAKETIME_DONT_RESET", "FAKETIME_SHARED"),
)


def free_port() -> int:
    """A TCP port nothing listens on right now (the OS picks it)."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def alembic_config(database_url: str) -> Config:
    """An Alembic config pointed at ``database_url`` (env.py reads ``-x url=...``), without
    alembic.ini's logging setup, which would take over pytest's logging."""
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    cfg.cmd_opts = type("Opts", (), {"x": [f"url={database_url}"]})()  # type: ignore[assignment]
    return cfg


def migrate(database_url: str) -> None:
    """``alembic upgrade head`` on ``database_url``, as a deploy does."""
    command.upgrade(alembic_config(database_url), "head")


class LiveServer:
    """``with LiveServer(tmp_dir) as server: httpx.get(server.url + "/api/health")``.

    ``workdir`` holds the database file and the server's log (``server.log``, read it when a
    test fails). ``env`` adds or overrides settings."""

    def __init__(self, workdir: Path, env: dict[str, str] | None = None) -> None:
        self.workdir = workdir
        self.port = free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.database_url = f"sqlite:///{workdir / 'app.db'}"
        self.log_path = workdir / "server.log"
        self.env = {
            "ENVIRONMENT": "dev",
            "DATABASE_URL": self.database_url,
            "APP_BASE_URL": self.url,
            # Never contacted: the browser tests replace supabase-js with a stub
            # (tests/e2e/fake_supabase.js). Same as tests/conftest.py, so its tokens work.
            "SUPABASE_URL": TEST_SUPABASE_URL,
            "SUPABASE_PUBLISHABLE_KEY": "sb_publishable_e2e",
            # The tests' own secret: the server accepts the tokens they sign.
            "SUPABASE_JWT_SECRET": TEST_JWT_SECRET,
            "SUPABASE_SECRET_KEY": "",
            "LLM_BASE_URL": "",
            "LLM_FALLBACK_BASE_URL": "",
            "SENTRY_DSN": "",
            # Plenty for a test run that sends many invitations from one person.
            "INVITES_PER_HOUR": "1000",
            **(env or {}),
        }
        self._proc: subprocess.Popen[bytes] | None = None
        self._log: IO[bytes] | None = None

    def process_env(self) -> dict[str, str]:
        """The environment of the server and CLI processes: the few basics in
        ``PASSED_ON`` from ours, then the app's settings from ``self.env``."""
        basics = {k: v for k in PASSED_ON if (v := os.environ.get(k)) is not None}
        return {**basics, **self.env}

    def run_cli(self, *args: str) -> str:
        """Run ``baby-sleep <args>`` against this server's database; returns its output."""
        done = subprocess.run(  # noqa: S603 - our own CLI with fixed arguments
            [sys.executable, "-m", "baby_sleep.cli", *args],
            cwd=self.workdir,
            env=self.process_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        if done.returncode != 0:
            raise RuntimeError(f"baby-sleep {' '.join(args)} failed:\n{done.stdout}{done.stderr}")
        return done.stdout

    def start(self) -> None:
        """Migrate the empty database, start uvicorn and wait until it answers."""
        migrate(self.database_url)
        self._log = self.log_path.open("wb")
        self._proc = subprocess.Popen(  # noqa: S603 - fixed command: uvicorn serving our app
            [
                sys.executable,
                "-m",
                "uvicorn",
                "baby_sleep.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(self.port),
                "--log-level",
                "warning",
            ],
            cwd=self.workdir,  # no .env here
            env=self.process_env(),
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(f"The server stopped at start-up:\n{self.log()}")
            try:
                if httpx.get(f"{self.url}/api/health", timeout=1).status_code == 200:
                    return
            except httpx.TransportError:
                pass
            time.sleep(0.1)  # polling the start-up, not waiting on the app's behaviour
        self.stop()
        raise RuntimeError(f"The server did not answer within {STARTUP_TIMEOUT_S} s:\n{self.log()}")

    def stop(self) -> None:
        """Stop the server (politely, then firmly)."""
        if self._proc is None:
            return
        self._proc.terminate()
        try:
            self._proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()
        self._proc = None
        if self._log is not None:
            self._log.close()
            self._log = None

    def log(self) -> str:
        """What the server printed so far (warnings and errors)."""
        return self.log_path.read_text(errors="replace") if self.log_path.exists() else ""

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.stop()
