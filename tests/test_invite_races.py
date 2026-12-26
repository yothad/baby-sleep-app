"""Accepting an invitation when the family changed meanwhile, and the member list's edges (#167).

``services.family.accept_invitation`` is where a new person gets access to a baby, so every
branch of it has a test here (CLAUDE.md rule 3):

* someone already in the family opens a new invite sent to their (new) email: the invite is
  used up, nothing else moves;
* a consultant whose access ended is invited again: the same member row comes back to life
  with the new end date (no second row, no lost history);
* the family filled up between the invite and the accept: refused, no third parent;
* two accepts of the same person at the same moment (two taps, two tabs): the database's
  one-row-per-person rule catches the second, and the person is told to try again rather
  than seeing a 500.

Also the family screen's two leftovers in ``routers/babies.py``: a consultant viewing the list
is never offered "invite a consultant", and an end-date change whose member's account was
deleted at the same moment answers 404, not a 500. Synthetic users only.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import BabyMember, Invitation, Role, User
from baby_sleep.services import family
from tests.conftest import World, auth_headers
from tests.test_family import accept, add_baby, future, invite, token_from


def _expire_consultant(factory: sessionmaker[Session], member_id: str) -> None:
    """End the world's consultant's access a minute ago (as if the agreed period ran out)."""
    with factory() as db:
        m = db.get(BabyMember, uuid.UUID(member_id))
        assert m is not None
        m.access_until = datetime.now(UTC) - timedelta(minutes=1)
        db.commit()


def _members(factory: sessionmaker[Session], baby_id: str) -> list[tuple[str, Role]]:
    """(email, role) of every member row of the baby, whatever their access."""
    with factory() as db:
        rows = db.execute(
            select(User.email, BabyMember.role)
            .join(BabyMember, BabyMember.user_id == User.id)
            .where(BabyMember.baby_id == uuid.UUID(baby_id))
            .order_by(User.email)
        ).all()
        return [(email, role) for email, role in rows]


def _status(client: TestClient, link: str) -> str:
    """The invite's public status: pending, accepted, revoked or expired."""
    return str(client.get(f"/api/invitations/{token_from(link)}").json()["status"])


# ---------- accept_invitation ----------


def test_ended_consultant_accepting_a_new_invite_gets_access_back(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """The family works with the same consultant again after the first period ended.

    Her old member row is reused with the new end date: one row per person and baby (the
    unique constraint), so a fresh insert would fail.
    """
    _expire_consultant(db_session_factory, world.consultant_member_id)
    new_end = future(14)
    r = invite(
        client, world.mom, world.baby_id, "consultant@x.com", "consultant", access_until=new_end
    )
    assert r.status_code == 201, r.text

    joined = accept(client, world.consultant, r.json()["link"])
    assert joined.status_code == 200, joined.text
    assert joined.json()["role"] == "consultant"
    with db_session_factory() as db:
        m = db.get(BabyMember, uuid.UUID(world.consultant_member_id))
        assert m is not None and m.has_access()
        assert m.access_until is not None
        assert abs(m.access_until - datetime.fromisoformat(new_end)) < timedelta(seconds=1)
    # Same row, no duplicate; and she can read the log again.
    assert [e for e, _ in _members(db_session_factory, world.baby_id)].count(
        "consultant@x.com"
    ) == 1
    sleep_url = f"/api/babies/{world.baby_id}/sleep"
    assert client.get(sleep_url, headers=world.consultant).status_code == 200


def test_someone_already_in_the_family_just_uses_up_the_invite(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Dad, already a parent, opens a consultant invite sent to an address he has since
    moved his account to (he changed his email in Supabase after the invite was sent).

    The invite is used up, he stays a parent, and no consultant seat is taken by him. Before
    #478 any account could do this with any link; now only the invited email can (the refusal
    itself is tested in test_invite_email_only.py), so the email change is how he gets here.
    """
    _expire_consultant(db_session_factory, world.consultant_member_id)
    r = invite(
        client, world.mom, world.baby_id, "dad.new@x.com", "consultant", access_until=future()
    )
    assert r.status_code == 201, r.text
    link = r.json()["link"]
    assert accept(client, world.dad, link).status_code == 403  # still dad@x.com: refused

    with db_session_factory() as db:
        dad_auth_id = db.scalar(select(User.auth_id).where(User.email == "dad@x.com"))
    assert dad_auth_id is not None
    dad_now = auth_headers(dad_auth_id, "dad.new@x.com")
    joined = accept(client, dad_now, link)
    assert joined.status_code == 200, joined.text
    assert joined.json()["role"] == "parent"
    assert _status(client, link) == "accepted"
    assert ("dad.new@x.com", Role.PARENT) in _members(db_session_factory, world.baby_id)
    # The seat the invite reserved is free again for a real consultant.
    members = client.get(f"/api/babies/{world.baby_id}/members", headers=world.mom).json()
    assert members["can_invite_consultant"] is True


def test_family_filled_up_between_invite_and_accept_is_refused(
    client: TestClient, signup, db_session_factory: sessionmaker[Session]
) -> None:
    """A baby never gets a third parent, even if the seat the invite held was taken.

    Through the API an invite reserves its seat, so the seat is taken here straight in the
    database (standing in for anything that adds a member without an invite). The check in
    ``accept_invitation`` is the last guard.
    """
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "dad@x.com").json()["link"]
    with db_session_factory() as db:
        grandma = User(auth_id=uuid.uuid4(), email="grandma@x.com", display_name="grandma")
        db.add(grandma)
        db.flush()
        db.add(BabyMember(baby_id=uuid.UUID(baby["id"]), user_id=grandma.id, role=Role.PARENT))
        db.commit()

    r = accept(client, signup("dad@x.com"), link)
    assert r.status_code == 409
    assert r.json()["detail"] == "This family is already complete"
    assert _status(client, link) == "pending"  # nothing was used up
    assert [e for e, _ in _members(db_session_factory, baby["id"])] == [
        "grandma@x.com",
        "mom@x.com",
    ]


def test_two_accepts_at_the_same_moment_ask_to_try_again(
    client: TestClient, signup, db_session_factory: sessionmaker[Session]
) -> None:
    """Dad taps "Join" on his phone and laptop at once: both requests see no member row yet.

    The first one saves his membership; the second one's insert breaks the one-row-per-person
    rule at commit. He gets a 409 "please try again" (not a 500), the invite stays as it was
    in that request, and a retry finds him already in.
    """
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "dad@x.com").json()["link"]
    dad_headers = signup("dad@x.com")
    baby_id = uuid.UUID(baby["id"])

    with db_session_factory() as db:
        inv = db.scalar(select(Invitation))
        dad = db.scalar(select(User).where(User.email == "dad@x.com"))
        assert inv is not None and dad is not None
        real_commit = db.commit
        raced = False

        def racing_commit() -> None:
            """The other device's accept is saved just before this one's commit."""
            nonlocal raced
            if not raced:
                raced = True
                with db_session_factory() as other:
                    other.add(BabyMember(baby_id=baby_id, user_id=dad.id, role=Role.PARENT))
                    other.commit()
            real_commit()

        db.commit = racing_commit  # type: ignore[method-assign]
        with pytest.raises(family.FamilyError) as caught:
            family.accept_invitation(db, inv, dad, "dad@x.com")
        assert str(caught.value) == "Could not accept this invitation, please try again"
        assert caught.value.status == 409

    # One membership only, and trying again simply works.
    assert _members(db_session_factory, baby["id"]).count(("dad@x.com", Role.PARENT)) == 1
    again = accept(client, dad_headers, link)
    assert again.status_code == 200, again.text
    assert again.json()["role"] == "parent"


# ---------- the family screen (routers/babies.py) ----------


def test_consultant_is_never_offered_to_invite_a_consultant(
    client: TestClient, world: World, db_session_factory: sessionmaker[Session]
) -> None:
    """Consultants invite parents only, so the screen hides "invite a consultant" for them,
    even when the consultant seat is free (here: the world has one parent, so a parent seat
    is free too, and that button stays)."""
    with db_session_factory() as db:
        db.execute(
            delete(BabyMember).where(
                BabyMember.user_id.in_(select(User.id).where(User.email == "dad@x.com"))
            )
        )
        db.commit()
    r = client.get(f"/api/babies/{world.baby_id}/members", headers=world.consultant)
    assert r.status_code == 200, r.text
    assert r.json()["can_invite_parent"] is True
    assert r.json()["can_invite_consultant"] is False


def test_end_date_change_when_the_consultants_account_is_deleted_meanwhile(
    client: TestClient,
    world: World,
    db_session_factory: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Mom changes the consultant's end date while the consultant deletes her account.

    The change is saved, then the account (and with it the membership) is gone before the
    answer is built: 404 "Member not found", never a 500 on a missing user.
    """
    real_update = family.update_consultant_access

    def update_then_account_deleted(*args, **kwargs):
        target = real_update(*args, **kwargs)
        with db_session_factory() as other:
            other.execute(delete(User).where(User.email == "consultant@x.com"))
            other.commit()
        return target

    monkeypatch.setattr(family, "update_consultant_access", update_then_account_deleted)
    url = f"/api/babies/{world.baby_id}/members/{world.consultant_member_id}"
    r = client.patch(url, json={"access_until": future(10)}, headers=world.mom)
    assert r.status_code == 404
    assert r.json()["detail"] == "Member not found"
