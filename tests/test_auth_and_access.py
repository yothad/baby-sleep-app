"""Supabase token verification, user linking, and per-baby access rules."""

import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from baby_sleep import security
from baby_sleep.config import Settings
from baby_sleep.models import AccountType, User
from baby_sleep.tuning import TOKEN_CLOCK_LEEWAY_SECONDS as LEEWAY
from tests.conftest import TEST_JWT_SECRET, TEST_SUPABASE_URL, auth_headers, make_token

# ---------- token verification ----------


def test_no_token_is_401(client, world):
    assert client.get(f"/api/babies/{world.baby_id}/sleep").status_code == 401
    assert client.get("/api/me").status_code == 401


@pytest.mark.parametrize(
    "token_kwargs",
    [
        {"secret": "wrong-secret-wrong-secret-wrong-secret-123456"},  # forged signature
        {"expires_in": -10},  # expired
        {"aud": "something-else"},  # wrong audience
        {"role": "anon"},  # Supabase anon key, not a signed-in user
        {"iss": "https://evil.supabase.co/auth/v1"},  # another project's token
    ],
)
def test_bad_tokens_rejected(client, token_kwargs):
    h = {"Authorization": f"Bearer {make_token(uuid.uuid4(), 'a@x.com', **token_kwargs)}"}
    assert client.get("/api/me", headers=h).status_code == 401


# ---------- clock leeway (#104) ----------
# Our server clock may run a little behind Supabase's, so a brand-new token can carry an
# `iat`/`nbf` a few seconds in our future. We allow LEEWAY seconds for that (tuning.py, 30 s
# today); `exp` gets no leeway. The tests follow tuning.py, so changing it needs no test edit.


@pytest.mark.parametrize("with_nbf", [False, True])
@pytest.mark.parametrize("clock_ahead", [1, LEEWAY // 2, LEEWAY - 1])
def test_token_issued_a_few_seconds_in_the_future_is_accepted(client, clock_ahead, with_nbf):
    token = make_token(uuid.uuid4(), "a@x.com", clock_ahead=clock_ahead, with_nbf=with_nbf)
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/me", headers=h).status_code == 200


@pytest.mark.parametrize("with_nbf", [False, True])
@pytest.mark.parametrize("clock_ahead", [LEEWAY + 15, 300])
def test_token_issued_past_the_leeway_is_refused(client, clock_ahead, with_nbf):
    token = make_token(uuid.uuid4(), "a@x.com", clock_ahead=clock_ahead, with_nbf=with_nbf)
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/me", headers=h).status_code == 401


@pytest.fixture
def frozen_clock(monkeypatch):
    """Stop the clock at a whole second, so the exact leeway edge is tested without races.

    PyJWT reads the time with ``datetime.now`` (in ``jwt.api_jwt``) and our strict exp check
    with ``time.time``; both are pinned to the same moment. Returns that moment (Unix s).
    """
    now = int(time.time())

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(now, tz)

    monkeypatch.setattr(jwt.api_jwt, "datetime", FrozenDatetime)
    # security.py reads the clock as `time.time()`, so this freezes its clock too.
    monkeypatch.setattr(time, "time", lambda: float(now))
    return now


@pytest.mark.parametrize("claim", ["iat", "nbf"])
@pytest.mark.parametrize(("ahead", "accepted"), [(LEEWAY, True), (LEEWAY + 1, False)])
def test_leeway_edge_exactly_leeway_accepted_one_more_refused(frozen_clock, claim, ahead, accepted):
    """Exactly LEEWAY s ahead (30 today) is still accepted; one second more is refused."""
    now = frozen_clock
    payload = {
        "sub": str(uuid.uuid4()),
        "email": "a@x.com",
        "aud": "authenticated",
        "role": "authenticated",
        "iss": f"{TEST_SUPABASE_URL}/auth/v1",
        "iat": now,
        "exp": now + 3600,
    }
    payload[claim] = now + ahead
    token = jwt.encode(payload, TEST_JWT_SECRET, algorithm="HS256")
    if accepted:
        assert security.verify_access_token(token).email == "a@x.com"
    else:
        with pytest.raises(jwt.ImmatureSignatureError):
            security.verify_access_token(token)


def test_frozen_clock_exp_edge(frozen_clock):
    """With the clock pinned: exp one second from now is fine, exp == now is expired."""
    now = frozen_clock
    base = {
        "sub": str(uuid.uuid4()),
        "email": "a@x.com",
        "aud": "authenticated",
        "role": "authenticated",
        "iss": f"{TEST_SUPABASE_URL}/auth/v1",
        "iat": now,
    }
    ok = jwt.encode({**base, "exp": now + 1}, TEST_JWT_SECRET, algorithm="HS256")
    assert security.verify_access_token(ok).email == "a@x.com"
    gone = jwt.encode({**base, "exp": now}, TEST_JWT_SECRET, algorithm="HS256")
    with pytest.raises(jwt.ExpiredSignatureError):
        security.verify_access_token(gone)


def test_nbf_alone_past_the_leeway_is_refused():
    """`nbf` is checked on its own, even when `iat` looks fine."""
    now = int(time.time())
    payload = {
        "sub": str(uuid.uuid4()),
        "email": "a@x.com",
        "aud": "authenticated",
        "role": "authenticated",
        "iss": f"{TEST_SUPABASE_URL}/auth/v1",
        "iat": now,
        "nbf": now + 120,
        "exp": now + 3600,
    }
    with pytest.raises(jwt.ImmatureSignatureError):
        security.verify_access_token(jwt.encode(payload, TEST_JWT_SECRET, algorithm="HS256"))


@pytest.mark.parametrize("expired_for", [2, 10, 3600])
def test_expired_token_still_refused_without_leeway(expired_for):
    """The leeway is only for "issued in the future"; an expired token is refused at once,
    exactly as before #104."""
    token = make_token(uuid.uuid4(), "a@x.com", expires_in=-expired_for)
    with pytest.raises(jwt.ExpiredSignatureError):
        security.verify_access_token(token)


def test_token_from_clock_ahead_still_refused_once_expired():
    """A token issued 10 s in our future that has already expired is still refused."""
    token = make_token(uuid.uuid4(), "a@x.com", clock_ahead=10, expires_in=-20)
    with pytest.raises(jwt.ExpiredSignatureError):
        security.verify_access_token(token)


def test_bad_signature_still_refused_within_leeway(client):
    token = make_token(
        uuid.uuid4(),
        "a@x.com",
        clock_ahead=10,
        secret="wrong-secret-wrong-secret-wrong-secret-123456",
    )
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/me", headers=h).status_code == 401
    with pytest.raises(jwt.InvalidSignatureError):
        security.verify_access_token(token)


def test_garbage_token_is_401(client):
    assert client.get("/api/me", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_hs256_refused_without_secret():
    s = Settings(supabase_url=TEST_SUPABASE_URL, supabase_jwt_secret="")
    with pytest.raises(jwt.InvalidTokenError):
        security.verify_access_token(make_token(uuid.uuid4(), "a@x.com"), s)


def test_asymmetric_es256_token_via_jwks(monkeypatch):
    """New Supabase projects sign with ES256; we verify against their public JWKS."""
    private = ec.generate_private_key(ec.SECP256R1())

    class FakeJWKS:
        def get_signing_key_from_jwt(self, token):
            return private.public_key()

    monkeypatch.setattr(security, "_jwks_client", lambda url: FakeJWKS())
    now = datetime.now(UTC)
    auth_id = uuid.uuid4()
    token = jwt.encode(
        {
            "sub": str(auth_id),
            "email": "New@X.com",
            "aud": "authenticated",
            "role": "authenticated",
            "iss": f"{TEST_SUPABASE_URL}/auth/v1",
            "exp": now + timedelta(hours=1),
            "user_metadata": {"display_name": "Newbie", "account_type": "consultant"},
        },
        private,
        algorithm="ES256",
        headers={"kid": "k1"},
    )
    c = security.verify_access_token(token, Settings(supabase_url=TEST_SUPABASE_URL))
    assert (c.auth_id, c.email, c.display_name, c.account_type) == (
        auth_id,
        "new@x.com",
        "Newbie",
        "consultant",
    )
    # And a token signed by a different key fails.
    other = ec.generate_private_key(ec.SECP256R1())
    forged = jwt.encode(jwt.decode(token, options={"verify_signature": False}), other, "ES256")
    with pytest.raises(jwt.InvalidTokenError):
        security.verify_access_token(forged, Settings(supabase_url=TEST_SUPABASE_URL))


# ---------- user creation / linking ----------


def test_first_login_creates_user_with_signup_choices(client):
    h = auth_headers(uuid.uuid4(), "Coach@X.com", name="Dana", account_type="consultant")
    me = client.get("/api/me", headers=h).json()
    assert me["email"] == "coach@x.com"
    assert me["display_name"] == "Dana"
    assert me["account_type"] == "consultant"
    assert me["babies"] == []


def test_unknown_account_type_falls_back_to_parent(client):
    h = auth_headers(uuid.uuid4(), "a@x.com", account_type="admin")
    assert client.get("/api/me", headers=h).json()["account_type"] == "parent"


def test_existing_account_is_linked_by_email(client, db_session_factory):
    """Accounts from before Supabase Auth (or pre-created via the CLI) are claimed by
    signing up with the same email; their babies come along."""
    with db_session_factory() as db:
        db.add(User(email="old@x.com", display_name="Old Timer"))
        db.commit()
    auth_id = uuid.uuid4()
    me = client.get("/api/me", headers=auth_headers(auth_id, "OLD@x.com", name="ignored")).json()
    assert me["display_name"] == "Old Timer"  # kept, not overwritten by sign-up metadata
    with db_session_factory() as db:
        assert db.query(User).filter_by(email="old@x.com").one().auth_id == auth_id
        assert db.query(User).count() == 1


def test_email_change_in_supabase_updates_our_row(client, db_session_factory):
    """A user who changes their email in Supabase gets the new email here too."""
    auth_id = uuid.uuid4()
    client.get("/api/me", headers=auth_headers(auth_id, "before@x.com"))
    me = client.get("/api/me", headers=auth_headers(auth_id, "after@x.com")).json()
    assert me["email"] == "after@x.com"
    with db_session_factory() as db:
        assert db.query(User).count() == 1


@pytest.mark.parametrize("taken_as", ["dad@x.com", "Dad@X.com"])
def test_email_change_to_an_address_another_user_has_keeps_the_old_email(
    client, db_session_factory, caplog, taken_as
):
    """#13 item 3: user A changes their Supabase email to an address another ``users`` row
    already has (pre-created by the CLI, or a former account). A keeps signing in with
    the old email in our row, instead of a 500 on every request; the other row is
    untouched."""
    with db_session_factory() as db:
        other = User(email=taken_as, display_name="Pre-made")
        db.add(other)
        db.commit()
        other_id = other.id
    auth_id = uuid.uuid4()
    client.get("/api/me", headers=auth_headers(auth_id, "new@x.com"))

    changed = auth_headers(auth_id, "dad@x.com")
    with caplog.at_level("WARNING", logger="baby_sleep.auth"):
        r = client.get("/api/me", headers=changed)
    assert r.status_code == 200
    assert r.json()["email"] == "new@x.com"
    [record] = [r for r in caplog.records if r.name == "baby_sleep.auth"]
    assert client.get("/api/me", headers=changed).status_code == 200  # not just once

    with db_session_factory() as db:
        mine = db.query(User).filter_by(auth_id=auth_id).one()
        assert mine.email == "new@x.com"
        theirs = db.get(User, other_id)
        assert theirs is not None
        assert (theirs.email, theirs.auth_id) == (taken_as, None)
        assert db.query(User).count() == 2

    message = record.getMessage()
    assert str(mine.id) in message and str(other_id) in message
    assert "@" not in message  # user ids only, never an email (#133)


def test_email_clash_found_only_at_commit_is_handled(
    client, db_session_factory, monkeypatch, caplog
):
    """The other row can appear between the check and the save (two requests at once).
    The database's unique email then refuses the save; after the rollback the check runs
    again, finds the other row, and the clash is handled the same way."""
    from baby_sleep import deps

    with db_session_factory() as db:
        other = User(email="dad@x.com", display_name="Pre-made")
        db.add(other)
        db.commit()
        other_id = other.id
    auth_id = uuid.uuid4()
    client.get("/api/me", headers=auth_headers(auth_id, "new@x.com"))

    # The first check misses the other row (as if it were saved a moment later); the
    # re-check after the rollback is the real one.
    real_check = deps._email_used_by_another_user
    calls = []

    def misses_once(db, user, email):
        calls.append(email)
        return None if len(calls) == 1 else real_check(db, user, email)

    monkeypatch.setattr(deps, "_email_used_by_another_user", misses_once)
    with caplog.at_level("WARNING", logger="baby_sleep.auth"):
        r = client.get("/api/me", headers=auth_headers(auth_id, "dad@x.com"))
    assert r.status_code == 200
    assert r.json()["email"] == "new@x.com"
    assert len(calls) == 2  # the re-check after the rollback ran

    [record] = [r for r in caplog.records if r.name == "baby_sleep.auth"]
    with db_session_factory() as db:
        mine = db.query(User).filter_by(auth_id=auth_id).one()
        assert mine.email == "new@x.com"
    assert str(mine.id) in record.getMessage() and str(other_id) in record.getMessage()


def test_unexplained_refusal_of_an_email_change_is_not_hidden(db_session_factory, monkeypatch):
    """If the database refuses the new email but no other row has it, the refusal has
    another cause: it is raised (a 500), not logged as a clash with "user None"."""
    from sqlalchemy.exc import IntegrityError

    from baby_sleep import deps
    from baby_sleep.security import AuthClaims

    with db_session_factory() as db:
        db.add(User(email="dad@x.com", display_name="Pre-made"))
        db.commit()
        claims = AuthClaims(
            auth_id=uuid.uuid4(), email="new@x.com", display_name=None, account_type=None
        )
        user = deps._find_or_create_user(db, claims)
        # Both checks miss, so nothing explains the refusal.
        monkeypatch.setattr(deps, "_email_used_by_another_user", lambda db, user, email: None)
        with pytest.raises(IntegrityError):
            deps._follow_email_change(db, user, "dad@x.com")


def test_old_email_left_by_a_clash_cannot_take_over_the_account(client, db_session_factory):
    """Must-fix from the #289 review. After a clash, A's row keeps the old email
    (``new@x.com``), which A's Supabase account no longer has. Whoever signs up in
    Supabase with that address next (a new Supabase id) must not get A's row and babies:
    a row already linked to one Supabase account is never moved to another one."""
    with db_session_factory() as db:
        db.add(User(email="dad@x.com", display_name="Pre-made"))
        db.commit()
    a_id = uuid.uuid4()
    a_old = auth_headers(a_id, "new@x.com")
    assert client.get("/api/me", headers=a_old).status_code == 200
    r = client.post("/api/babies", json={"name": "Zed", "birth_date": "2026-02-18"}, headers=a_old)
    assert r.status_code == 201, r.text
    a_now = auth_headers(a_id, "dad@x.com")  # A changes their email: a clash
    assert client.get("/api/me", headers=a_now).status_code == 200

    stranger = auth_headers(uuid.uuid4(), "new@x.com")  # a new account for the old inbox
    r = client.get("/api/me", headers=stranger)
    assert r.status_code == 409
    assert "Zed" not in r.text

    me = client.get("/api/me", headers=a_now).json()  # A still has their baby
    assert [b["name"] for b in me["babies"]] == ["Zed"]
    with db_session_factory() as db:
        assert db.query(User).filter_by(auth_id=a_id).one().email == "new@x.com"
        assert db.query(User).count() == 2  # no row for the stranger


def test_me_tells_the_person_when_their_new_email_clashed(client, db_session_factory):
    """Yotam on #289: the person whose email change clashed is told in the app. /api/me
    carries ``email_not_updated`` = the new (Supabase) email; ``email`` stays the old one."""
    with db_session_factory() as db:
        db.add(User(email="dad@x.com", display_name="Pre-made"))
        db.commit()
    auth_id = uuid.uuid4()
    client.get("/api/me", headers=auth_headers(auth_id, "new@x.com"))

    changed = auth_headers(auth_id, "dad@x.com")
    for _ in range(2):  # on every request while the clash lasts, not just the first
        me = client.get("/api/me", headers=changed).json()
        assert (me["email"], me["email_not_updated"]) == ("new@x.com", "dad@x.com")
    # The PATCH answer is the same profile, so it says it too.
    r = client.patch("/api/me", json={"display_name": "A"}, headers=changed)
    assert r.json()["email_not_updated"] == "dad@x.com"


def test_family_member_of_a_clashing_user_gets_no_email_notice(client, db_session_factory):
    """Security review on #289: the notice is only ever about the caller. B shares a baby
    with A while A's email change clashes; B's /api/me has ``email_not_updated`` null."""
    from baby_sleep.models import BabyMember, Role

    with db_session_factory() as db:
        db.add(User(email="dad@x.com", display_name="Pre-made"))
        db.commit()
    a_id = uuid.uuid4()
    a_old = auth_headers(a_id, "new@x.com")
    r = client.post("/api/babies", json={"name": "Zed", "birth_date": "2026-02-18"}, headers=a_old)
    assert r.status_code == 201, r.text
    baby_id = uuid.UUID(r.json()["id"])
    b = auth_headers(uuid.uuid4(), "mom@x.com")
    b_me = client.get("/api/me", headers=b).json()
    with db_session_factory() as db:
        db.add(BabyMember(baby_id=baby_id, user_id=uuid.UUID(b_me["id"]), role=Role.PARENT))
        db.commit()

    a_now = auth_headers(a_id, "dad@x.com")  # A changes their email: a clash
    assert client.get("/api/me", headers=a_now).json()["email_not_updated"] == "dad@x.com"
    b_me = client.get("/api/me", headers=b).json()
    assert [x["name"] for x in b_me["babies"]] == ["Zed"]
    assert b_me["email_not_updated"] is None
    assert "dad@x.com" not in str(b_me)


def test_refused_relink_has_a_code_and_leaves_the_row_as_it_was(client, db_session_factory):
    """The 409 for a new Supabase account with a linked row's email carries the fixed
    ``code`` the app translates (QA on #289), and changes nothing on the existing row:
    not its Supabase id, email or name (security review on #289)."""
    first = uuid.uuid4()
    h = auth_headers(first, "p@x.com", name="Parent")
    assert client.get("/api/me", headers=h).status_code == 200

    r = client.get("/api/me", headers=auth_headers(uuid.uuid4(), "P@x.com", name="Someone"))
    assert r.status_code == 409
    assert r.json()["code"] == "email_linked_elsewhere"
    assert "another account" in r.json()["detail"]
    with db_session_factory() as db:
        [user] = db.scalars(select(User)).all()
        assert (user.auth_id, user.email, user.display_name) == (first, "p@x.com", "Parent")


def test_me_has_no_email_notice_after_a_normal_change_or_none(client):
    """No clash, no notice: a plain email change is copied over, and an unchanged email
    (also when our row has it in another letter case) is just the email."""
    auth_id = uuid.uuid4()
    me = client.get("/api/me", headers=auth_headers(auth_id, "before@x.com")).json()
    assert me["email_not_updated"] is None  # no change
    me = client.get("/api/me", headers=auth_headers(auth_id, "after@x.com")).json()
    assert (me["email"], me["email_not_updated"]) == ("after@x.com", None)  # a normal change


def test_me_has_no_email_notice_for_a_letter_case_difference(client, db_session_factory):
    """Our row has ``Mom@X.com`` (made by the CLI), the token ``mom@x.com``: the same
    address, so no notice."""
    auth_id = uuid.uuid4()
    with db_session_factory() as db:
        db.add(User(email="Mom@X.com", display_name="Mom", auth_id=auth_id))
        db.commit()
    me = client.get("/api/me", headers=auth_headers(auth_id, "mom@x.com")).json()
    assert me["email_not_updated"] is None


def test_update_me(client, signup):
    h = signup("p@x.com")
    r = client.patch(
        "/api/me", json={"display_name": "Yotam", "account_type": "consultant"}, headers=h
    )
    assert r.status_code == 200
    assert (r.json()["display_name"], r.json()["account_type"]) == ("Yotam", "consultant")
    assert client.patch("/api/me", json={"display_name": ""}, headers=h).status_code == 422


def test_deactivated_user_is_rejected(client, signup, db_session_factory):
    h = signup("gone@x.com")
    with db_session_factory() as db:
        u = db.query(User).filter_by(email="gone@x.com").one()
        u.is_active = False
        db.commit()
    assert client.get("/api/me", headers=h).status_code == 401


def test_public_config(client):
    r = client.get("/api/config")
    assert r.json() == {
        "supabase_url": TEST_SUPABASE_URL,
        "supabase_publishable_key": "sb_publishable_test",
    }


# ---------- per-baby access ----------


def test_me_lists_only_my_babies_with_role(client, world):
    me = client.get("/api/me", headers=world.consultant).json()
    assert [(b["name"], b["role"], b["has_access"]) for b in me["babies"]] == [
        ("Gili", "consultant", True)
    ]
    assert me["account_type"] == AccountType.CONSULTANT


def test_stranger_cannot_see_or_touch_baby(client, world):
    base = f"/api/babies/{world.baby_id}"
    for method, path in [
        ("get", "/sleep"),
        ("get", "/sleep/status"),
        ("post", "/sleep/start"),
        ("get", "/members"),
        ("get", "/comments"),
    ]:
        assert getattr(client, method)(base + path, headers=world.stranger).status_code == 404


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
    for raw in ("postgres://u:p@h:5432/db", "postgresql://u:p@h:5432/db"):
        assert Settings(database_url=raw).database_url == "postgresql+psycopg://u:p@h:5432/db"
    assert Settings(database_url="sqlite:///x.db").database_url == "sqlite:///x.db"
