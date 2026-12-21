"""Small helpers shared by the test files (#129).

They used to be copied into each test file, word for word; now they live here once:

- ``ROOT``: the repository's folder (the one with ``pyproject.toml``);
- ``STATIC``: the phone app's folder (``src/baby_sleep/static``);
- ``static_text(name)``: the text of a file in it, as many tests check the page, the scripts
  and the styles as text (``static_text("app.js")``);
- ``app_function(name)`` and ``app_function_block(name)``: the source of a top-level function
  in ``app.js``, for tests that check what a function does as text (two cuts, see each);
- ``locale_strings(lang)``: the app's strings in ``locales/<lang>.json``, as a dict;
- ``page_section(view)`` and ``page_sheet(dialog_id)``: the markup of one screen
  (``<section id=...>``) or one sheet (``<dialog id=...>``) of ``index.html``;
- ``born_months_before(d, months)``: a birth date that makes a baby ``months`` old on ``d``;
- ``set_access_until(factory, member_id, until)`` and ``sleep_row(factory, sleep_id)``: set a
  member's ``access_until`` straight in the database, and read one sleep row back from it;
- ``served_api_routes(app)``: every API route the app serves, with its full path, read from
  the app itself (the routes of each included router and the routes defined on the app);
- ``NODE`` and ``run_node_test(path)``: run one of the node tests in ``tests/js`` and fail with
  node's output unless every test in it passed. Tests that use it are skipped where node isn't
  installed (``@pytest.mark.skipif(NODE is None, ...)``); CI has node.

Tested by ``tests/test_helpers.py``.
"""

import json
import re
import shutil
import subprocess
import uuid
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from pathlib import Path

from fastapi import FastAPI
from fastapi.routing import APIRoute
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import BabyMember, SleepSession

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")


def static_text(name: str) -> str:
    """The text of ``src/baby_sleep/static/<name>``, read as UTF-8 (the files are UTF-8)."""
    return (STATIC / name).read_text("utf-8")


def locale_strings(lang: str) -> dict[str, str]:
    """The app's strings in ``locales/<lang>.json`` (``"en"`` or ``"he"``), key to text."""
    data: dict[str, str] = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    return data


def page_section(view: str) -> str:
    """The HTML of ``<section id="view">``, up to the next screen, sheet or the tab bar."""
    rest = static_text("index.html").split(f'<section id="{view}"')[1]
    return re.split(r'<section id="view-|<dialog |<nav id="tabbar"', rest)[0]


def page_sheet(dialog_id: str) -> str:
    """The markup of ``<dialog id=...>`` up to its end."""
    rest = static_text("index.html").split(f'<dialog id="{dialog_id}"')[1]
    return rest.split("</dialog>")[0]


def app_function(name: str) -> str:
    """The source of a top-level function in app.js, up to the next top-level line.

    The next top-level line is the first one that starts in column 0, which is usually the
    function's own closing ``}``: so the result is the function without that last brace.
    """
    match = re.search(
        rf"^(?:async )?function {name}\(.*?(?=^\S)", static_text("app.js"), re.S | re.M
    )
    assert match, f"{name} not found in app.js"
    return match.group(0)


def app_function_block(name: str) -> str:
    """The source of one top-level function in app.js, up to its closing brace.

    Unlike ``app_function`` the result ends with the closing ``}`` (the first ``}`` alone on a
    line) and its newline, and the name doesn't have to be at the start of a line.
    """
    js = static_text("app.js")
    m = re.search(rf"(?:async )?function {name}\(.*?\n}}\n", js, flags=re.S)
    assert m, name
    return m.group(0)


def born_months_before(d: date, months: int) -> datetime:
    """A birth date that makes a baby exactly ``months`` (completed) old on ``d``."""
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return datetime(y, m + 1, min(d.day, 28), tzinfo=UTC)


def set_access_until(
    factory: sessionmaker[Session], member_id: str, until: datetime | None
) -> None:
    """Set a member's ``access_until`` in the database (``None``: no end date)."""
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(member_id))
        assert m is not None
        m.access_until = until
        db.commit()


def sleep_row(factory: sessionmaker[Session], sid: str) -> SleepSession:
    """The sleep row with id ``sid``, read in a session of its own."""
    with factory() as s:
        row = s.get(SleepSession, uuid.UUID(sid))
        assert row is not None
        return row


def run_node_test(test_file: Path, env: Mapping[str, str] | None = None) -> None:
    """Run ``node --test`` on ``test_file`` and fail unless it ran tests and all of them passed.

    The TAP reporter is asked for by name, because node's default reporter differs between
    versions (CI's node defaults to "spec") and the check below reads TAP's summary lines.
    "# pass 0" is refused too: a file whose tests were all skipped or never registered would
    otherwise pass silently. ``env`` replaces the environment (e.g. to set ``TZ``); by default
    node gets this process's environment.
    """
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(test_file)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env=None if env is None else dict(env),
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def served_api_routes(app: FastAPI) -> list[tuple[str, APIRoute]]:
    """Every API route ``app`` serves, as ``(full path, route)`` pairs.

    Read from the app itself, so a route defined in ``main.py`` or in a new router counts as
    soon as the app serves it. With this FastAPI version ``app.routes`` holds each included
    router as one entry (not its routes), so the walk goes into it (``original_router``) and
    adds the prefix given when it was included (none today: the prefixes are on the routers).
    Older or newer FastAPI versions that list the routes flat are read the same way. The
    static files mount (``/``) has no API routes and is skipped.
    """
    found: list[tuple[str, APIRoute]] = []

    def walk(routes: Iterable[object], prefix: str) -> None:
        for route in routes:
            if isinstance(route, APIRoute):
                found.append((prefix + route.path, route))
                continue
            inner = getattr(route, "original_router", None)
            if inner is not None:
                context = getattr(route, "include_context", None)
                walk(inner.routes, prefix + getattr(context, "prefix", ""))

    walk(app.routes, "")
    return found
