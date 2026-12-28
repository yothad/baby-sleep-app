"""No request body and no frame variables reach Sentry, so a request's free text and the
sign-in token don't go out that way (#465; error messages that quote values: #540).

Sentry's Starlette integration sends a JSON request body with an error event even with
``send_default_pii=False``, and the stack frames' local variables hold it too (FastAPI's
``body_bytes`` and ``json_body``, the route's ``body``). #455 kept the baby details note out
for its own two requests; here every request that carries free text is checked: sleep notes,
comments, general notes, chat questions, the invitee's email and the parent's name. Before
#465 the frame variables ``scope`` and ``request`` also held the request headers, so the
sign-in token was in every error event; each case checks it too.

Each case forces a 500 by making the database commit fail, with Sentry started with the
app's own options and a transport that keeps the events locally (the ``sentry`` fixture).
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from baby_sleep.main import sentry_options
from tests.conftest import World

# The text that must never reach Sentry: unusual enough to find in an event's JSON.
SECRET = "PRIVATE-TEXT-465 woke screaming at grandma's"
SECRET_EMAIL = "private-invitee-465@example.com"
HICCUP = "database hiccup 465"


def _ago(minutes: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()


def _sleep(world: World) -> str:
    return f"/api/babies/{world.baby_id}/sleep"


def _add_sleep(client: TestClient, world: World) -> str:
    """A finished sleep to edit, saved before the database starts failing."""
    r = client.post(
        _sleep(world), headers=world.mom, json={"start_at": _ago(180), "end_at": _ago(120)}
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _stop_case(client: TestClient, world: World) -> dict[str, Any]:
    """A WAKE UP of a running sleep that has a note. The stop request itself sends no text
    (it has no notes field), and the note didn't reach the event even before #465: this case
    guards the frame variables and the sign-in token, which it caught going out."""
    r = client.post(f"{_sleep(world)}/start", headers=world.mom, json={"notes": SECRET})
    assert r.status_code == 201, r.text
    return {"method": "POST", "url": f"{_sleep(world)}/stop", "headers": world.mom, "json": {}}


# Each case: (name, prepare before the failure -> request kwargs). The request is the one
# that fails with a 500; ``secret`` is what must not be in its Sentry event.
Case = Callable[[TestClient, World], dict[str, Any]]

CASES: dict[str, Case] = {
    "sleep add": lambda c, w: {
        "method": "POST",
        "url": _sleep(w),
        "headers": w.mom,
        "json": {"start_at": _ago(90), "end_at": _ago(30), "notes": SECRET},
    },
    "sleep add several": lambda c, w: {
        "method": "POST",
        "url": f"{_sleep(w)}/bulk",
        "headers": w.mom,
        "json": {"rows": [{"start_at": _ago(90), "end_at": _ago(30), "notes": SECRET}]},
    },
    "sleep edit": lambda c, w: {
        "method": "PATCH",
        "url": f"{_sleep(w)}/{_add_sleep(c, w)}",
        "headers": w.mom,
        "json": {"notes": SECRET},
    },
    "sleep start with a note": lambda c, w: {
        "method": "POST",
        "url": f"{_sleep(w)}/start",
        "headers": w.mom,
        "json": {"notes": SECRET},
    },
    "sleep stop: no frame variables or sign-in token": _stop_case,
    "sleep comment": lambda c, w: {
        "method": "POST",
        "url": f"/api/babies/{w.baby_id}/comments",
        "headers": w.consultant,
        "json": {"body": SECRET, "sleep_session_id": _add_sleep(c, w)},
    },
    "general note": lambda c, w: {
        "method": "POST",
        "url": f"/api/babies/{w.baby_id}/comments",
        "headers": w.mom,
        "json": {"body": SECRET},
    },
    "chat question": lambda c, w: {
        "method": "POST",
        "url": f"/api/babies/{w.baby_id}/chat",
        "headers": w.mom,
        "json": {"message": SECRET},
    },
    "invitee email": lambda c, w: {
        "method": "POST",
        # The other baby has one parent, so a second parent may be invited.
        "url": f"/api/babies/{w.other_baby_id}/invitations",
        "headers": w.stranger,
        "json": {"email": SECRET_EMAIL, "role": "parent"},
    },
    "parent's name": lambda c, w: {
        "method": "PATCH",
        "url": "/api/me",
        "headers": w.mom,
        "json": {"display_name": SECRET},
    },
}


def _events(sentry: Any) -> list[dict[str, Any]]:
    """The error events the transport kept (not sessions or other envelope items)."""
    return [
        item.payload.json
        for env in sentry.envelopes
        for item in env.items
        if item.type == "event" and item.payload.json is not None
    ]


@pytest.mark.parametrize("name", list(CASES))
def test_a_500_sends_no_free_text_to_sentry(
    name: str,
    sentry: Any,
    client: TestClient,
    world: World,
    chat: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Given Sentry on and a request carrying a family's free text, when the database fails
    while answering it, then the answer is 500 and an event is sent that keeps the error
    type, message, code locations and URL, but holds the text nowhere (not the request
    body, not a frame's local variables, not a breadcrumb)."""
    chat()  # a configured chatbot, so the chat question reaches the database
    request = CASES[name](client, world)

    def broken_commit(self: Session) -> None:
        raise RuntimeError(HICCUP)

    monkeypatch.setattr(Session, "commit", broken_commit)
    app: FastAPI = client.app  # type: ignore[assignment]
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.request(**request).status_code == 500
    sentry_sdk.flush()

    [event] = [e for e in _events(sentry) if HICCUP in json.dumps(e, default=str)]
    text = json.dumps(event, default=str)
    assert "PRIVATE-TEXT-465" not in text
    assert "private-invitee-465" not in text
    token = request["headers"]["Authorization"].split()[-1]
    assert (
        token not in text
    )  # the sign-in token stays out (it was in the frames' "scope" before #465)
    # What finds and fixes the error is still there.
    [exc] = [v for v in event["exception"]["values"] if v["type"] == "RuntimeError"]
    assert exc["value"] == HICCUP
    frames = exc["stacktrace"]["frames"]
    assert any(f.get("filename", "").endswith(".py") and f.get("lineno") for f in frames)
    assert not any("vars" in f for f in frames)  # no frame's local variables at all
    assert event["request"]["url"].endswith(request["url"].split("?")[0])
    assert event["request"]["method"] == request["method"]


def test_sentry_options_keep_bodies_and_frame_variables_out() -> None:
    """The two switches that keep the text out, checked by name so a later edit that turns
    one back on fails here, with this reason, and not only in the slower request tests."""
    from baby_sleep.config import get_settings

    options = sentry_options(get_settings())
    assert options["max_request_body_size"] == "never"  # no request body in any event
    assert options["include_local_variables"] is False  # no frame variables in any event
    assert options["send_default_pii"] is False  # no cookies, headers, IPs or user
