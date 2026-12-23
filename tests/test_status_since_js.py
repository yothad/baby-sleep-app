"""The "since" line under Today's timer names the day when it isn't plainly recent (#222).

``tests/js/status_since.test.cjs`` runs app.js's ``sinceText`` in node with the real
todaybars.js and the English and Hebrew strings (skipped where node isn't installed; CI has
it): "since 06:00" for a time today or in the current sleep day, else "since Monday
21/12/2026 06:00", on the baby's clock. The screen at 360 px is checked in a real browser in
``tests/e2e/test_today.py``.
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test

TEST = Path(__file__).resolve().parent / "js" / "status_since.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_since_line_names_an_earlier_day_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)
