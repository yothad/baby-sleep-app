"""The phone side of the data-quality hints (#36).

The wording runs in node with the real ``hintsHtml()`` from app.js and the real English
strings (``tests/js/dashboard_hints.test.cjs``; skipped where node isn't installed, CI has
it). The API side is in ``test_stats_hints.py``, the browser run in ``tests/e2e``.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "dashboard_hints.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_dashboard_hints_in_node() -> None:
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
