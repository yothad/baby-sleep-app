"""Stored emails with a reserved domain (.test, .local, ...) must not break responses (#146).

Such an address can reach the database through the admin CLI or a sign-in token; the
``email-validator`` package refuses it. Output models return stored data as it is, while
input models (what a user types) still validate it.
"""

import uuid
from datetime import UTC, datetime, timedelta

from baby_sleep.models import BabyMember, Invitation, Role, User
from baby_sleep.security import new_invite_token
from tests.conftest import auth_headers

RESERVED = "grandma@family.test"


def _add_grandma(db_session_factory, baby_id: str) -> dict[str, str]:
    """A parent added by the CLI with a reserved-domain email; returns her auth headers."""
    with db_session_factory() as db:
        auth_id = uuid.uuid4()
        u = User(auth_id=auth_id, email=RESERVED, display_name="Grandma")
        db.add(u)
        db.flush()
        db.add(BabyMember(baby_id=uuid.UUID(baby_id), user_id=u.id, role=Role.PARENT))
        db.commit()
        return auth_headers(auth_id, RESERVED)


def _add_invitation(db_session_factory, baby_id: str) -> str:
    """A pending invitation to a reserved-domain email, inserted directly; returns the token."""
    raw, token_hash = new_invite_token()
    with db_session_factory() as db:
        db.add(
            Invitation(
                baby_id=uuid.UUID(baby_id),
                email=RESERVED,
                role=Role.PARENT,
                token_hash=token_hash,
                expires_at=datetime.now(UTC) + timedelta(days=7),
            )
        )
        db.commit()
    return raw


def test_members_list_survives_reserved_domain_email(client, world, db_session_factory):
    _add_grandma(db_session_factory, world.baby_id)
    for who in (world.mom, world.consultant):
        r = client.get(f"/api/babies/{world.baby_id}/members", headers=who)
        assert r.status_code == 200, r.text
        assert RESERVED in [m["email"] for m in r.json()["members"]]


def test_me_survives_reserved_domain_email(client, world, db_session_factory):
    grandma = _add_grandma(db_session_factory, world.baby_id)
    r = client.get("/api/me", headers=grandma)
    assert r.status_code == 200, r.text
    assert r.json()["email"] == RESERVED


def test_invitation_views_survive_reserved_domain_email(client, world, db_session_factory):
    raw = _add_invitation(db_session_factory, world.baby_id)
    r = client.get(f"/api/invitations/{raw}")
    assert r.status_code == 200, r.text
    assert r.json()["email"] == RESERVED
    r = client.get(f"/api/babies/{world.baby_id}/members", headers=world.mom)
    assert r.status_code == 200, r.text
    assert RESERVED in [i["email"] for i in r.json()["invitations"]]


def test_inviting_a_reserved_domain_email_is_still_refused(client, world):
    r = client.post(
        f"/api/babies/{world.baby_id}/invitations",
        json={"email": "x@family.test", "role": "parent"},
        headers=world.mom,
    )
    assert r.status_code == 422
    # The app words this refusal itself by the field it points at (#326): never by its text.
    assert [p["loc"] for p in r.json()["detail"]] == [["body", "email"]]


def test_a_malformed_invite_email_points_at_the_email_field(client, world):
    """The invite sheet checks the form itself first; should a malformed email reach the server
    anyway (an old cached app), the 422 still points at ``email`` for the app's own words."""
    for bad in ("not-an-email", "", "a@b@c.com"):
        r = client.post(
            f"/api/babies/{world.baby_id}/invitations",
            json={"email": bad, "role": "parent"},
            headers=world.mom,
        )
        assert r.status_code == 422, bad
        assert [p["loc"] for p in r.json()["detail"]] == [["body", "email"]], bad


def test_outsider_still_gets_404_on_members(client, world, db_session_factory):
    _add_grandma(db_session_factory, world.baby_id)
    r = client.get(f"/api/babies/{world.baby_id}/members", headers=world.stranger)
    assert r.status_code == 404
