"""Staying signed in (#28), run in node: ``tests/js/session_refresh.test.cjs``.

The installed app used to show the log-in screen after a while, because a token refresh that
failed for a temporary reason (no network, a server restarting) signed the person out. The node
test loads the vendored supabase-js and the real session code from app.js with a fake Supabase
Auth and API, and checks: an expired access token is refreshed and the app opens; a refresh that
fails for a temporary reason shows the "can't reach the server" screen and keeps the session; only
Supabase refusing the refresh token (or the server refusing a brand-new token) signs out, with
"Please log in again"; and coming back to the app refreshes the session before calling the API.

Skipped where node isn't installed (CI has it on the default runner image).
"""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "session_refresh.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_session_refresh_in_app_js() -> None:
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
