"""The invite form's refusals carry a fixed ``code`` the app translates (#360).

Five refusals of ``POST /api/babies/{id}/invitations`` used to answer only the English
``detail``, which the app showed as it was, in Hebrew too. Each now also answers a fixed
``code`` (a ``RefusalOut``, like ``invite_other_email`` on the accept side, #478). The status
and the English ``detail`` stay exactly as before, so an installed older app keeps working.
The rate-limit refusal also gives the minutes to wait as a number, so the app never reads
the number out of the English sentence.
"""

import pytest

from baby_sleep.routers.babies import get_invite_limiter
from baby_sleep.services.rate_limit import RateLimiter
from tests.test_family import accept, add_baby, future, invite


def _join(client, inviter, invitee, baby_id, email) -> None:
    """``invitee`` joins ``baby_id`` as a parent, invited by ``inviter``."""
    link = invite(client, inviter, baby_id, email).json()["link"]
    assert accept(client, invitee, link).is_success


def test_own_email(client, signup):
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    r = invite(client, mom, baby["id"], "Mom@X.com")
    assert r.status_code == 422
    assert r.json() == {"detail": "That's your own email", "code": "invite_own_email"}


def test_already_a_member(client, signup):
    mom, dad = signup("mom@x.com"), signup("dad@x.com")
    baby = add_baby(client, mom)
    _join(client, mom, dad, baby["id"], "dad@x.com")
    r = invite(client, mom, baby["id"], "dad@x.com")
    assert r.status_code == 409
    assert r.json() == {
        "detail": "This person is already part of this family",
        "code": "invite_already_member",
    }


def test_no_parent_seat_left(client, signup):
    """Mom plus a pending invite for a second parent: the family's two parent seats are taken."""
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    assert invite(client, mom, baby["id"], "dad@x.com").status_code == 201
    r = invite(client, mom, baby["id"], "grandma@x.com")
    assert r.status_code == 409
    assert r.json() == {
        "detail": "This family already has two parents (or a pending invite for one)",
        "code": "invite_parents_full",
    }


def test_no_parent_seat_left_for_a_consultant(client, signup):
    """The same refusal when the consultant invites the parent ("Add a family", Family)."""
    mom, dad, coach = signup("mom@x.com"), signup("dad@x.com"), signup("coach@x.com")
    baby = add_baby(client, mom)
    _join(client, mom, dad, baby["id"], "dad@x.com")
    link = invite(client, mom, baby["id"], "coach@x.com", "consultant", access_until=future())
    assert accept(client, coach, link.json()["link"]).is_success
    r = invite(client, coach, baby["id"], "aunt@x.com")
    assert (r.status_code, r.json()["code"]) == (409, "invite_parents_full")


def test_no_consultant_seat_left(client, signup):
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    r = invite(client, mom, baby["id"], "coach@x.com", "consultant", access_until=future())
    assert r.status_code == 201
    r = invite(client, mom, baby["id"], "coach2@x.com", "consultant", access_until=future())
    assert r.status_code == 409
    assert r.json() == {
        "detail": "This family already has an active consultant (or a pending invite for one)",
        "code": "invite_consultant_full",
    }


@pytest.mark.parametrize("window", [3600, 30])
def test_rate_limited_gives_the_minutes_as_a_number(client, signup, window):
    """Over the limit: 429, the same English text, the code, and the minutes as a number,
    the same N as in the text and at least 1 (a 30-second wait still says 1 min)."""
    limiter = RateLimiter(1, window)  # one limiter for every request, like the cached one
    client.app.dependency_overrides[get_invite_limiter] = lambda: limiter
    mom = signup("mom@x.com")
    baby = add_baby(client, mom)
    assert invite(client, mom, baby["id"], "dad@x.com").status_code == 201
    r = invite(client, mom, baby["id"], "dad@x.com")
    assert r.status_code == 429
    body = r.json()
    minutes = body["retry_after_minutes"]
    assert minutes == (60 if window == 3600 else 1)
    assert body == {
        "detail": f"Too many invitations. Try again in {minutes} min.",
        "code": "invite_rate_limited",
        "retry_after_minutes": minutes,
    }


def test_other_answers_are_unchanged(client, signup):
    """201, 403, 404 and a field's 422 answer as before: no code, no minutes."""
    mom, coach = signup("mom@x.com"), signup("coach@x.com")
    baby = add_baby(client, mom)
    ok = invite(client, mom, baby["id"], "coach@x.com", "consultant", access_until=future())
    assert ok.status_code == 201
    assert "code" not in ok.json() and "retry_after_minutes" not in ok.json()
    assert accept(client, coach, ok.json()["link"]).is_success

    r = invite(client, coach, baby["id"], "coach2@x.com", "consultant", access_until=future())
    assert r.status_code == 403
    assert r.json() == {"detail": "Consultants can invite parents only"}

    outsider = signup("outsider@x.com")
    r = invite(client, outsider, baby["id"], "dad@x.com")
    assert r.status_code == 404
    assert "code" not in r.json()

    r = invite(client, mom, baby["id"], "not-an-email")
    assert r.status_code == 422
    assert isinstance(r.json()["detail"], list) and "code" not in r.json()
