"""Fixtures for the browser tests (#42). Run them with ``uv run pytest -m e2e``.

One live server (``tests/live_server.py``: real uvicorn, a database made by the migrations)
and one Chromium for the whole run; every test gets its own pages and, usually, its own
fresh family, so tests don't depend on each other. ``qa_seed`` holds the families made by
``baby-sleep qa-seed`` (two parents, an active consultant, one whose access ended).

Chromium: Playwright's own (``uv run playwright install chromium`` once, on a machine that
doesn't have it; the cloud sessions already do). Every test here is marked ``e2e``, which a
plain ``uv run pytest`` leaves out.

When a test fails: its screenshots are in ``test-results/e2e/<test>/`` and the end of the
live server's log is in its report. A Playwright trace is there too only when tracing was on
(on GitHub Actions, or ``E2E_TRACE=1``; ``harness.trace_on``, #559); otherwise the report says
how to get one: ``E2E_TRACE=1 uv run pytest -m e2e --lf``. In CI, download the job's
``e2e-failures`` artifact and open a trace with ``uv run playwright show-trace trace0.zip``.
"""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Browser, sync_playwright

from baby_sleep.services.qa_seed import PERSON
from tests.e2e.harness import PASSWORD, TRACE, TRACE_HINT, App, FakeAuth, Person
from tests.live_server import LiveServer

HERE = Path(__file__).resolve().parent
# Where a failed test leaves its traces and screenshots (git-ignored; CI uploads it).
ARTIFACTS = HERE.parents[1] / "test-results" / "e2e"


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Mark every test in this folder ``e2e`` (before ``-m`` picks the tests to run)."""
    for item in items:
        if Path(str(item.fspath)).is_relative_to(HERE):
            item.add_marker(pytest.mark.e2e)


@pytest.fixture(scope="session")
def server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
    with LiveServer(tmp_path_factory.mktemp("e2e")) as s:
        yield s


@pytest.fixture(scope="session")
def qa_seed(server: LiveServer) -> dict[str, Any]:
    """``baby-sleep qa-seed --json`` on the live server's database (the command itself, so
    it is tested too)."""
    out = server.workdir / "qa-seed.json"
    server.run_cli("qa-seed", "--json", str(out))
    seed: dict[str, Any] = json.loads(out.read_text())
    return seed


@pytest.fixture(scope="session")
def fake_auth(qa_seed: dict[str, Any]) -> FakeAuth:
    """The fake Supabase Auth, knowing the QA people (password ``PASSWORD``)."""
    auth = FakeAuth()
    for p in PERSON.values():
        auth.add(Person(p.email, p.name, p.account_type.value, PASSWORD, p.auth_id))
    return auth


@pytest.fixture(scope="session")
def browser() -> Iterator[Browser]:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        yield b
        b.close()


@pytest.fixture
def app(
    request: pytest.FixtureRequest, browser: Browser, server: LiveServer, fake_auth: FakeAuth
) -> Iterator[App]:
    """Pages of the app for one test. Fails the test if the page threw a JavaScript error
    (the kind of bug #9 was). When the test failed, its traces and screenshots go to
    ``test-results/e2e/<test>/`` and the server's log into the report."""
    a = App(browser, server.url, fake_auth)
    yield a
    failed = getattr(request.node, "e2e_call_failed", False)
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in request.node.name)
    a.close(failed_dir=ARTIFACTS / safe_name if failed else None)
    assert not a.page_errors, f"JavaScript errors on the page: {a.page_errors}"


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Any:
    """On a failure, add the end of the live server's log to the report, and, when no trace was
    recorded, how to get one."""
    report = yield
    if report.when == "call":
        item.e2e_call_failed = report.failed  # type: ignore[attr-defined]  # read by `app`
    srv = item.funcargs.get("server") if hasattr(item, "funcargs") else None
    if report.failed and isinstance(srv, LiveServer):
        report.sections.append(("live server log (last 3000 chars)", srv.log()[-3000:]))
        if not TRACE:
            report.sections.append(("how to get a trace", TRACE_HINT))
    return report
