"""A duration never breaks inside on screen (#78).

``tests/js/duration_wrap.test.cjs`` runs app.js's ``fmtDur`` in node with the English and
Hebrew strings (skipped where node isn't installed; CI has it): its spaces are no-break
spaces, and its text is otherwise the locale's own. The screens are checked at 360 px in a
real browser in ``tests/e2e/test_duration_wrap.py``.
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test

TEST = Path(__file__).resolve().parent / "js" / "duration_wrap.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_durations_stay_whole_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)
