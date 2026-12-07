"""The chat box's "is there anything to send?" check (#119), run in node.

``tests/js/chat_invisible_question.test.cjs`` loads the real ``hasVisibleText`` and
``onChatSend`` from app.js and checks that Send with only invisible characters (a zero-width
space from a paste, say) sends nothing, while real questions with invisible characters inside
(Hebrew with an RTL mark, a ZWJ emoji) are sent as typed.

A second test checks that the phone and the server use the same rule: every code point the
app treats as invisible is one ``ChatAsk`` refuses, and the other way round.

Skipped where node isn't installed (CI has it on the default runner image).
"""

import json
import os
import shutil
import subprocess
import sys
import unicodedata
from pathlib import Path

import pytest
from pydantic import ValidationError

from baby_sleep.schemas import ChatAsk

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "chat_invisible_question.test.cjs"


def _run_node(*args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    assert NODE is not None
    return subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, *args, str(TEST)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=env,
    )


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_chat_invisible_question_in_app_js() -> None:
    # TAP output whatever node's default reporter is (CI's node defaults to "spec").
    run = _run_node("--test", "--test-reporter=tap")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def _server_refuses(ch: str) -> bool:
    try:
        ChatAsk(message=ch)
    except ValidationError:
        return True
    return False


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_app_and_server_agree_on_invisible_characters(tmp_path: Path) -> None:
    out = tmp_path / "invisible.json"
    run = _run_node(env={**os.environ, "LIST_INVISIBLE_CODE_POINTS": str(out)})
    assert run.returncode == 0, run.stdout + run.stderr
    listed = json.loads(out.read_text())
    app, node_unassigned = set(listed["invisible"]), set(listed["unassigned"])
    server = {
        cp
        for cp in range(sys.maxunicode + 1)
        if not 0xD800 <= cp <= 0xDFFF and _server_refuses(chr(cp))
    }
    assert server, "the server refuses nothing?"
    # node's and Python's Unicode tables can be a version apart: ignore code points that
    # either of them doesn't know yet (unassigned, "Cn"), so a newer table on one side (a CI
    # update) doesn't fail the test while the code is fine (review on #140).
    differ = {
        cp
        for cp in app ^ server
        if unicodedata.category(chr(cp)) != "Cn" and cp not in node_unassigned
    }
    assert not differ, sorted(f"U+{cp:04X}" for cp in differ)
