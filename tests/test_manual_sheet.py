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
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.conftest import World
from tests.helpers import NODE, locale_strings, run_node_test, static_text

TEST = Path(__file__).resolve().parent / "js" / "manual_sheet.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_manual_sheet_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)


def test_manual_form_uses_its_own_translated_checks() -> None:
    """No browser tooltip: the form opts out of the browser's own checks. That no stale
    ``max`` blocks a recent wake-up is tested by behaviour in the node test above."""
    html = static_text("index.html")
    assert re.search(r'<form id="manual-form"[^>]*\bnovalidate\b', html)


def test_the_long_sleep_question_in_the_sheet_is_amber() -> None:
    """#236: "Is this right?" in the Add / Edit sheet is a question, not an error: amber
    (--warn) when it says so, like Add several's (#164); a real problem stays a red line."""
    rule = re.search(r"#manual-error\.is-warning\s*\{([^}]*)\}", static_text("styles.css"))
    assert rule, "no amber rule for the Add / Edit sheet's question"
    assert "color: var(--warn)" in rule.group(1)
    assert '<p class="error" id="manual-error" role="alert">' in static_text("index.html")


def test_long_sleep_question_is_in_both_languages() -> None:
    """The sheet's second sentence (#236) is in English and Hebrew; the first is Add several's."""
    for lang in ("en", "he"):
        strings = locale_strings(lang)
        assert strings["manual.err.checkLong"].strip(), lang
        assert "{dur}" in strings["bulk.warn.long"], lang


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
