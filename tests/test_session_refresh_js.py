"""Staying signed in (#28), run in node: ``tests/js/session_refresh.test.cjs``.

The installed app used to show the log-in screen after a while, because a token refresh that
failed for a temporary reason (no network, a server restarting) signed the person out. The node
test loads the vendored supabase-js and the real session code from app.js with a fake Supabase
Auth and API, and checks: an expired access token is refreshed and the app opens; a refresh that
fails for a temporary reason shows the "can't reach the server" screen and keeps the session; only
Supabase refusing the refresh token (or the server refusing a brand-new token) signs out, with
"Please log in again"; and coming back to the app refreshes the session before calling the API.

#114: after a temporary refresh failure supabase-js answers refreshes from a cached failure for
60 s. The node test checks that "Try again" (and the automatic retries), the `online` event and
coming back to the app still send a refresh within those 60 s, that a refused refresh token still
leads to log-in, and that the first open shows the offline screen after 10 s rather than ~25 s.

Skipped where node isn't installed (CI has it on the default runner image).
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "session_refresh.test.cjs"
APP_JS = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static" / "app.js"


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


def test_online_event_runs_on_online() -> None:
    """#114: the `online` listener is onOnline(), the function the node test checks."""
    app_js = APP_JS.read_text("utf-8")
    assert re.search(r'window\.addEventListener\("online", onOnline\);', app_js)
