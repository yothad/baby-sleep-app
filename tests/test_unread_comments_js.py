"""Unread comments on the screens (#20): the badge on the main screen and in the log header,
opening a thread marks it read, and the badge's links. The flows run in node with the real
functions from app.js (``tests/js/unread_comments.test.cjs``; skipped where node isn't
installed, CI has it). The browser flow with two members is
``tests/e2e/test_unread_comments.py``. The checks below pin the page pieces it relies on.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "unread_comments.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_unread_comments_in_node() -> None:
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


def test_the_badges_are_on_the_main_screen_and_in_the_log() -> None:
    html = (STATIC / "index.html").read_text("utf-8")
    main = html.split('id="view-main"')[1].split("</section>")[0]
    log = html.split('id="view-log"')[1].split("</section>")[0]
    assert 'id="unread-main"' in main
    assert 'id="unread-log"' in log
