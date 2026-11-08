"""Production hardening: rate limiter, health check, headers, prod settings."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from baby_sleep.config import Settings
from baby_sleep.main import create_app
from baby_sleep.services.rate_limit import RateLimiter

PG_URL = "postgresql://u:p@h:5432/db"
PROD_OK = {
    "environment": "prod",
    "database_url": PG_URL,
    "supabase_url": "https://abc.supabase.co",
    "supabase_publishable_key": "sb_publishable_x",
    "app_base_url": "https://baby-sleep.example.com",
}

# ---------- rate limiter ----------


def test_rate_limiter_window_expires(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("baby_sleep.services.rate_limit.time.monotonic", lambda: now[0])
    t = RateLimiter(max_failures=2, window_seconds=60)
    t.record_failure("k")
    assert t.retry_after("k") == 0
    t.record_failure("k")
    assert t.retry_after("k") > 0
    now[0] += 61
    assert t.retry_after("k") == 0


def test_rate_limiter_reset():
    t = RateLimiter(max_failures=1, window_seconds=60)
    t.record_failure("k")
    t.reset("k")
    assert t.retry_after("k") == 0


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


def test_prod_settings_valid():
    Settings(**PROD_OK)


@pytest.mark.parametrize(
    "override",
    [
        {"database_url": "sqlite:///x.db"},
        {"supabase_url": ""},
        {"supabase_url": "http://abc.supabase.co"},
        {"supabase_publishable_key": ""},
        {"app_base_url": "http://localhost:8000"},
    ],
)
def test_prod_refuses_unsafe_settings(override):
    with pytest.raises(ValidationError):
        Settings(**{**PROD_OK, **override})


def test_trailing_slashes_are_stripped():
    s = Settings(supabase_url="https://abc.supabase.co/", app_base_url="https://x.com/")
    assert (s.supabase_url, s.app_base_url) == ("https://abc.supabase.co", "https://x.com")


def test_prod_hides_api_docs():
    with TestClient(create_app(Settings(**PROD_OK))) as c:
        assert c.get("/docs").status_code == 404
        assert c.get("/openapi.json").status_code == 404
        assert "Strict-Transport-Security" in c.get("/manifest.webmanifest").headers
    with TestClient(create_app(Settings())) as c:
        assert c.get("/docs").status_code == 200
