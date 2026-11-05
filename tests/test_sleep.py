from datetime import UTC, datetime, timedelta


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def test_start_stop_cycle_across_both_parents(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    assert client.get(f"{base}/status", headers=world.mom).json()["is_sleeping"] is False

    started = client.post(f"{base}/start", headers=world.mom)
    assert started.status_code == 201
    assert started.json()["end_at"] is None

    # Dad sees it, and dad can stop it.
    assert client.get(f"{base}/status", headers=world.dad).json()["is_sleeping"] is True
    stopped = client.post(f"{base}/stop", headers=world.dad)
    assert stopped.status_code == 200
    assert stopped.json()["end_at"] is not None

    status = client.get(f"{base}/status", headers=world.mom).json()
    assert status["is_sleeping"] is False
    assert status["last_woke_at"] is not None


def test_double_start_and_stop_without_start_conflict(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    assert client.post(f"{base}/stop", headers=world.mom).status_code == 409
    assert client.post(f"{base}/start", headers=world.mom).status_code == 201
    assert client.post(f"{base}/start", headers=world.dad).status_code == 409


def test_manual_entry_and_log(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    start = datetime(2026, 10, 1, 13, 0, tzinfo=UTC)
    body = {"start_at": _iso(start), "end_at": _iso(start + timedelta(minutes=90)), "notes": "nap"}
    r = client.post(base, json=body, headers=world.mom)
    assert r.status_code == 201, r.text
    assert r.json()["duration_minutes"] == 90
    assert r.json()["source"] == "manual"

    log = client.get(base, headers=world.consultant).json()
    assert len(log) == 1 and log[0]["notes"] == "nap"


def test_manual_validation(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    # end before start
    bad = {"start_at": "2026-10-01T12:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"}
    assert client.post(base, json=bad, headers=world.mom).status_code == 422
    # naive datetime (no timezone) rejected
    naive = {"start_at": "2026-10-01T10:00:00", "end_at": "2026-10-01T11:00:00"}
    assert client.post(base, json=naive, headers=world.mom).status_code == 422
    # in the future
    fut = datetime.now(UTC) + timedelta(hours=2)
    body = {"start_at": _iso(fut), "end_at": _iso(fut + timedelta(hours=1))}
    assert client.post(base, json=body, headers=world.mom).status_code == 422


def test_overlapping_entries_rejected(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    a = {"start_at": "2026-10-01T10:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"}
    b = {"start_at": "2026-10-01T10:30:00+00:00", "end_at": "2026-10-01T12:00:00+00:00"}
    adjacent = {"start_at": "2026-10-01T11:00:00+00:00", "end_at": "2026-10-01T11:30:00+00:00"}
    assert client.post(base, json=a, headers=world.mom).status_code == 201
    assert client.post(base, json=b, headers=world.dad).status_code == 409
    assert client.post(base, json=adjacent, headers=world.dad).status_code == 201


def test_edit_and_delete(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    body = {"start_at": "2026-10-01T10:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"}
    sid = client.post(base, json=body, headers=world.mom).json()["id"]

    r = client.patch(
        f"{base}/{sid}", json={"end_at": "2026-10-01T11:45:00+00:00"}, headers=world.dad
    )
    assert r.status_code == 200 and r.json()["duration_minutes"] == 105

    assert client.delete(f"{base}/{sid}", headers=world.consultant).status_code == 403
    assert client.delete(f"{base}/{sid}", headers=world.dad).status_code == 204
    assert client.get(base, headers=world.mom).json() == []


def test_log_filters_by_since(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    old = {"start_at": "2026-01-01T10:00:00+00:00", "end_at": "2026-01-01T11:00:00+00:00"}
    new = {"start_at": "2026-10-01T10:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"}
    client.post(base, json=old, headers=world.mom)
    client.post(base, json=new, headers=world.mom)
    rows = client.get(base, params={"since": "2026-09-01T00:00:00Z"}, headers=world.mom).json()
    assert len(rows) == 1


def test_api_datetimes_carry_utc_offset(client, world):
    """Regression: SQLite drops tz info; phones would then read UTC as local time."""
    base = f"/api/babies/{world.baby_id}/sleep"
    client.post(f"{base}/start", headers=world.mom)
    current = client.get(f"{base}/status", headers=world.mom).json()["current"]
    start = datetime.fromisoformat(current["start_at"])
    assert start.utcoffset() == timedelta(0)
    assert abs((datetime.now(UTC) - start).total_seconds()) < 60
