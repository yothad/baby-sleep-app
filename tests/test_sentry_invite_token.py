"""The invite token never reaches Sentry (#172 review).

Sentry's httpx integration (on whenever httpx is installed) records every request as a
breadcrumb with its URL and query. For the Supabase invite and sign-in-link calls that
query holds ``redirect_to=…?invite=<token>``, and anyone holding the token can join the
family. A failed invite logs an error, which Sentry turns into an event carrying the
breadcrumbs, so ``main.drop_invite_breadcrumbs`` must drop them.

Sentry is started with the app's own options and a transport that keeps the events in a
list: nothing leaves the machine, and Supabase is answered by an ``httpx.MockTransport``.
"""

import json
from collections.abc import Iterator

import pytest
import sentry_sdk
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from baby_sleep.main import drop_invite_breadcrumbs, sentry_options
from tests.test_invite_delivery import EXISTING_NEW, LINK, SECRET, FakeSupabase, message


class KeepEvents(Transport):
    """A Sentry transport that keeps every envelope instead of sending it."""

    def __init__(self, options=None):
        super().__init__(options)
        self.envelopes: list[Envelope] = []

    def capture_envelope(self, envelope: Envelope) -> None:
        self.envelopes.append(envelope)

    def text(self) -> str:
        return "\n".join(
            json.dumps(item.payload.json, default=str)
            for env in self.envelopes
            for item in env.items
            if item.payload.json is not None
        )


@pytest.fixture
def sentry() -> Iterator[KeepEvents]:
    from baby_sleep.config import get_settings

    keep = KeepEvents()
    options = sentry_options(get_settings().model_copy(update={"sentry_dsn": ""}))
    options["dsn"] = "https://public@sentry.invalid/1"  # never contacted: the transport keeps all
    sentry_sdk.init(**options, transport=keep)
    try:
        yield keep
    finally:
        sentry_sdk.flush()
        sentry_sdk.get_client().close()
        sentry_sdk.init()  # an inactive client again, as without SENTRY_DSN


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
