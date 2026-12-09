"""The invite token never reaches Sentry (#172 review).

Sentry's httpx integration (on whenever httpx is installed) records every request as a
breadcrumb with its URL and query. For the Supabase invite and sign-in-link calls that
query holds ``redirect_to=…?invite=<token>``, and anyone holding the token can join the
family. A failed invite logs an error, which Sentry turns into an event carrying the
breadcrumbs, so ``main.drop_invite_breadcrumbs`` must drop them.

Sentry is started with the app's own options and a transport that keeps the events in a
list (the ``sentry`` fixture in ``conftest.py``): nothing leaves the machine, and
Supabase is answered by an ``httpx.MockTransport``.
"""

import pytest
import sentry_sdk

from baby_sleep.main import drop_invite_breadcrumbs
from tests.test_invite_delivery import EXISTING_NEW, LINK, SECRET, FakeSupabase, message


@pytest.mark.parametrize(
    "fake",
    [
        FakeSupabase(status=401, body={"error_code": "no_authorization"}),
        FakeSupabase(status=422, body=EXISTING_NEW, otp_status=429),
    ],
    ids=["invite-fails", "sign-in-link-fails"],
)
def test_failed_invite_event_has_no_token(sentry, fake):
    with sentry_sdk.isolation_scope():
        sentry_sdk.add_breadcrumb(category="test", message="before the invite")
        assert not fake.sender().send(message()).sent
    sentry_sdk.flush()
    text = sentry.text()
    assert "Supabase" in text and "before the invite" in text  # an event with breadcrumbs
    assert "synthetic-token" not in text and "invite%3D" not in text
    assert SECRET not in text


def test_breadcrumb_filter_keeps_other_requests():
    other = {"category": "httplib", "data": {"url": "https://api.groq.com/openai/v1/chat"}}
    assert drop_invite_breadcrumbs(other, {}) is other
    for path in ("/auth/v1/invite", "/auth/v1/otp"):
        crumb = {
            "category": "httplib",
            "data": {"url": f"https://x.supabase.co{path}", "http.query": f"redirect_to={LINK}"},
        }
        assert drop_invite_breadcrumbs(crumb, {}) is None
