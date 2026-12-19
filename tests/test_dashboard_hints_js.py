"""The phone side of the data-quality hints (#36).

The wording runs in node with the real ``hintsHtml()`` from app.js and the real English
strings (``tests/js/dashboard_hints.test.cjs``; skipped where node isn't installed, CI has
it). The API side is in ``test_stats_hints.py``, the browser run in ``tests/e2e``.
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test

TEST = Path(__file__).resolve().parent / "js" / "dashboard_hints.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_dashboard_hints_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)
