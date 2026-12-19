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

from pathlib import Path

import pytest

from tests.helpers import NODE, run_node_test

TEST = Path(__file__).resolve().parent / "js" / "invite_email_result.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_invite_email_result_in_app_js() -> None:
    assert NODE is not None
    run_node_test(TEST)
