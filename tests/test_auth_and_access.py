from tests.conftest import PASSWORD


def test_wrong_password_rejected(client, world):
    r = client.post("/api/auth/token", data={"username": "mom@x.com", "password": "nope"})
    assert r.status_code == 401


def test_email_login_is_case_insensitive(client, world):
    r = client.post("/api/auth/token", data={"username": " MOM@x.com ", "password": PASSWORD})
    assert r.status_code == 200


def test_no_token_is_401(client, world):
    assert client.get(f"/api/babies/{world.baby_id}/sleep").status_code == 401


def test_garbage_token_is_401(client, world):
    h = {"Authorization": "Bearer not-a-jwt"}
    assert client.get(f"/api/babies/{world.baby_id}/sleep", headers=h).status_code == 401


def test_me_lists_only_my_babies_with_role(client, world):
    me = client.get("/api/auth/me", headers=world.consultant).json()
    assert [(b["name"], b["role"]) for b in me["babies"]] == [("Gili", "consultant")]


def test_stranger_cannot_see_or_touch_baby(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    assert client.get(base, headers=world.stranger).status_code == 404
    assert client.get(f"{base}/status", headers=world.stranger).status_code == 404
    assert client.post(f"{base}/start", headers=world.stranger).status_code == 404


def test_consultant_can_read_but_not_write(client, world):
    base = f"/api/babies/{world.baby_id}/sleep"
    assert client.post(f"{base}/start", headers=world.mom).status_code == 201
    assert client.get(base, headers=world.consultant).status_code == 200
    assert client.get(f"{base}/status", headers=world.consultant).json()["is_sleeping"] is True
    assert client.post(f"{base}/stop", headers=world.consultant).status_code == 403
    body = {"start_at": "2026-01-01T10:00:00+02:00", "end_at": "2026-01-01T11:00:00+02:00"}
    assert client.post(base, json=body, headers=world.consultant).status_code == 403


def test_cannot_edit_entry_through_another_babys_url(client, world):
    """A parent of baby B must not reach baby A's entry by putting its id under B's URL."""
    base = f"/api/babies/{world.baby_id}/sleep"
    body = {"start_at": "2026-01-01T10:00:00+02:00", "end_at": "2026-01-01T11:00:00+02:00"}
    sid = client.post(base, json=body, headers=world.mom).json()["id"]
    other = f"/api/babies/{world.other_baby_id}/sleep/{sid}"
    assert client.delete(other, headers=world.stranger).status_code == 404
    assert client.patch(other, json={"notes": "x"}, headers=world.stranger).status_code == 404


def test_database_url_accepts_supabase_style():
    from baby_sleep.config import Settings

    for raw in ("postgres://u:p@h:5432/db", "postgresql://u:p@h:5432/db"):
        assert Settings(database_url=raw).database_url == "postgresql+psycopg://u:p@h:5432/db"
    assert Settings(database_url="sqlite:///x.db").database_url == "sqlite:///x.db"
