"""Accepting an invitation: each refusal carries a fixed ``code`` the app translates (#555).

The invite form's refusals got codes in #360, and "sent to another email" in #478. The other
refusals of ``POST /api/invitations/{token}/accept`` answered only the English ``detail``,
which the app showed as it was, in Hebrew too ("This invitation is revoked"). Each now also
answers a code. The status and the English ``detail`` stay exactly as before, so an
installed older app keeps working and ``test_family.py`` / ``test_invite_races.py`` pass
untouched. Synthetic users only.
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any, get_args

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.orm import Session, sessionmaker

from baby_sleep.models import BabyMember, Invitation, Role, User
from baby_sleep.services import family
from tests.test_family import accept, add_baby, invite, token_from


def _invited(client: TestClient, signup) -> tuple[dict[str, str], str, dict[str, Any]]:
    """Mom's baby, a pending parent invitation link for dad, and dad's sign-in headers."""
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "dad@x.com").json()["link"]
    return mom, link, {"baby": baby, "dad": signup("dad@x.com")}


def _cancel(client: TestClient, mom: dict[str, str], baby_id: str) -> None:
    """Mom cancels the family's one pending invitation (Family, Cancel)."""
    [inv] = client.get(f"/api/babies/{baby_id}/members", headers=mom).json()["invitations"]
    r = client.delete(f"/api/babies/{baby_id}/invitations/{inv['id']}", headers=mom)
    assert r.status_code == 204


def test_cancelled(client, signup):
    mom, link, ctx = _invited(client, signup)
    _cancel(client, mom, ctx["baby"]["id"])
    r = accept(client, ctx["dad"], link)
    assert r.status_code == 410
    assert r.json() == {"detail": "This invitation is revoked", "code": "invite_revoked"}


def test_cancelled_answers_410_first_whoever_asks(client, signup):
    """Another email asking about a cancelled invitation gets the 410, not the 403: the
    403 ``invite_other_email`` is only for a pending one (#478)."""
    mom, link, ctx = _invited(client, signup)
    _cancel(client, mom, ctx["baby"]["id"])
    r = accept(client, signup("someone@x.com"), link)
    assert (r.status_code, r.json()["code"]) == (410, "invite_revoked")


def test_expired(client, signup, db_session_factory):
    _, link, ctx = _invited(client, signup)
    with db_session_factory() as db:
        inv = db.scalars(select(Invitation)).one()
        inv.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.commit()
    r = accept(client, ctx["dad"], link)
    assert r.status_code == 410
    assert r.json() == {"detail": "This invitation is expired", "code": "invite_expired"}


def test_used(client, signup):
    _, link, ctx = _invited(client, signup)
    assert accept(client, ctx["dad"], link).status_code == 200
    r = accept(client, ctx["dad"], link)
    assert r.status_code == 410
    assert r.json() == {"detail": "This invitation is accepted", "code": "invite_accepted"}


def test_every_status_that_cannot_be_accepted_has_a_code():
    """A new invitation status added without a code would be a KeyError (a 500) on accept."""
    codes = getattr(family, "_NOT_PENDING_CODES", {})  # getattr: the file still runs on dev
    assert set(codes) == set(get_args(family.InviteStatus)) - {"pending"}


def test_cancelled_signed_out_answers_401_with_no_code(client, signup):
    """Signing in comes before anything about the invitation: no code, nothing revealed."""
    mom, link, ctx = _invited(client, signup)
    _cancel(client, mom, ctx["baby"]["id"])
    r = client.post(f"/api/invitations/{token_from(link)}/accept")
    assert r.status_code == 401
    assert "code" not in r.json()


def _take_the_parent_seat(db_session_factory, baby_id: str) -> None:
    """Grandma becomes the second parent straight in the database (as test_invite_races.py),
    so the seat the invitation held is taken."""
    with db_session_factory() as db:
        grandma = User(auth_id=uuid.uuid4(), email="grandma@x.com", display_name="grandma")
        db.add(grandma)
        db.flush()
        db.add(BabyMember(baby_id=uuid.UUID(baby_id), user_id=grandma.id, role=Role.PARENT))
        db.commit()


def test_family_full_asked_by_another_email_answers_403(client, signup, db_session_factory):
    """The email check comes before the seat check: another email learns nothing about the
    family's seats."""
    _, link, ctx = _invited(client, signup)
    _take_the_parent_seat(db_session_factory, ctx["baby"]["id"])
    r = accept(client, signup("someone@x.com"), link)
    assert (r.status_code, r.json()["code"]) == (403, "invite_other_email")


def test_family_already_complete(client, signup, db_session_factory):
    """The seat the invitation held was taken meanwhile (straight in the database, as in
    test_invite_races.py): 409 with its code, and the invitation stays pending."""
    _, link, ctx = _invited(client, signup)
    _take_the_parent_seat(db_session_factory, ctx["baby"]["id"])
    r = accept(client, ctx["dad"], link)
    assert r.status_code == 409
    assert r.json() == {
        "detail": "This family is already complete",
        "code": "invite_family_full",
    }


def test_saved_at_the_same_moment(
    client, signup, db_session_factory: sessionmaker[Session], monkeypatch: pytest.MonkeyPatch
):
    """Two Join taps at once (two devices): the other one's membership is saved just before
    this request's commit, which then breaks the one-row-per-person rule. 409 with its code;
    a second tap joins (test_invite_races.py checks that part at the service level)."""
    _, link, ctx = _invited(client, signup)
    with db_session_factory() as db:
        dad_id = db.scalars(select(User.id).where(User.email == "dad@x.com")).one()
    baby_id = uuid.UUID(ctx["baby"]["id"])
    raced = False

    def other_device_first(session: Session) -> None:
        """Before the request's first commit, the other device saves dad's membership."""
        nonlocal raced
        if raced or not any(isinstance(o, BabyMember) for o in session.new):
            return
        raced = True
        with db_session_factory() as other:
            other.add(BabyMember(baby_id=baby_id, user_id=dad_id, role=Role.PARENT))
            other.commit()

    event.listen(Session, "before_commit", other_device_first)
    try:
        r = accept(client, ctx["dad"], link)
    finally:
        event.remove(Session, "before_commit", other_device_first)
    assert raced
    assert r.status_code == 409
    assert r.json() == {
        "detail": "Could not accept this invitation, please try again",
        "code": "invite_accept_retry",
    }
    again = accept(client, ctx["dad"], link)
    assert again.status_code == 200, again.text
