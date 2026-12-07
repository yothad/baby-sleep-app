"""A chat answer that arrives after Back + reopening the chat (#102).

The parent sends a question, taps Back before the answer arrives and opens the chat again (same
baby, or after switching baby). Before the fix, the late answer threw in app.js ("Cannot set
properties of null (setting 'outerHTML')"), that raw text showed in the error line, and the old
question was put back in the text box of the chat now shown: Send would then ask it again with a
new request id, or for the other baby.

Now each opening of the chat is a "visit" (``startChatVisit``); a question belongs to the visit
and the baby it was sent from, and its answer or error only touches that visit. Resends and checks
go to the baby the question was for. Send also waits while the history loads (#148), so a
question sent then can't be wiped by it.

The behaviour is checked in node with the real functions from app.js and a fake server
(``tests/js/chat_late_answer.test.cjs``; skipped where node isn't installed, CI has it). The
browser runs (EN + HE at 360 px, with a fake LLM that takes 5 s) are listed in the PR. One
code-shape test stays: the node test covers the 500 resend and the 504 check after a switch,
and this one keeps any later request in askChat / savedChatTurn from using the baby selected now.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "chat_late_answer.test.cjs"


def _function(name: str) -> str:
    """The source of one top-level function in app.js (up to its closing brace)."""
    js = (STATIC / "app.js").read_text("utf-8")
    m = re.search(rf"(?:async )?function {name}\(.*?\n}}\n", js, flags=re.S)
    assert m, name
    return m.group(0)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_late_chat_answer_in_node() -> None:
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


def test_resends_go_to_the_baby_the_question_was_for() -> None:
    """askChat and savedChatTurn never build the path from the baby selected now."""
    for name in ("askChat", "savedChatTurn"):
        body = _function(name)
        assert "babyPath(" not in body, name
        assert "chat.path" in body, name
