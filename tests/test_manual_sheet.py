"""The Add / Edit sleep sheet keeps accepting a recent wake-up time (#77).

``openManual()`` used to set the "Woke up" field's ``max`` once, to the minute the sheet
opened. The browser's own form check then refused any later minute, so after a minute or two a
valid wake-up "1 minute ago" was blocked with an untranslated tooltip and nothing was sent.

The sheet now has ``novalidate`` (like the "Earlier…" sheet) and ``onSaveManual()`` checks
the times itself at the moment of saving, with messages from the locale files. The server
keeps its own future check (422 on ``POST /sleep``, 409 on ``PATCH``), tested in
``test_sleep.py``.

The behaviour runs in node with the real functions from app.js, a fake clock and a fake form
that blocks a submit the way a browser does (``tests/js/manual_sheet.test.cjs``; skipped
where node isn't installed, CI has it). The Playwright runs (EN + HE, 360 px) are in the PR.
"""

import re
import shutil
import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import World

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "manual_sheet.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_manual_sheet_in_node() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_manual_form_uses_its_own_translated_checks() -> None:
    """No browser tooltip: the form opts out, and no stale ``max`` is set at open time."""
    html = (STATIC / "index.html").read_text("utf-8")
    assert re.search(r'<form id="manual-form"[^>]*\bnovalidate\b', html)
    js = (STATIC / "app.js").read_text("utf-8")
    assert "f.end_at.max = toLocalInput(new Date());" not in js


def _iso_minutes_from_now(n: int) -> str:
    """An ISO time n minutes from now (UTC; negative = ago), whole minutes like the picker."""
    at = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(minutes=n)
    return at.isoformat()


def test_server_accepts_a_recent_wake_up_and_refuses_a_future_one(
    client: TestClient, world: World
) -> None:
    """What the sheet sends: a wake-up a minute ago is saved, one 2 minutes ahead is not."""
    base = f"/api/babies/{world.baby_id}/sleep"
    future = {"start_at": _iso_minutes_from_now(-60), "end_at": _iso_minutes_from_now(2)}
    r = client.post(base, json=future, headers=world.mom)
    assert r.status_code == 422, r.text

    recent = {"start_at": _iso_minutes_from_now(-60), "end_at": _iso_minutes_from_now(-1)}
    r = client.post(base, json=recent, headers=world.mom)
    assert r.status_code == 201, r.text
    sid = r.json()["id"]

    # Edit: the same rule, the server's own check (#11).
    r = client.patch(f"{base}/{sid}", json={"end_at": _iso_minutes_from_now(2)}, headers=world.mom)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "Wake-up time cannot be in the future"
    r = client.patch(f"{base}/{sid}", json={"end_at": _iso_minutes_from_now(0)}, headers=world.mom)
    assert r.status_code == 200, r.text
