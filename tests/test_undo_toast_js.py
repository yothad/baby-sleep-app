"""Undo on the toast after a big-button tap, the delete confirmation, and reopen (#76, #18).

The toast flows run in node with the real functions from app.js and a fake server that keeps
the rules of ``services/sleep.py`` (``tests/js/undo_toast.test.cjs``; skipped where node isn't
installed, CI has it). The server side is in ``test_undo_reopen.py``; the browser runs (EN +
HE at 360 and 320 px) are listed in the PR. The checks below pin the page pieces they use.
"""

import re
from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test, static_text

TEST = Path(__file__).resolve().parent / "js" / "undo_toast.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_undo_toast_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)


def test_page_has_the_confirmation_and_the_reopen_button() -> None:
    html = static_text("index.html")
    assert re.search(r'<dialog id="delete-dialog"', html)
    for el in ("delete-warning", "delete-confirm", "delete-cancel", "sleep-reopen"):
        assert f'id="{el}"' in html, el
    # Delete no longer arms itself on a first tap: the confirmation asks instead.
    js = static_text("app.js")
    assert "manual.tapAgain" not in js


def test_mistap_minute_matches_the_server() -> None:
    """The toast chooses "remove" vs "reopen" with the same minute the server enforces."""
    from baby_sleep.services.sleep import MISTAP_MAX

    js = static_text("tuning.js")  # app.js imports it from there (#152)
    m = re.search(r"^export const MISTAP_MINUTES = (\d+);", js, flags=re.M)
    assert m and int(m.group(1)) * 60 == MISTAP_MAX.total_seconds()


def test_undo_only_after_a_stop() -> None:
    """Only the double tap's WAKE UP offers Undo (#76); SLEEP and a real WAKE UP don't."""
    js = static_text("app.js")
    assert "undo && isSleeping && isMistap(sleep)" in js
    assert "/reopen`, { method" not in js.split("async function undoMistap")[1].split("\n}\n")[0]
