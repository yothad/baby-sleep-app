"""The staging app shows marked icons and a "(staging)" name; production keeps the normal ones."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from baby_sleep.config import Settings
from baby_sleep.main import ICON_FILES, STATIC_DIR, create_app


def _client(variant: str) -> TestClient:
    return TestClient(create_app(Settings(app_variant=variant)))  # type: ignore[arg-type]


def _icon_bytes(*parts: str) -> bytes:
    return Path(STATIC_DIR, "icons", *parts).read_bytes()


@pytest.mark.parametrize("filename", ICON_FILES)
def test_production_serves_the_normal_icons(filename: str) -> None:
    r = _client("production").get(f"/icons/{filename}")
    assert r.status_code == 200
    assert r.content == _icon_bytes(filename)


@pytest.mark.parametrize("filename", ICON_FILES)
def test_staging_serves_the_marked_icons(filename: str) -> None:
    r = _client("staging").get(f"/icons/{filename}")
    assert r.status_code == 200
    assert r.content == _icon_bytes("staging", filename)
    assert r.content != _icon_bytes(filename)


def test_manifest_names() -> None:
    prod = _client("production").get("/manifest.webmanifest").json()
    stag = _client("staging").get("/manifest.webmanifest").json()
    assert prod["name"] == "Sleep Log"
    assert stag["name"] == "Sleep Log (staging)"
    assert stag["short_name"] == "Sleep Log (staging)"
    # Same icon paths: the server picks the variant, so the page and service worker stay identical.
    assert stag["icons"] == prod["icons"]


def test_the_variant_defaults_to_production() -> None:
    assert Settings().app_variant == "production"
