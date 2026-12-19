"""Unread comments on the screens (#20): the badge on the main screen and in the log header,
opening a thread marks it read, and the badge's links. The flows run in node with the real
functions from app.js (``tests/js/unread_comments.test.cjs``; skipped where node isn't
installed, CI has it). The browser flow with two members is
``tests/e2e/test_unread_comments.py``. The checks below pin the page pieces it relies on.
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test, static_text

TEST = Path(__file__).resolve().parent / "js" / "unread_comments.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_unread_comments_in_node() -> None:
    assert NODE is not None
    run_node_test(TEST)


def test_the_badges_are_on_the_main_screen_and_in_the_log() -> None:
    html = static_text("index.html")
    main = html.split('id="view-main"')[1].split("</section>")[0]
    log = html.split('id="view-log"')[1].split("</section>")[0]
    assert 'id="unread-main"' in main
    assert 'id="unread-log"' in log
