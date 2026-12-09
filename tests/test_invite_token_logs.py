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

from baby_sleep.services import family
from baby_sleep.services.invite_redaction import (
    holds_invite_token,
    mask_invite_tokens,
    scrub_invite_tokens,
)
from tests.test_sentry_invite_token import KeepEvents, sentry  # noqa: F401  (fixture)

FAKE_TOKEN = "fakeInviteToken0123456789abcdefXYZ_-"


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
            assert httpx.get(f"{live_server}/api/health").status_code == 200
            time.sleep(0.1)  # the access line is written just after the answer is sent
    finally:
        access.removeHandler(caplog.handler)
    lines = [r.getMessage() for r in caplog.records if r.name == "uvicorn.access"]
    assert token not in caplog.text
    # Each request is still logged, with the token masked and the rest unchanged.
    assert any('"GET /?invite=*** HTTP/1.1" 200' in line for line in lines), lines
    assert any('"GET /api/invitations/*** HTTP/1.1" 200' in line for line in lines), lines
    assert any('"POST /api/invitations/***/accept HTTP/1.1" 401' in line for line in lines)
    assert any('"GET /api/health HTTP/1.1" 200' in line for line in lines), lines


def test_sentry_event_of_invitation_request_has_no_token(sentry, client, monkeypatch):  # noqa: F811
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


def test_access_line_breadcrumb_is_masked(sentry):  # noqa: F811
    """uvicorn's access lines become Sentry breadcrumbs; they carry the masked path."""
    from baby_sleep.services.invite_redaction import mask_invite_tokens_in_access_log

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


def test_scrub_ignores_short_values():
    """``?invite=1`` isn't a real token: other ``1``s in the event stay as they are."""
    event = {"request": {"query_string": "invite=1"}, "extra": {"count": "1"}}
    assert scrub_invite_tokens(event) == {
        "request": {"query_string": "invite=***"},
        "extra": {"count": "1"},
    }
