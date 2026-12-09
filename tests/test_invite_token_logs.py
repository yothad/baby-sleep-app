"""The raw invite token never reaches the server access log or Sentry (#178).

uvicorn's access log writes each request's full path, and the invite link
(``/?invite=<token>``) and the invitation API (``/api/invitations/<token>``) carry the
token in it. The access-log test runs a real uvicorn server on a local port, with
uvicorn's own logging setup as in production (``Dockerfile``), because the test client
writes no access lines.
"""

import logging
import socket
import threading
import time
from collections.abc import Iterator
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
import sentry_sdk
import uvicorn
from fastapi import FastAPI
from fastapi.testclient import TestClient

from baby_sleep import main
from baby_sleep.security import INVITE_TOKEN_LENGTH
from baby_sleep.services import family, invite_redaction
from baby_sleep.services.invite_redaction import (
    holds_invite_token,
    mask_invite_tokens,
    mask_invite_tokens_in_access_log,
    scrub_invite_tokens,
    stripped_event,
)

# Shaped like a real token (43 characters from ``A-Z a-z 0-9 - _``), with a ``_`` and a
# ``-`` so the percent-escaped variants below have something to escape.
FAKE_TOKEN = "fakeInviteToken_0123456789-abcdefghijXYZxyz"
assert len(FAKE_TOKEN) == INVITE_TOKEN_LENGTH
# The same token with ``_`` and ``-`` percent-escaped: browsers decode it, the link works.
ESCAPED_TOKEN = FAKE_TOKEN.replace("_", "%5F").replace("-", "%2D")
# An invite link encoded twice inside ``redirect_to`` (e.g. by a link-wrapping redirect).
DOUBLE_ENCODED = f"redirect_to=https%253A%252F%252Fapp%252F%253Finvite%253D{FAKE_TOKEN}&x=1"


def _invite_token(client: TestClient, signup) -> str:  # type: ignore[no-untyped-def]
    """A real pending invitation token, made through the API (synthetic family)."""
    mom = signup("mom@example.com", "Mom")
    baby = client.post("/api/babies", headers=mom, json={"name": "Noa"}).json()
    r = client.post(
        f"/api/babies/{baby['id']}/invitations",
        headers=mom,
        json={"email": "partner@example.com", "role": "parent"},
    )
    return parse_qs(urlparse(r.json()["link"]).query)["invite"][0]


@pytest.fixture
def live_server(client: TestClient) -> Iterator[str]:
    """The test app served by a real uvicorn on a free local port; yields its base URL.

    ``uvicorn.Config`` applies uvicorn's default logging setup (``dictConfig``) after the
    app was created, as the production start command does."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app: FastAPI = client.app  # type: ignore[assignment]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, access_log=True))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_invite_token_not_in_access_log(client, signup, live_server, caplog):
    token = _invite_token(client, signup)
    access = logging.getLogger("uvicorn.access")
    access.addHandler(caplog.handler)  # uvicorn's access logger doesn't propagate to root
    try:
        with caplog.at_level(logging.INFO, logger="uvicorn.access"):
            assert httpx.get(f"{live_server}/?invite={token}").status_code == 200
            assert httpx.get(f"{live_server}/api/invitations/{token}").status_code == 200
            httpx.post(f"{live_server}/api/invitations/{token}/accept")  # 401: not signed in
            escaped = token.replace("_", "%5F").replace("-", "%2D")
            assert httpx.get(f"{live_server}/?invite={escaped}").status_code == 200
            double = DOUBLE_ENCODED.replace(FAKE_TOKEN, token)
            assert httpx.get(f"{live_server}/?{double}").status_code == 200
            assert httpx.get(f"{live_server}/api/health").status_code == 200
            time.sleep(0.1)  # the access line is written just after the answer is sent
    finally:
        access.removeHandler(caplog.handler)
    lines = [r.getMessage() for r in caplog.records if r.name == "uvicorn.access"]
    assert token not in caplog.text
    # No piece of the token either (an escaped one used to leak its tail, QA on #193).
    assert not any(token[i : i + 8] in caplog.text for i in range(0, len(token) - 8))
    # Each request is still logged, with the token masked and the rest unchanged.
    assert any('"GET /?invite=*** HTTP/1.1" 200' in line for line in lines), lines
    assert any('"GET /api/invitations/*** HTTP/1.1" 200' in line for line in lines), lines
    assert any('"POST /api/invitations/***/accept HTTP/1.1" 401' in line for line in lines)
    assert any("%253Finvite%253D***&x=1 HTTP/1.1" in line for line in lines), lines
    assert any('"GET /api/health HTTP/1.1" 200' in line for line in lines), lines


def test_sentry_event_of_invitation_request_has_no_token(sentry, client, monkeypatch):
    """An error while answering an invitation URL becomes a Sentry event with the request
    URL and query, and the stack frames' local variables; none may hold the token."""

    def broken_lookup(db, raw_token):  # type: ignore[no-untyped-def]
        raise RuntimeError("database hiccup")

    monkeypatch.setattr(family, "get_invitation_by_token", broken_lookup)
    app: FastAPI = client.app  # type: ignore[assignment]
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.get(f"/api/invitations/{FAKE_TOKEN}?invite={FAKE_TOKEN}").status_code == 500
    sentry_sdk.flush()
    text = sentry.text()
    assert "database hiccup" in text  # the event was sent
    assert "/api/invitations/***" in text and "invite=***" in text
    assert FAKE_TOKEN not in text


def test_access_line_breadcrumb_is_masked(sentry):
    """uvicorn's access lines become Sentry breadcrumbs; they carry the masked path."""
    mask_invite_tokens_in_access_log()
    access = logging.getLogger("uvicorn.access")
    level = access.level
    access.setLevel(logging.INFO)
    try:
        with sentry_sdk.isolation_scope():
            path = f"/?invite={FAKE_TOKEN}"
            access.info('%s - "%s %s HTTP/%s" %d', "127.0.0.1:5", "GET", path, "1.1", 200)
            sentry_sdk.capture_message("something else went wrong")
    finally:
        access.setLevel(level)
    sentry_sdk.flush()
    text = sentry.text()
    assert "GET /?invite=***" in text
    assert FAKE_TOKEN not in text


@pytest.mark.parametrize(
    ("raw", "masked"),
    [
        (f"/?invite={FAKE_TOKEN}", "/?invite=***"),
        (f"/api/invitations/{FAKE_TOKEN}", "/api/invitations/***"),
        (f"/api/invitations/{FAKE_TOKEN}/accept", "/api/invitations/***/accept"),
        (
            f"https://x.supabase.co/auth/v1/otp?redirect_to=https%3A%2F%2Fapp%2F%3Finvite%3D{FAKE_TOKEN}&a=1",
            "https://x.supabase.co/auth/v1/otp?redirect_to=https%3A%2F%2Fapp%2F%3Finvite%3D***&a=1",
        ),
        (f"/?invite={ESCAPED_TOKEN} HTTP/1.1", "/?invite=*** HTTP/1.1"),
        (f"/?invite={FAKE_TOKEN.replace('_', '%255F')}&a=1", "/?invite=***&a=1"),
        (
            f"/?{DOUBLE_ENCODED}",
            "/?redirect_to=https%253A%252F%252Fapp%252F%253Finvite%253D***&x=1",
        ),
        # An encoded ``&`` after the token ends it: the rest of ``redirect_to`` is kept.
        (f"invite%3D{FAKE_TOKEN}%26type%3Dinvite", "invite%3D***%26type%3Dinvite"),
        ("/api/babies/b1/invitations", "/api/babies/b1/invitations"),  # no token: unchanged
        ("/api/health", "/api/health"),
    ],
)
def test_mask_invite_tokens(raw, masked):
    assert mask_invite_tokens(raw) == masked


@pytest.mark.parametrize(
    ("text", "holds"),
    [
        (f"GET /?invite={FAKE_TOKEN} HTTP/1.1", True),
        (f"GET /api/invitations/{FAKE_TOKEN}/accept", True),
        ("GET /api/invitations/***/accept", False),  # already masked
        ("https://x.supabase.co/auth/v1/invite", True),  # the #172 Supabase calls
        (f"GET /?{DOUBLE_ENCODED}", True),
        ("GET /api/babies/b1/invitations", False),
    ],
)
def test_holds_invite_token(text, holds):
    assert holds_invite_token(text) is holds


def test_scrub_masks_bare_token_found_in_a_url():
    event = {
        "request": {"url": f"http://h/api/invitations/{FAKE_TOKEN}"},
        "frames": [{"vars": {"token": f"'{FAKE_TOKEN}'", "n": 3}}],
    }
    assert scrub_invite_tokens(event) == {
        "request": {"url": "http://h/api/invitations/***"},
        "frames": [{"vars": {"token": "'***'", "n": 3}}],
    }


@pytest.mark.parametrize(
    "url",
    [f"http://h/?invite={ESCAPED_TOKEN}", f"http://h/?{DOUBLE_ENCODED}"],
    ids=["escaped", "double-encoded"],
)
def test_scrub_finds_escaped_and_double_encoded_tokens(url):
    event = {"request": {"url": url}, "frames": [{"vars": {"t": f"'{FAKE_TOKEN}'"}}]}
    scrubbed = scrub_invite_tokens(event)
    assert scrubbed["frames"][0]["vars"]["t"] == "'***'"
    assert "***" in scrubbed["request"]["url"]
    assert FAKE_TOKEN not in str(scrubbed) and ESCAPED_TOKEN not in str(scrubbed)


def test_scrub_masks_dict_keys():
    event = {"request": {"url": f"http://h/?invite={FAKE_TOKEN}"}, "extra": {FAKE_TOKEN: 1}}
    assert scrub_invite_tokens(event)["extra"] == {"***": 1}


def test_scrub_only_hunts_real_shaped_tokens():
    """``?invite=get_invitation_by_token`` is masked where it is, but the function of that
    name elsewhere in the event is not."""
    event = {
        "request": {"query_string": "invite=get_invitation_by_token"},
        "frames": [{"function": "get_invitation_by_token"}],
    }
    assert scrub_invite_tokens(event) == {
        "request": {"query_string": "invite=***"},
        "frames": [{"function": "get_invitation_by_token"}],
    }


def test_scrub_ignores_short_values():
    """``?invite=1`` isn't a real token: other ``1``s in the event stay as they are."""
    event = {"request": {"query_string": "invite=1"}, "extra": {"count": "1"}}
    assert scrub_invite_tokens(event) == {
        "request": {"query_string": "invite=***"},
        "extra": {"count": "1"},
    }


def test_failed_scrub_sends_a_stripped_event(sentry, monkeypatch):
    """If masking fails, the error still reaches Sentry, without request data, local
    variables, breadcrumbs or the error message (any of which may hold a token)."""

    def broken_scrub(event):  # type: ignore[no-untyped-def]
        raise ValueError("scrub bug")

    monkeypatch.setattr(main, "scrub_invite_tokens", broken_scrub)
    with sentry_sdk.isolation_scope():
        sentry_sdk.add_breadcrumb(message=f"GET /?invite={FAKE_TOKEN}")
        token = FAKE_TOKEN  # a local variable Sentry would normally show
        try:
            raise RuntimeError(f"failed for {token}")
        except RuntimeError:
            sentry_sdk.capture_exception()
    sentry_sdk.flush()
    text = sentry.text()
    assert "Event stripped" in text and "RuntimeError" in text
    assert "test_failed_scrub_sends_a_stripped_event" in text  # where it happened
    assert FAKE_TOKEN not in text and "breadcrumbs" not in text


def test_token_of_a_new_invitation_not_in_sentry(sentry, client, signup, monkeypatch):
    """An error while an invitation is being created: the raw token is in no URL yet, only
    in the local variable ``raw`` of ``family.create_invitation``, which Sentry's scrubber
    filters (``TOKEN_VARIABLE_NAMES``)."""
    made: list[str] = []
    token_made: list[bool] = []  # a separate flag: the failing frame mustn't see `made`
    real_new_token = family.new_invite_token
    real_get_settings = family.get_settings

    def recording_new_token() -> tuple[str, str]:
        raw, token_hash = real_new_token()
        made.append(raw)
        token_made.append(True)
        return raw, token_hash

    def settings_failing_after_the_token():  # type: ignore[no-untyped-def]
        if token_made:  # the next step after the token is made reads the settings
            raise RuntimeError("settings unavailable")
        return real_get_settings()

    monkeypatch.setattr(family, "new_invite_token", recording_new_token)
    monkeypatch.setattr(family, "get_settings", settings_failing_after_the_token)
    mom = signup("mom@example.com", "Mom")
    baby = client.post("/api/babies", headers=mom, json={"name": "Noa"}).json()
    app: FastAPI = client.app  # type: ignore[assignment]
    with TestClient(app, raise_server_exceptions=False) as c:
        r = c.post(
            f"/api/babies/{baby['id']}/invitations",
            headers=mom,
            json={"email": "partner@example.com", "role": "parent"},
        )
    assert r.status_code == 500 and len(made) == 1
    sentry_sdk.flush()
    text = sentry.text()
    assert "settings unavailable" in text and "[Filtered]" in text
    assert made[0] not in text


@pytest.mark.parametrize(
    "event",
    [
        {"exception": {"values": [None]}},
        {"exception": {"values": ["x"]}},
        {"exception": {"values": 5}},
        {"exception": {"values": [{"type": "E", "stacktrace": "not a dict"}]}},
        {"exception": {"values": [{"type": "E", "stacktrace": {"frames": "x"}}]}},
        {"exception": "x"},
        {"level": ["not", "a", "string"]},
        "not an event",
        None,
    ],
)
def test_stripped_event_never_raises(event):
    """The fallback runs because the event was unexpected, so it must cope with any shape."""
    out = stripped_event(event)
    assert out["message"].startswith("Event stripped")
    assert not isinstance(out.get("level"), list)


def test_stripped_event_falls_back_to_fixed_event(monkeypatch):
    """Even an error inside the stripping itself still gives an event to send."""

    def broken(exc):  # type: ignore[no-untyped-def]
        raise TypeError("unexpected")

    monkeypatch.setattr(invite_redaction, "_stripped_exception", broken)
    event = {"exception": {"values": [{"type": "E"}]}, "request": {"url": "x"}}
    assert stripped_event(event) == {
        "level": "error",
        "message": "Event stripped: masking invite tokens in it failed (#178).",
    }


def test_stripped_event_keeps_types_and_locations():
    event = {
        "level": "error",
        "request": {"url": f"http://h/?invite={FAKE_TOKEN}"},
        "exception": {
            "values": [
                {
                    "type": "RuntimeError",
                    "value": f"failed for {FAKE_TOKEN}",
                    "stacktrace": {
                        "frames": [{"filename": "a.py", "function": "f", "lineno": 3, "vars": {}}]
                    },
                }
            ]
        },
    }
    out = stripped_event(event)
    assert out["exception"]["values"] == [
        {
            "type": "RuntimeError",
            "value": "(hidden)",
            "stacktrace": {"frames": [{"filename": "a.py", "function": "f", "lineno": 3}]},
        }
    ]
    assert FAKE_TOKEN not in str(out) and "request" not in out
