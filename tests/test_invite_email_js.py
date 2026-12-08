"""The invitation results in the app and the invite-email first visit (#172), run in node:
``tests/js/invite_email_result.test.cjs``.

The app said "Invitation sent" whenever SMTP was configured, even when the email never went.
Now the server says whether it really went. The node test loads the real functions from app.js
with a fake server and checks: the Family sheet's ``email_sent=false`` shows "The email
couldn't be sent: copy this link…" (EN and HE), never "sent", with a working copy button; the
consultant's "Add family" sends both invitations at once and lists any that didn't go, each
with its link to copy; a page opened from a Supabase invite email asks for a password and a
name, then puts the normal password screen back.

Skipped where node isn't installed (CI has it on the default runner image).
"""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "invite_email_result.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_invite_email_result_in_app_js() -> None:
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
