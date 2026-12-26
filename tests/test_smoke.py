"""Smoke tests (#42): the app starts, answers its health check, serves its main pages, and
its migrations build an empty database. Marked ``smoke``: ``uv run pytest -m smoke`` runs
only these, in a few seconds, before anything slower (CI's e2e job runs them first).

Two levels:
* ``test_real_server_*`` start the app as its own process (uvicorn), on a database made
  from nothing by ``alembic upgrade head``, exactly as a deploy does.
* the rest use the in-process test client, for the pages and endpoints one by one.
"""

import json
import socket
import uuid
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from sqlalchemy import inspect

from baby_sleep import tuning
from baby_sleep.db import make_engine
from baby_sleep.models import Base
from tests.conftest import auth_headers
from tests.live_server import LiveServer, alembic_config, migrate

pytestmark = pytest.mark.smoke

# The files the phone app needs to open (index.html loads these).
SHELL = (
    "/",
    "/app.js",
    "/shared.js",
    "/i18n.js",
    "/styles.css",
    "/locales/en.json",
    "/locales/he.json",
    "/manifest.webmanifest",
    "/sw.js",
    # The trends screen (#33): its code and the chart library it loads when it opens.
    "/trends.js",
    "/vendor/plotly-basic-4.3.1.min.js",
    # The weekly summary page (#23).
    "/summary.js",
)


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
    with LiveServer(tmp_path_factory.mktemp("smoke")) as s:
        yield s


def test_real_server_starts_and_is_healthy(server: LiveServer) -> None:
    r = httpx.get(f"{server.url}/api/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_real_server_answers_head_on_health(server: LiveServer) -> None:
    """#414: an uptime monitor that sends HEAD sees the same 200 as GET, with no body."""
    r = httpx.head(f"{server.url}/api/health")
    assert r.status_code == 200
    assert r.content == b""


def test_real_server_serves_the_app_and_signs_people_in(server: LiveServer) -> None:
    page = httpx.get(f"{server.url}/")
    assert page.status_code == 200
    assert 'id="big-btn"' in page.text
    cfg = httpx.get(f"{server.url}/api/config").json()
    assert cfg["supabase_url"].startswith("https://")
    # A signed test token is accepted, and the first call creates the account.
    me = httpx.get(f"{server.url}/api/me", headers=auth_headers(uuid.uuid4(), "smoke@example.com"))
    assert me.status_code == 200, me.text
    assert me.json()["babies"] == []
    assert httpx.get(f"{server.url}/api/me").status_code == 401


@pytest.mark.parametrize("path", SHELL)
def test_app_shell_files(client: TestClient, path: str) -> None:
    r = client.get(path)
    assert r.status_code == 200, path
    assert r.content


def test_main_endpoints_answer(client: TestClient, signup) -> None:
    """The calls behind the main screen, the log and the dashboard, on a new baby."""
    h = signup("smoke.parent@example.com")
    baby = client.post("/api/babies", json={"name": "Smoke Baby"}, headers=h)
    assert baby.status_code == 201, baby.text
    b = f"/api/babies/{baby.json()['id']}"
    for path in (
        "/api/me",
        f"{b}/sleep/status",
        f"{b}/sleep",
        f"{b}/sleep/prompt",
        f"{b}/stats",
        f"{b}/stats?days=30",
        f"{b}/stats/typical",
        f"{b}/members",
        f"{b}/comments",
        f"{b}/comments/unread",  # "n new comments" (#20)
        f"{b}/sleep/export.csv",
        f"{b}/stats/hints",  # the dashboard's "some days look incomplete" (#36)
        f"{b}/stats/weekly",  # the weekly summary page (#23)
    ):
        r = client.get(path, headers=h)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text[:200]}"


def test_real_server_refuses_a_big_upload_before_receiving_it(server: LiveServer) -> None:
    """#247: an upload whose Content-Length is over the limit is answered "too big" at once.
    Only the headers and a few bytes are sent; a server that waited for the 5 MB it was
    promised would never answer, and the read would time out."""
    host, port = server.url.removeprefix("http://").split(":")
    path = f"/api/babies/{uuid.uuid4()}/sleep/import?dry_run=true"
    size = 5 * tuning.IMPORT_MAX_BYTES
    with socket.create_connection((host, int(port)), timeout=10) as sock:
        sock.sendall(
            f"POST {path} HTTP/1.1\r\nHost: {host}\r\n"
            f"Content-Type: multipart/form-data; boundary=x\r\nContent-Length: {size}\r\n\r\n"
            "--x\r\n".encode()
        )
        answer = b""
        while b"\r\n\r\n" not in answer or not answer.rstrip().endswith(b"}"):
            chunk = sock.recv(65536)
            if not chunk:
                break
            answer += chunk
    head, _, body = answer.partition(b"\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 422"), answer
    assert json.loads(body)["detail"][0]["type"] == "too_big"


def test_migrations_build_an_empty_database(tmp_path: Path) -> None:
    """``alembic upgrade head`` on an empty file gives exactly the tables in models.py, and
    the database can go all the way down and up again."""
    url = f"sqlite:///{tmp_path / 'empty.db'}"
    migrate(url)
    engine = make_engine(url)
    try:
        assert set(Base.metadata.tables) <= set(inspect(engine).get_table_names())
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
        assert diff == [], f"models.py and the migrations differ: {diff}"
    finally:
        engine.dispose()
    cfg = alembic_config(url)
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
