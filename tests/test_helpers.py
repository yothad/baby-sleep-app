"""The shared test helpers (#129): ``tests/helpers.py`` and ``tests/js/helpers.cjs``.

``run_node_test`` is checked on small node test files written for the test: one that passes,
one that fails, and one whose only test is skipped (which must fail too, as "# pass 0").
The page and app.js helpers are checked on the real files; the database helpers on the test
database with a synthetic baby.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.main import create_app
from baby_sleep.models import BabyMember
from tests.conftest import World
from tests.helpers import (
    NODE,
    ROOT,
    STATIC,
    app_function,
    app_function_block,
    born_months_before,
    locale_strings,
    page_section,
    page_sheet,
    run_node_test,
    served_api_routes,
    set_access_until,
    sleep_row,
    static_text,
)

JS_HELPERS_TEST = Path(__file__).resolve().parent / "js" / "helpers.test.cjs"


def test_root_is_the_repository() -> None:
    assert (ROOT / "pyproject.toml").is_file()
    assert STATIC.is_relative_to(ROOT)


def test_static_is_the_phone_app_folder() -> None:
    assert STATIC.is_dir()
    assert (STATIC / "index.html").is_file()
    assert STATIC.parts[-3:] == ("src", "baby_sleep", "static")


def test_static_text_reads_the_file_as_utf8() -> None:
    assert static_text("app.js") == (STATIC / "app.js").read_bytes().decode("utf-8")
    # he.json holds Hebrew, so a wrong encoding would show here.
    assert any("\u0590" <= ch <= "\u05ff" for ch in static_text("locales/he.json"))


def test_static_text_fails_for_a_missing_file() -> None:
    with pytest.raises(FileNotFoundError):
        static_text("no-such-file.js")


def test_app_function_stops_before_the_closing_brace() -> None:
    """``app_function``: from ``function name(`` up to the next line in column 0."""
    source = app_function("escapeHtml")
    assert source.startswith("function escapeHtml(s) {\n")
    assert source.endswith(";\n")  # the body's last line; the "}" is the next top-level line
    assert source in static_text("app.js")


def test_app_function_finds_async_functions() -> None:
    """``app_function`` also finds ``async function name(``."""
    assert app_function("token").startswith("async function token(")


def test_app_function_block_ends_with_the_closing_brace() -> None:
    source = app_function_block("escapeHtml")
    assert source.startswith("function escapeHtml(s) {\n")
    assert source.endswith("\n}\n")
    assert source == app_function("escapeHtml") + "}\n"


def test_app_function_helpers_fail_for_a_missing_function() -> None:
    with pytest.raises(AssertionError, match=r"noSuchFunction not found in app\.js"):
        app_function("noSuchFunction")
    with pytest.raises(AssertionError, match="noSuchFunction"):
        app_function_block("noSuchFunction")


def test_locale_strings_reads_both_languages() -> None:
    en, he = locale_strings("en"), locale_strings("he")
    assert en["more.notesNew"] == "Notes, {n} new"
    assert any("\u0590" <= ch <= "\u05ff" for ch in he["more.notesNew"])


def test_page_section_cuts_one_screen() -> None:
    more = page_section("view-more")
    assert f'<section id="view-more"{more}' in static_text("index.html")
    assert '<section id="view-' not in more and "<dialog " not in more
    # view-more is the last screen, so this checks the cut at the tab bar.
    assert '<nav id="tabbar"' not in more


def test_page_sheet_cuts_one_sheet_up_to_its_end() -> None:
    sheet = page_sheet("invite-dialog")
    assert f'<dialog id="invite-dialog"{sheet}</dialog>' in static_text("index.html")
    assert "</dialog>" not in sheet


@pytest.mark.parametrize(
    ("on", "months", "born"),
    [
        (date(2026, 3, 15), 9, datetime(2025, 6, 15, tzinfo=UTC)),
        (date(2026, 1, 31), 1, datetime(2025, 12, 28, tzinfo=UTC)),  # day capped at 28
        (date(2026, 5, 10), 0, datetime(2026, 5, 10, tzinfo=UTC)),
    ],
)
def test_born_months_before(on: date, months: int, born: datetime) -> None:
    assert born_months_before(on, months) == born


def test_set_access_until_and_sleep_row(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Both work on the test database: an end date is set and cleared, a sleep is read back."""
    until = datetime(2026, 1, 1, tzinfo=UTC)
    set_access_until(db_session_factory, world.consultant_member_id, until)
    with db_session_factory() as db:
        member = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert member is not None and member.access_until is not None
        assert member.access_until.replace(tzinfo=UTC) == until
    set_access_until(db_session_factory, world.consultant_member_id, None)
    with db_session_factory() as db:
        member = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert member is not None and member.access_until is None

    now = datetime.now(UTC).replace(microsecond=0)
    body = {
        "start_at": (now - timedelta(hours=2)).isoformat(),
        "end_at": (now - timedelta(hours=1)).isoformat(),
    }
    r = client.post(f"/api/babies/{world.baby_id}/sleep", json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    row = sleep_row(db_session_factory, r.json()["id"])
    assert str(row.id) == r.json()["id"]
    with pytest.raises(AssertionError):
        sleep_row(db_session_factory, "00000000-0000-0000-0000-000000000000")


def _node_file(tmp_path: Path, body: str) -> Path:
    path = tmp_path / "sample.test.cjs"
    path.write_text(
        '"use strict";\nconst test = require("node:test");\n'
        'const assert = require("node:assert/strict");\n' + body,
        "utf-8",
    )
    return path


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_passes_when_every_test_passes(tmp_path: Path) -> None:
    run_node_test(_node_file(tmp_path, 'test("ok", () => assert.equal(1, 1));\n'))


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_fails_with_nodes_output(tmp_path: Path) -> None:
    sample = _node_file(tmp_path, 'test("sums", () => assert.equal(1 + 1, 3));\n')
    with pytest.raises(AssertionError, match="sums"):
        run_node_test(sample)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_fails_when_nothing_ran(tmp_path: Path) -> None:
    sample = _node_file(tmp_path, 'test("later", { skip: true }, () => {});\n')
    with pytest.raises(AssertionError, match="# pass 0"):
        run_node_test(sample)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_run_node_test_passes_the_environment(tmp_path: Path) -> None:
    sample = _node_file(tmp_path, 'test("tz", () => assert.equal(process.env.TZ, "Asia/Tokyo"));\n')
    run_node_test(sample, env={"TZ": "Asia/Tokyo", "PATH": ""})
    with pytest.raises(AssertionError):
        run_node_test(sample, env={"TZ": "UTC", "PATH": ""})


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_js_helpers_in_node() -> None:
    """``topLevel`` and ``constLine`` in tests/js/helpers.cjs (tests/js/helpers.test.cjs)."""
    run_node_test(JS_HELPERS_TEST)


def test_served_api_routes_walks_into_included_routers() -> None:
    """A route on the app, a router's route, and a router included in a router with a
    prefix of its own: each comes back with its full path, the static mount is left out."""
    app = FastAPI()
    outer = APIRouter(prefix="/api/outer")
    inner = APIRouter()

    @app.get("/api/on-app")
    def on_app() -> None: ...

    @outer.get("/here")
    def here() -> None: ...

    @inner.post("/{baby_id}/deep")
    def deep() -> None: ...

    outer.include_router(inner, prefix="/inner")
    app.include_router(outer, prefix="/v1")
    app.mount("/", StaticFiles(directory=STATIC), name="static")
    paths = {(path, route.name) for path, route in served_api_routes(app)}
    assert paths == {
        ("/api/on-app", "on_app"),
        ("/v1/api/outer/here", "here"),
        ("/v1/api/outer/inner/{baby_id}/deep", "deep"),
    }


def test_served_api_routes_reads_the_real_app() -> None:
    paths = {path for path, _ in served_api_routes(create_app())}
    assert {"/api/health", "/api/babies/{baby_id}/sleep/status", "/api/me"} <= paths
