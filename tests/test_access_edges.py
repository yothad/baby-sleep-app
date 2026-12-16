"""Edge cases of sign-in and per-baby access that the main access tests don't reach.

``deps.py`` and ``security.py`` are the single choke point for "who is calling, and may
they touch this baby?" (CLAUDE.md rule 3), so each branch there gets a test: odd tokens,
an account whose email changed, two first requests racing, Supabase's key server being
down, and the consultant's ``access_until`` boundary. Also the family screen's ids: a member
or invitation of another family is 404 through your own baby, a consultant can't revoke a
parent's invitation or change another consultant's dates. Synthetic users only.
"""

import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep import deps, security
from baby_sleep.config import Settings
from baby_sleep.models import BabyMember, Role, User
from baby_sleep.security import AuthClaims
from tests.conftest import TEST_JWT_SECRET, TEST_SUPABASE_URL, World, auth_headers, make_token


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _claims(auth_id: uuid.UUID, email: str) -> AuthClaims:
    return AuthClaims(auth_id=auth_id, email=email, display_name=None, account_type=None)


# ---------- tokens (security.py) ----------


def test_jwks_client_points_at_the_projects_key_url() -> None:
    """Building the key client fetches nothing yet; it only remembers where the keys are."""
    url = f"{TEST_SUPABASE_URL}/auth/v1/.well-known/jwks.json"
    security._jwks_client.cache_clear()
    try:
        client = security._jwks_client(url)
        assert client.uri == url
        assert security._jwks_client(url) is client  # cached: one client per URL
    finally:
        security._jwks_client.cache_clear()


def test_asymmetric_token_refused_when_supabase_url_is_missing() -> None:
    """An ES256 token can't be checked without knowing whose public keys to use."""
    # Only the header is read before refusing, so a made-up signature is enough.
    header = jwt.utils.base64url_encode(b'{"alg":"ES256","typ":"JWT"}').decode()
    body = jwt.utils.base64url_encode(b'{"sub":"x"}').decode()
    with pytest.raises(jwt.InvalidTokenError, match="SUPABASE_URL"):
        security.verify_access_token(f"{header}.{body}.c2ln", Settings(supabase_url=""))


@pytest.mark.parametrize(
    ("alg", "key"),
    [
        ("HS512", TEST_JWT_SECRET * 2),  # doubled: long enough for HS512
        ("none", ""),  # an unsigned token; PyJWT takes "" as "no key"
    ],
)
def test_unsupported_algorithm_refused(alg: str, key: str) -> None:
    """Only HS256 (legacy secret) and the asymmetric algorithms are accepted."""
    payload = {"sub": str(uuid.uuid4()), "role": "authenticated"}
    token = jwt.encode(payload, key, algorithm=alg)
    with pytest.raises(jwt.InvalidTokenError, match="Unsupported token algorithm"):
        security.verify_access_token(token)


def test_subject_that_is_not_a_uuid_is_refused(client: TestClient) -> None:
    h = _bearer(make_token("not-a-uuid", "a@x.com"))
    assert client.get("/api/me", headers=h).status_code == 401
    with pytest.raises(jwt.InvalidTokenError, match="Bad subject"):
        security.verify_access_token(make_token("not-a-uuid", "a@x.com"))


@pytest.mark.parametrize("email", ["", "   "])
def test_token_without_email_is_refused(client: TestClient, email: str) -> None:
    token = make_token(uuid.uuid4(), email)
    assert client.get("/api/me", headers=_bearer(token)).status_code == 401
    with pytest.raises(jwt.InvalidTokenError, match="no email"):
        security.verify_access_token(token)


def test_non_bearer_scheme_is_401(client: TestClient) -> None:
    token = make_token(uuid.uuid4(), "a@x.com")
    assert client.get("/api/me", headers={"Authorization": f"Basic {token}"}).status_code == 401


def test_key_server_down_is_503_not_401(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If Supabase's public keys can't be fetched, say "try again later" (503) rather than
    "you're signed out" (401), so the app doesn't throw people back to the login screen."""

    def down(token: str, settings: Settings | None = None) -> AuthClaims:
        raise jwt.PyJWKClientError("connection refused")

    monkeypatch.setattr(deps, "verify_access_token", down)
    r = client.get("/api/me", headers=auth_headers(uuid.uuid4(), "a@x.com"))
    assert r.status_code == 503


# ---------- linking a token to our users row (deps._find_or_create_user) ----------


def test_email_changed_in_supabase_is_copied_to_the_account(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    auth_id = uuid.uuid4()
    assert client.get("/api/me", headers=auth_headers(auth_id, "old@x.com")).status_code == 200
    me = client.get("/api/me", headers=auth_headers(auth_id, "New@x.com")).json()
    assert me["email"] == "new@x.com"
    with db_session_factory() as db:
        assert db.scalars(select(User.email)).all() == ["new@x.com"]


def test_same_email_from_a_new_supabase_account_is_refused(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    """A row already linked to one Supabase account is never moved to another one (#289
    review): the email may now belong to someone else (an inbox given up after an email
    change). The new account gets a 409 and no row; the first login keeps its account.
    Until #289 this re-linked the row, so that someone whose Supabase login was deleted
    got their account back by signing up again; that now needs a person to unlink it."""
    first, second = uuid.uuid4(), uuid.uuid4()
    assert client.get("/api/me", headers=auth_headers(first, "p@x.com")).status_code == 200
    assert client.get("/api/me", headers=auth_headers(second, "P@x.com")).status_code == 409
    with db_session_factory() as db:
        [user] = db.scalars(select(User)).all()
        assert user.auth_id == first
    assert client.get("/api/me", headers=auth_headers(first, "p@x.com")).status_code == 200


def test_unlinked_row_is_still_claimed_by_email(
    client: TestClient, db_session_factory: sessionmaker[Session]
) -> None:
    """A row with no Supabase id yet (made by the CLI, or unlinked by a person) is still
    claimed by the first account that signs in with its email."""
    with db_session_factory() as db:
        db.add(User(email="pre.made@x.com", display_name="Pre-made"))
        db.commit()
    auth_id = uuid.uuid4()
    assert client.get("/api/me", headers=auth_headers(auth_id, "pre.made@x.com")).status_code == 200
    with db_session_factory() as db:
        [user] = db.scalars(select(User)).all()
        assert user.auth_id == auth_id


def test_refused_link_warning_names_the_user_id_not_the_email(
    db_session_factory: sessionmaker[Session], caplog: pytest.LogCaptureFixture
) -> None:
    """The refusal leaves a warning, but logs carry no personal data (#133): the warning
    names our user id, never the email address."""
    first, second = uuid.uuid4(), uuid.uuid4()
    with db_session_factory() as db:
        user = deps._find_or_create_user(db, _claims(first, "relink.parent@x.com"))
        with caplog.at_level("WARNING", logger="baby_sleep.auth"), pytest.raises(HTTPException):
            deps._find_or_create_user(db, _claims(second, "relink.parent@x.com"))
        [record] = [r for r in caplog.records if r.name == "baby_sleep.auth"]
        message = record.getMessage()
        assert str(user.id) in message
        assert "relink.parent" not in message and "@" not in message


def test_two_first_requests_at_once_end_with_one_user(
    db_session_factory: sessionmaker[Session],
) -> None:
    """The app sends several requests right after sign-up. If another request creates the
    user between our lookup and our insert, we use that row instead of failing."""
    auth_id = uuid.uuid4()
    with db_session_factory() as db:
        real_commit = db.commit
        calls = {"n": 0}

        def racing_commit() -> None:
            calls["n"] += 1
            if calls["n"] == 1:  # the other request wins the race
                with db_session_factory() as other:
                    other.add(User(auth_id=auth_id, email="race@x.com", display_name="race"))
                    other.commit()
            real_commit()

        db.commit = racing_commit  # type: ignore[method-assign]
        user = deps._find_or_create_user(db, _claims(auth_id, "race@x.com"))
        assert user.auth_id == auth_id
    with db_session_factory() as db:
        assert len(db.scalars(select(User)).all()) == 1


def test_insert_failure_for_another_reason_is_not_hidden(
    db_session_factory: sessionmaker[Session],
) -> None:
    """If the insert fails and no other request created the user, the error is raised
    (never a request that silently runs as nobody)."""
    with db_session_factory() as db:

        def failing_commit() -> None:
            raise IntegrityError("INSERT", {}, Exception("boom"))

        db.commit = failing_commit  # type: ignore[method-assign]
        with pytest.raises(IntegrityError):
            deps._find_or_create_user(db, _claims(uuid.uuid4(), "fail@x.com"))


# ---------- per-baby access ----------


def _set_access_until(
    factory: sessionmaker[Session], member_id: str, until: datetime | None
) -> None:
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(member_id))
        assert m is not None
        m.access_until = until
        db.commit()


def test_consultant_with_a_future_end_date_reads_but_never_writes(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    _set_access_until(
        db_session_factory, world.consultant_member_id, datetime.now(UTC) + timedelta(days=3)
    )
    base = f"/api/babies/{world.baby_id}/sleep"
    assert client.get(base, headers=world.consultant).status_code == 200
    assert client.post(f"{base}/start", headers=world.consultant).status_code == 403


def test_access_ends_exactly_at_access_until() -> None:
    """``has_access`` is "before the end", so the end moment itself is already closed."""
    end = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
    m = BabyMember(role=Role.CONSULTANT, access_until=end)
    assert m.has_access(end - timedelta(seconds=1))
    assert not m.has_access(end)
    assert not m.has_access(end + timedelta(seconds=1))
    # Parents, and consultants without an end date, never lose access this way.
    assert BabyMember(role=Role.PARENT, access_until=end).has_access(end + timedelta(days=1))
    assert BabyMember(role=Role.CONSULTANT, access_until=None).has_access(end)


def test_managing_members_of_someone_elses_baby_is_404(client: TestClient, world: World) -> None:
    """``member_access`` (used to change or leave a membership) still hides other
    families' babies: 404, as if the baby didn't exist."""
    url = f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}"
    assert client.patch(url, json={"end_now": True}, headers=world.stranger).status_code == 404
    assert client.delete(url, headers=world.stranger).status_code == 404
    # Nothing changed for the real consultant.
    babies = client.get("/api/me", headers=world.consultant).json()["babies"]
    assert [(b["name"], b["has_access"]) for b in babies] == [("Gili", True)]


# ---------- a member or an invitation of another family, through your own baby ----------
# The baby in the URL is one the caller may manage, but the member or invitation id belongs
# to another family. The router checks that the id is this baby's (``_target`` / ``revoke``),
# so nobody can end, remove or revoke something in a family they aren't in by pairing their
# own baby id with someone else's id.


def _member_id(factory: sessionmaker[Session], baby_id: str, email: str) -> str:
    with factory() as s:
        m = s.scalar(
            select(BabyMember)
            .join(User, User.id == BabyMember.user_id)
            .where(BabyMember.baby_id == uuid.UUID(baby_id), User.email == email)
        )
        assert m is not None
        return str(m.id)


def _invite(client: TestClient, h: dict[str, str], baby_id: str, email: str) -> str:
    r = client.post(
        f"/api/babies/{baby_id}/invitations", json={"email": email, "role": "parent"}, headers=h
    )
    assert r.status_code == 201, r.text
    return str(r.json()["id"])


def _pending(client: TestClient, h: dict[str, str], baby_id: str) -> list[str]:
    r = client.get(f"/api/babies/{baby_id}/members", headers=h)
    assert r.status_code == 200, r.text
    return [i["id"] for i in r.json()["invitations"]]


def test_a_member_of_another_family_is_404_through_your_own_baby(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Mom manages her own baby, but the member id is the stranger's, in the other family:
    404 for changing it and for removing it, and the stranger is still a parent there."""
    strangers = _member_id(db_session_factory, world.other_baby_id, "stranger@x.com")
    url = f"/api/babies/{world.baby_id}/members/{strangers}"
    r = client.patch(url, json={"end_now": True}, headers=world.mom)
    assert (r.status_code, r.json()["detail"]) == (404, "Member not found")
    assert client.delete(url, headers=world.mom).status_code == 404
    unknown = f"/api/babies/{world.baby_id}/members/{uuid.uuid4()}"
    assert client.patch(unknown, json={"end_now": True}, headers=world.mom).status_code == 404
    babies = client.get("/api/me", headers=world.stranger).json()["babies"]
    assert [(b["name"], b["role"], b["has_access"]) for b in babies] == [("Other", "parent", True)]


def test_an_invitation_of_another_family_is_404_through_your_own_baby(
    client: TestClient, world: World
) -> None:
    """The stranger's pending invitation can't be revoked through mom's baby (404), nor by
    an unknown id, and it stays pending in the stranger's family."""
    theirs = _invite(client, world.stranger, world.other_baby_id, "their-partner@x.com")
    r = client.delete(f"/api/babies/{world.baby_id}/invitations/{theirs}", headers=world.mom)
    assert (r.status_code, r.json()["detail"]) == (404, "Invitation not found")
    unknown = f"/api/babies/{world.baby_id}/invitations/{uuid.uuid4()}"
    assert client.delete(unknown, headers=world.mom).status_code == 404
    assert _pending(client, world.stranger, world.other_baby_id) == [theirs]


def test_a_consultant_cannot_revoke_an_invitation_a_parent_sent(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """In their own family a consultant may revoke only invitations they sent themselves:
    a parent's is refused (403) and stays pending."""
    with db_session_factory() as s:  # free a parent seat so mom can invite
        dad = s.get(
            BabyMember, uuid.UUID(_member_id(db_session_factory, world.baby_id, "dad@x.com"))
        )
        assert dad is not None
        s.delete(dad)
        s.commit()
    moms = _invite(client, world.mom, world.baby_id, "grandma@x.com")
    r = client.delete(f"/api/babies/{world.baby_id}/invitations/{moms}", headers=world.consultant)
    assert (r.status_code, r.json()["detail"]) == (403, "Not allowed")
    assert _pending(client, world.mom, world.baby_id) == [moms]


def test_a_consultant_cannot_change_another_consultants_access(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """A family with an earlier consultant (access ended) and the current one. The current
    consultant can't touch the earlier one's dates (403: only parents, or the consultant
    themself). The earlier one can't extend their own access while another consultant is
    active (the one-active-consultant limit), and nothing changes."""
    ended = datetime.now(UTC) - timedelta(days=1)
    with db_session_factory() as s:
        earlier = _user_row(s, "earlier-consultant@x.com")
        member = BabyMember(
            baby_id=uuid.UUID(world.baby_id),
            user_id=earlier.id,
            role=Role.CONSULTANT,
            access_until=ended,
        )
        s.add(member)
        s.commit()
        earlier_auth, member_id = earlier.auth_id, str(member.id)
    url = f"/api/babies/{world.baby_id}/members/{member_id}"
    later = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    r = client.patch(url, json={"access_until": later}, headers=world.consultant)
    assert (r.status_code, r.json()["detail"]) == (403, "Not allowed")
    earlier_h = auth_headers(earlier_auth, "earlier-consultant@x.com")
    r = client.patch(url, json={"access_until": later}, headers=earlier_h)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "This family already has an active consultant"
    with db_session_factory() as s:
        row = s.get(BabyMember, uuid.UUID(member_id))
        assert row is not None and row.access_until == ended


def _user_row(s: Session, email: str) -> User:
    u = User(auth_id=uuid.uuid4(), email=email, display_name=email.split("@")[0])
    s.add(u)
    s.flush()
    return u
