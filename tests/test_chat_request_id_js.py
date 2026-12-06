"""The phone's chat request id (#71), run in node: ``tests/js/chat_request_id.test.cjs``.

Browsers on localhost and https always have ``crypto.randomUUID``, so a local run never takes
the "missing" path, and the server tests can't see how app.js picks the id. The node test loads
the real chat functions from app.js with a stubbed ``crypto.randomUUID`` and a fake server, and
checks that each new question gets a fresh v4 id straight from ``crypto.randomUUID``, that every
resend of it (500 resend, 409 checks, "Try again") reuses that id, that different questions never
share one, and that without ``crypto.randomUUID`` the question goes without an id and Send works.

Skipped where node isn't installed (CI has it on the default runner image).
"""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "chat_request_id.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_chat_request_id_in_app_js() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        # TAP output whatever node's default reporter is (CI's node defaults to "spec").
        [NODE, "--test", "--test-reporter=tap", str(TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout
