"""Typical ranges for the baby's age on the trends screen (#33):
GET /api/babies/{id}/stats/typical.

The values come from ``planning/data/age_bands.json`` (read-only here: the chatbot track
owns it), through ``planning.rules.band_for``, for the baby's age in completed months
(``services.auto_stop.age_in_months``, the same age the automatic stop uses). Every band
still says ``needs_review``, so the ranges are shown only on staging until Yotam confirms
them (``tuning.TYPICAL_RANGES_IN_PRODUCTION``); elsewhere ``range`` is null.

The expected values are read from ``band_for`` in the test, so a reviewed band in the
JSON file doesn't break these tests; one test pins the 7-month band by hand.
"""

import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.chateval.scenarios import TZ
from baby_sleep.models import Baby, BabyMember
from baby_sleep.planning.rules import band_for
from baby_sleep.routers.stats import get_now, typical_ranges_shown
from baby_sleep.services.family import birth_date_to_dt
from baby_sleep.services.typical import typical_ranges
from tests.conftest import World

# Mid-month, so "the same day N months earlier" exists in every month (no 30 Feb).
CLOCK = datetime(2026, 11, 15, 10, 0, tzinfo=UTC)
TODAY = CLOCK.astimezone(TZ).date()


@pytest.fixture
def staging(client: TestClient) -> Iterator[None]:
    """The API as on staging: ranges shown. The clock pinned to ``CLOCK``."""
    overrides = client.app.dependency_overrides  # type: ignore[attr-defined]
    overrides[get_now] = lambda: CLOCK
    overrides[typical_ranges_shown] = lambda: True
    yield
    overrides.pop(typical_ranges_shown, None)


def _set_birth(factory: sessionmaker[Session], world: World, birth: date | None) -> None:
    with factory() as db:
        baby = db.get(Baby, uuid.UUID(world.baby_id))
        assert baby is not None
        baby.timezone = str(TZ)
        baby.birth_date = birth_date_to_dt(birth)
        db.commit()


def _months_before(d: date, months: int) -> date:
    """The same day of the month ``months`` earlier (``d`` is mid-month, so it exists)."""
    y, m = divmod(d.year * 12 + d.month - 1 - months, 12)
    return date(y, m + 1, d.day)


def _get(client: TestClient, world: World, who: str = "mom") -> dict:  # type: ignore[type-arg]
    r = client.get(f"/api/babies/{world.baby_id}/stats/typical", headers=getattr(world, who))
    assert r.status_code == 200, r.text
    body: dict = r.json()  # type: ignore[type-arg]
    return body


def test_seven_month_old_gets_the_6_to_8_month_band(client, world, db_session_factory, staging):
    """Hand-checked against age_bands.json: 12-16 h a day, bedtime 18:30-20:00, 2-3 naps."""
    _set_birth(db_session_factory, world, _months_before(TODAY, 7))
    body = _get(client, world)
    assert body["age_months"] == 7
    r = body["range"]
    assert r["band_id"] == "m6_8"
    assert (r["min_months"], r["max_months"]) == (6, 9)
    assert r["total_sleep_min"] == {"min": 720, "max": 960}
    assert (r["bedtime_from"], r["bedtime_to"]) == ("18:30:00", "20:00:00")
    assert r["naps_per_day"] == {"min": 2, "max": 3}


@pytest.mark.parametrize("months", [0, 2, 4, 5, 6, 8, 9, 12, 13, 18, 19, 30])
def test_range_equals_the_age_band_file(client, world, db_session_factory, staging, months):
    _set_birth(db_session_factory, world, _months_before(TODAY, months))
    band = band_for(months)
    r = _get(client, world)["range"]
    assert r["band_id"] == band.id
    assert r["total_sleep_min"] == {
        "min": round(band.total_sleep_hours.min * 60),
        "max": round(band.total_sleep_hours.max * 60),
    }
    assert r["bedtime_from"] == band.bedtime_range[0].isoformat()
    assert r["bedtime_to"] == band.bedtime_range[1].isoformat()
    assert r["needs_review"] == band.needs_review
    assert r["total_sleep_evidence"] == band.total_sleep_evidence.value
    assert r["schedule_evidence"] == band.schedule_evidence.value


def test_band_changes_on_the_month_birthday(client, world, db_session_factory, staging):
    """Completed months, on the baby's local date: the day before turning 4 months the
    baby is still in 0-3 months; on the day, 4-5 months."""
    _set_birth(db_session_factory, world, _months_before(TODAY, 4) + timedelta(days=1))
    assert _get(client, world)["range"]["band_id"] == "m0_3"
    _set_birth(db_session_factory, world, _months_before(TODAY, 4))
    assert _get(client, world)["range"]["band_id"] == "m4_5"


def test_no_birth_date_means_no_range(client, world, db_session_factory, staging):
    _set_birth(db_session_factory, world, None)
    assert _get(client, world) == {"age_months": None, "range": None}


def test_older_than_every_band_means_no_range(client, world, db_session_factory, staging):
    """No band covers 4 years: nothing is shown rather than the nearest band's values."""
    _set_birth(db_session_factory, world, _months_before(TODAY, 48))
    assert _get(client, world) == {"age_months": 48, "range": None}


def test_hidden_outside_staging_until_reviewed(client, world, db_session_factory):
    """The test app is the production variant: the ranges stay hidden there (#33)."""
    client.app.dependency_overrides[get_now] = lambda: CLOCK  # type: ignore[attr-defined]
    _set_birth(db_session_factory, world, _months_before(TODAY, 7))
    assert _get(client, world) == {"age_months": 7, "range": None}


@pytest.mark.parametrize(
    ("variant", "in_production", "shown"),
    [("staging", False, True), ("production", False, False), ("production", True, True)],
)
def test_shown_on_staging_or_once_confirmed(monkeypatch, variant, in_production, shown):
    from baby_sleep.config import Settings
    from baby_sleep.routers import stats

    monkeypatch.setattr(stats, "get_settings", lambda: Settings(app_variant=variant))
    monkeypatch.setattr(stats, "TYPICAL_RANGES_IN_PRODUCTION", in_production)
    assert stats.typical_ranges_shown() is shown


def test_service_uses_the_babys_local_date():
    """At 23:30 UTC on 29 Nov it is already 30 Nov in Israel: the baby born on 30 Jul is
    4 months old there, not 3."""
    baby = Baby(name="x", timezone=str(TZ), birth_date=birth_date_to_dt(date(2026, 7, 30)))
    late = datetime(2026, 11, 29, 23, 30, tzinfo=UTC)
    out = typical_ranges(baby, late, shown=True)
    assert out.age_months == 4
    assert out.range is not None and out.range.band_id == "m4_5"


# ---------- access ----------


def test_parents_and_active_consultant_can_read(client, world, staging):
    for who in ("mom", "dad", "consultant"):
        _get(client, world, who)


def test_outsider_gets_404(client, world, staging):
    r = client.get(f"/api/babies/{world.baby_id}/stats/typical", headers=world.stranger)
    assert r.status_code == 404


def test_not_signed_in_gets_401(client, world):
    assert client.get(f"/api/babies/{world.baby_id}/stats/typical").status_code == 401


def test_consultant_after_access_ended_gets_404(client, world, db_session_factory, staging):
    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None
        m.access_until = CLOCK - timedelta(days=400)
        db.commit()
    r = client.get(f"/api/babies/{world.baby_id}/stats/typical", headers=world.consultant)
    assert r.status_code == 404
