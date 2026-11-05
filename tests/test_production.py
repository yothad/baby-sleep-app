"""Production hardening: login throttling, password change, health check, prod settings."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from baby_sleep.config import Settings
from baby_sleep.main import create_app
from baby_sleep.services.login_throttle import LoginThrottle
from tests.conftest import PASSWORD

STRONG_SECRET = "x" * 48
PG_URL = "postgresql://u:p@h:5432/db"


def _login(client, email="mom@x.com", password=PASSWORD):
    return client.post("/api/auth/token", data={"username": email, "password": password})


# ---------- login throttling ----------


def test_login_blocked_after_repeated_failures(client, world):
    for _ in range(5):
        assert _login(client, password="wrong").status_code == 401
    r = _login(client)  # even the right password is refused while blocked
    assert r.status_code == 429
    assert int(r.headers["Retry-After"]) > 0


def test_one_parents_typos_dont_lock_out_the_other(client, world):
    """Same home Wi-Fi = same IP. Mom locking her account must not block dad."""
    for _ in range(6):
        _login(client, password="wrong")
    assert _login(client).status_code == 429
    assert _login(client, email="dad@x.com").status_code == 200


def test_spraying_many_emails_from_one_ip_is_blocked(client, world):
    for i in range(20):
        _login(client, email=f"nobody{i}@x.com", password="wrong")
    assert _login(client, email="dad@x.com").status_code == 429


def test_successful_login_clears_email_counter(client, world):
    throttle = LoginThrottle(max_failures=3, window_seconds=60)
    throttle.record_failure("email:a")
    throttle.record_failure("email:a")
    throttle.reset("email:a")
    throttle.record_failure("email:a")
    assert throttle.retry_after("email:a") == 0


def test_throttle_window_expires(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("baby_sleep.services.login_throttle.time.monotonic", lambda: now[0])
    t = LoginThrottle(max_failures=2, window_seconds=60)
    t.record_failure("k")
    t.record_failure("k")
    assert t.retry_after("k") > 0
    now[0] += 61
    assert t.retry_after("k") == 0


# ---------- change password ----------


def test_change_password(client, world):
    body = {"current_password": PASSWORD, "new_password": "brand-new-pass-123"}
    r = client.post("/api/auth/change-password", json=body, headers=world.consultant)
    assert r.status_code == 204
    assert _login(client, "consultant@x.com").status_code == 401
    assert _login(client, "consultant@x.com", "brand-new-pass-123").status_code == 200


def test_change_password_needs_current_password(client, world):
    body = {"current_password": "wrong", "new_password": "brand-new-pass-123"}
    r = client.post("/api/auth/change-password", json=body, headers=world.mom)
    assert r.status_code == 400


def test_change_password_rules(client, world):
    short = {"current_password": PASSWORD, "new_password": "short"}
    same = {"current_password": PASSWORD, "new_password": PASSWORD}
    assert (
        client.post("/api/auth/change-password", json=short, headers=world.mom).status_code == 422
    )
    assert client.post("/api/auth/change-password", json=same, headers=world.mom).status_code == 422
    assert client.post("/api/auth/change-password", json=short).status_code == 401


# ---------- health / headers ----------


def test_health_checks_database(client, world):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["database"] == "ok"


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"


# ---------- prod settings ----------


def test_prod_refuses_default_or_short_jwt_secret():
    with pytest.raises(ValidationError):
        Settings(environment="prod", database_url=PG_URL)
    with pytest.raises(ValidationError):
        Settings(environment="prod", database_url=PG_URL, jwt_secret="short")


def test_prod_refuses_sqlite():
    with pytest.raises(ValidationError):
        Settings(environment="prod", jwt_secret=STRONG_SECRET, database_url="sqlite:///x.db")


def test_prod_hides_api_docs():
    prod = Settings(environment="prod", jwt_secret=STRONG_SECRET, database_url=PG_URL)
    with TestClient(create_app(prod)) as c:
        assert c.get("/docs").status_code == 404
        assert c.get("/openapi.json").status_code == 404
        assert "Strict-Transport-Security" in c.get("/manifest.webmanifest").headers
    with TestClient(create_app(Settings())) as c:
        assert c.get("/docs").status_code == 200
