"""The phone's chat request id (#71), run in node: ``tests/js/chat_request_id.test.cjs``.

Browsers on localhost and https always have ``crypto.randomUUID``, so a local run never takes
the "missing" path, and the server tests can't see how app.js picks the id. The node test loads
the real chat functions from app.js with a stubbed ``crypto.randomUUID`` and a fake server, and
checks that each new question gets a fresh v4 id straight from ``crypto.randomUUID``, that every
resend of it (500 resend, 409 checks, "Try again") reuses that id, that different questions never
share one, and that without ``crypto.randomUUID`` the question goes without an id and Send works.
It also checks that Try again sends its bubble's own text and keeps what the parent typed in the
box, and that a failed send puts its question back only in an empty box (#482).

Skipped where node isn't installed (CI has it on the default runner image).
"""

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test

TEST = Path(__file__).resolve().parent / "js" / "chat_request_id.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_chat_request_id_in_app_js() -> None:
    assert NODE is not None
    run_node_test(TEST)
