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


# ---------- times in the future are refused (issue #11) ----------
# `start` and manual add already refuse them; stop and edit must too, or a phone whose
# clock runs fast (the "Earlier…" sheet) saves a wake-up later than now and the main
# button is blocked until then. No clock-skew tolerance, the same as `start` and add.


def _future() -> str:
    return _iso(datetime.now(UTC) + timedelta(days=2))


def test_stop_rejects_future_wake_up(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    assert client.post(f"{base}/start", json={}, headers=world.mom).status_code == 201

    r = client.post(f"{base}/stop", json={"at": _future()}, headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Wake-up time cannot be in the future"

    # Nothing saved: the baby is still asleep, and can be woken up now.
    status = client.get(f"{base}/status", headers=world.mom).json()
    assert status["is_sleeping"] is True and status["last_woke_at"] is None
    assert client.post(f"{base}/stop", headers=world.mom).status_code == 200


def test_stop_accepts_past_and_now(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    client.post(f"{base}/start", json={"at": _iso(hour_ago)}, headers=world.mom)
    woke = datetime.now(UTC) - timedelta(minutes=10)
    r = client.post(f"{base}/stop", json={"at": _iso(woke)}, headers=world.mom)
    assert r.status_code == 200
    assert datetime.fromisoformat(r.json()["end_at"]) == woke

    # "Now" as an explicit time: already in the past when the server checks it.
    client.post(f"{base}/start", json={"at": _iso(woke + timedelta(minutes=1))}, headers=world.mom)
    now = datetime.now(UTC)
    r = client.post(f"{base}/stop", json={"at": _iso(now)}, headers=world.mom)
    assert r.status_code == 200
    assert datetime.fromisoformat(r.json()["end_at"]) == now


def test_edit_rejects_future_end(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    body = {"start_at": "2026-10-01T10:00:00+00:00", "end_at": "2026-10-01T11:00:00+00:00"}
    sid = client.post(base, json=body, headers=world.mom).json()["id"]

    r = client.patch(f"{base}/{sid}", json={"end_at": _future()}, headers=world.dad)
    assert r.status_code == 409
    assert r.json()["detail"] == "Wake-up time cannot be in the future"

    # Nothing saved.
    (row,) = client.get(base, headers=world.mom).json()
    assert row["end_at"] == "2026-10-01T11:00:00Z" and row["duration_minutes"] == 60


def test_edit_rejects_future_start_of_ongoing_sleep(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    started = client.post(f"{base}/start", json={}, headers=world.mom).json()

    r = client.patch(f"{base}/{started['id']}", json={"start_at": _future()}, headers=world.mom)
    assert r.status_code == 409
    assert r.json()["detail"] == "Start time cannot be in the future"

    # Nothing saved: the sleep still starts when it did.
    current = client.get(f"{base}/status", headers=world.mom).json()["current"]
    assert current["start_at"] == started["start_at"]


def test_edit_accepts_past_and_now(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    started = client.post(f"{base}/start", json={}, headers=world.mom).json()
    earlier = datetime.now(UTC) - timedelta(minutes=30)
    r = client.patch(f"{base}/{started['id']}", json={"start_at": _iso(earlier)}, headers=world.mom)
    assert r.status_code == 200
    assert datetime.fromisoformat(r.json()["start_at"]) == earlier

    now = datetime.now(UTC)
    r = client.patch(f"{base}/{started['id']}", json={"end_at": _iso(now)}, headers=world.mom)
    assert r.status_code == 200
    assert datetime.fromisoformat(r.json()["end_at"]) == now


def test_future_time_checks_keep_access_rules(client, world):
    """A consultant still gets 403 and an outsider 404, before any time check."""
    base = f"/api/babies/{world.baby_id}/sleep"
    sid = client.post(f"{base}/start", json={}, headers=world.mom).json()["id"]
    for who, code in ((world.consultant, 403), (world.stranger, 404)):
        assert client.post(f"{base}/stop", json={"at": _future()}, headers=who).status_code == code
        r = client.patch(f"{base}/{sid}", json={"start_at": _future()}, headers=who)
        assert r.status_code == code
    assert client.get(f"{base}/status", headers=world.mom).json()["is_sleeping"] is True
