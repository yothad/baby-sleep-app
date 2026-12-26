"""Accepting an invitation only with the invited email (#478, Yotam's option (b)).

A signed-in account whose email differs from the invited one is refused with a 403 and the
fixed code ``invite_other_email``, which the app translates. The email compared is the one
in the Supabase sign-in token (verified by Supabase), not the copy on our ``users`` row:
after an email change that clashed (#289) the two differ, and only the token's is proven.
Letter case doesn't matter.
"""

import uuid

from baby_sleep.models import BabyMember, User
from tests.conftest import auth_headers
from tests.test_family import accept, add_baby, future, invite, token_from


def _status(client, link: str) -> str:
    """The invitation's public status: pending, accepted, revoked or expired."""
    status: str = client.get(f"/api/invitations/{token_from(link)}").json()["status"]
    return status


def test_other_email_is_refused_and_the_invite_stays_open(client, signup, db_session_factory):
    """Michal was invited at her work email but is signed in with Gmail: refused, nothing
    changes, and the invitation can still be accepted with the invited email."""
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "michal@work.com").json()["link"]

    gmail = signup("michal@gmail.com")
    r = accept(client, gmail, link)
    assert r.status_code == 403
    assert r.json()["code"] == "invite_other_email"
    assert "michal@work.com" in r.json()["detail"]  # the invitation page already shows it
    assert client.get(f"/api/babies/{baby['id']}/sleep", headers=gmail).status_code == 404
    assert _status(client, link) == "pending"
    with db_session_factory() as db:
        assert db.query(BabyMember).filter_by(role="parent").count() == 1  # only mom

    work = signup("michal@work.com")
    assert accept(client, work, link).status_code == 200


def test_consultant_invite_is_refused_for_another_email_too(client, signup, db_session_factory):
    """The same rule for a consultant invitation; the account type isn't switched either."""
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    r = invite(client, mom, baby["id"], "coach@x.com", role="consultant", access_until=future())
    assert r.status_code == 201, r.text
    link = r.json()["link"]
    other = signup("someone@x.com")
    assert accept(client, other, link).status_code == 403
    with db_session_factory() as db:
        assert db.query(User).filter_by(email="someone@x.com").one().account_type == "parent"


def test_letter_case_does_not_matter(client, signup):
    """Invited as Dad@X.com, signed in as DAD@x.COM: the same inbox."""
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "Dad@X.com").json()["link"]
    assert accept(client, signup("DAD@x.COM"), link).status_code == 200


def test_used_invite_still_answers_410_for_another_email(client, signup):
    """A used-up invitation says so (410) whoever asks, as before: no new information."""
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "dad@x.com").json()["link"]
    assert accept(client, signup("dad@x.com"), link).status_code == 200
    assert accept(client, signup("someone@x.com"), link).status_code == 410


def _clash(client, db_session_factory) -> tuple[uuid.UUID, dict[str, str]]:
    """Account A signs up as new@x.com, then changes its Supabase email to dad@x.com, which a
    pre-made row already has (#289): our row keeps new@x.com, the token says dad@x.com.
    Returns A's Supabase id and its headers with the new token."""
    with db_session_factory() as db:
        db.add(User(email="dad@x.com", display_name="Pre-made"))
        db.commit()
    a_id = uuid.uuid4()
    assert client.get("/api/me", headers=auth_headers(a_id, "new@x.com")).status_code == 200
    a_now = auth_headers(a_id, "dad@x.com")
    assert client.get("/api/me", headers=a_now).json()["email_not_updated"] == "dad@x.com"
    return a_id, a_now


def test_after_a_clash_the_token_email_is_the_one_compared(client, signup, db_session_factory):
    """#289: our row still has the old email (new@x.com). The token's email (dad@x.com) is
    the verified one, so an invite to dad@x.com is accepted ..."""
    _, a_now = _clash(client, db_session_factory)
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "dad@x.com").json()["link"]
    assert accept(client, a_now, link).status_code == 200


def test_after_a_clash_the_old_stored_email_does_not_count(client, signup, db_session_factory):
    """... and an invite to the old address on our row (new@x.com) is refused: the account
    no longer has that inbox in Supabase."""
    _, a_now = _clash(client, db_session_factory)
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    link = invite(client, mom, baby["id"], "new@x.com").json()["link"]
    r = accept(client, a_now, link)
    assert r.status_code == 403
    assert r.json()["code"] == "invite_other_email"
