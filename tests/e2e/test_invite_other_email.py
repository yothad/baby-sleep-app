"""An invitation opened while signed in with another email than the invited one (#478).

Only the invited email may join (Yotam's option (b)). The invitation screen says so at once,
in the app's language: the invited address, the one signed in, and what to do. There is no
Join button, and Continue leaves the screen. If the app's copy of the email is out of date
and Join is offered anyway, the server's refusal (403, ``invite_other_email``) shows the same
words. At 360 px in English and Hebrew the words fit and nothing scrolls sideways. Synthetic
accounts only.

**Log out and switch account** (#522), the screen's primary button: a deliberate Log out that
keeps the opened invitation on the phone (Account → Log out deletes it, #363), so the log-in
screen offers it with the invited email filled in, and signing in with that email shows Join
without opening the link again. With taps waiting it asks the Log out question first.
"""

import json
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import (
    PASSWORD,
    App,
    Family,
    Person,
    assert_fits,
    en,
    he,
    isolated,
    new_person,
)


def _invite(family: Family, email: str) -> str:
    """The path of a new parent invitation to ``email`` (made through the API)."""
    body = {"email": email, "role": "parent"}
    link = family.api.post(f"/api/babies/{family.baby_id}/invitations", json=body)["link"]
    [token] = parse_qs(urlparse(link).query)["invite"]
    return f"/?invite={token}"


def _signed_in(app: App) -> Person:
    """Someone already signed in here, with their own email."""
    person = app.auth.add(new_person("other"))
    app.api(person).get("/api/me")
    return person


@pytest.mark.parametrize("lang", ["en", "he"])
def test_another_email_is_told_at_once_with_no_join(app: App, lang: str) -> None:
    text = en if lang == "en" else he
    family = app.new_family("Lior")
    invited = new_person("invited").email
    other = _signed_in(app)
    page = app.open(other, path=_invite(family, invited), lang=lang)

    expect(page.locator("#view-invite")).to_be_visible()
    expect(page.locator("#invite-title")).to_have_text(
        text("invite.joinTitle", baby=isolated("Lior"))
    )
    words = text(
        "invite.otherEmailRefused",
        to=isolated(invited),
        me=isolated(other.email),
        who=isolated(family.parent.name),
    )
    expect(page.locator("#invite-text")).to_have_text(words)
    expect(page.locator("#invite-accept")).to_be_hidden()
    decline = page.locator("#invite-decline")
    expect(decline).to_have_text(text("common.continue"))
    # The way to do what the words say (#522): the primary button, above Continue.
    switch = page.locator("#invite-switch")
    expect(switch).to_have_text(text("invite.switchAccount"))
    expect(switch).to_have_class("btn-primary")
    switch_box, decline_box = switch.bounding_box(), decline.bounding_box()
    assert switch_box and decline_box and switch_box["y"] < decline_box["y"]
    assert_fits(page, "#invite-text", f"invite refusal ({lang})")
    assert_fits(page, switch, f"invite refusal ({lang})")
    assert_fits(page, decline, f"invite refusal ({lang})")

    decline.click()  # back to the app; nobody joined
    expect(page.locator("#view-invite")).to_be_hidden()
    members = family.api.get(f"/api/babies/{family.baby_id}/members")
    assert [m["email"] for m in members["members"]] == [family.parent.email]
    assert [i["email"] for i in members["invitations"]] == [invited]  # still open


def test_the_servers_refusal_shows_the_same_words(app: App) -> None:
    """The app's copy of the email can lag behind Supabase's; the server decides. Here the
    app offers Join (the emails match on the phone) and the server answers 403 with the code."""
    family = app.new_family("Lior")
    person = app.auth.add(new_person("partner"))
    app.api(person).get("/api/me")
    page: Page = app.open(person, path=_invite(family, person.email))
    expect(page.locator("#invite-accept")).to_be_visible()
    expect(page.locator("#invite-switch")).to_be_hidden()  # not on the normal Join screen

    def refuse(route: Route) -> None:
        route.fulfill(
            status=403,
            json={"detail": "This invitation was sent to ...", "code": "invite_other_email"},
        )

    page.route("**/api/invitations/*/accept", refuse)
    page.click("#invite-accept")
    expect(page.locator("#invite-text")).to_have_text(
        en(
            "invite.otherEmailRefused",
            to=isolated(person.email),
            me=isolated(person.email),
            who=isolated(family.parent.name),
        )
    )
    expect(page.locator("#invite-accept")).to_be_hidden()
    expect(page.locator("#invite-switch")).to_be_visible()  # the way out, here too (#522)
    expect(page.locator("#invite-error")).to_have_text("")


# ---------------- Log out and switch account (#522) ----------------


def _sign_in(page: Page, person: Person) -> None:
    """Signs ``person`` in on the log-in tab of the log-in screen."""
    page.click("#tab-login")
    expect(page.locator("#login-form")).to_be_visible()
    page.fill("#login-form input[name=email]", person.email)
    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")


def _stored(page: Page, key: str) -> str | None:
    """The phone's localStorage value of ``key``, or None."""
    value: str | None = page.evaluate("(k) => localStorage.getItem(k)", key)
    return value


def _members(family: Family) -> list[str]:
    members = family.api.get(f"/api/babies/{family.baby_id}/members")
    return [m["email"] for m in members["members"]]


def test_switch_account_keeps_the_invitation_through_log_out_and_join_works(app: App) -> None:
    """B (the partner, signed in with another email) taps Log out and switch account: the
    log-in screen offers the invitation with the invited email filled in. Signing in with B's
    email again shows the refusal again; signing in with the invited email shows Join, and
    Join adds that person, all without opening the link again."""
    family = app.new_family("Lior")
    invited = app.auth.add(new_person("invited"))
    other = _signed_in(app)
    page = app.open(other, path=_invite(family, invited.email))
    token = _stored(page, "pendingInvite")
    assert token

    page.click("#invite-switch")  # nothing waiting: no question
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#logout-dialog")).to_be_hidden()
    expect(page.locator("#signup-error")).to_have_text("")  # not "Please log in again"
    expect(page.locator("#invite-banner")).to_be_visible()
    expect(page.locator("#login-form input[name=email]")).to_have_value(invited.email)
    expect(page.locator("#signup-form input[name=email]")).to_have_value(invited.email)
    assert _stored(page, "pendingInvite") == token

    # The wrong email again: the refusal again, and the button again (no server change).
    _sign_in(page, other)
    expect(page.locator("#view-invite")).to_be_visible()
    expect(page.locator("#invite-accept")).to_be_hidden()
    page.click("#invite-switch")
    expect(page.locator("#view-auth")).to_be_visible()

    _sign_in(page, invited)
    expect(page.locator("#view-invite")).to_be_visible()
    expect(page.locator("#invite-accept")).to_be_visible()
    expect(page.locator("#invite-switch")).to_be_hidden()
    page.click("#invite-accept")
    expect(page.locator("#toast")).to_have_text(en("invite.joined", baby=isolated("Lior")))
    assert sorted(_members(family)) == sorted([family.parent.email, invited.email])
    assert _stored(page, "pendingInvite") is None


def test_switch_account_with_a_waiting_tap_asks_first_and_works_offline(app: App) -> None:
    """B has a tap waiting on the phone: the button asks the Log out question. Cancel keeps B
    signed in on the refusal screen with everything kept; Log out anyway (offline) deletes B's
    tap and last baby, as any Log out, and keeps the invitation for when the phone is online."""
    family = app.new_family("Lior")
    invited = app.auth.add(new_person("invited"))
    other = _signed_in(app)
    other_id = app.api(other).get("/api/me")["id"]
    page = app.open(other, path=_invite(family, invited.email))
    token = _stored(page, "pendingInvite")
    at = (datetime.now(UTC) - timedelta(minutes=20)).isoformat(timespec="milliseconds")
    tap = {
        "id": "b-1",
        "userId": other_id,
        "babyId": "b",
        "isSleeping": False,
        "at": at,
        "atLimit": False,
        "sleepId": None,
        "queuedAt": at,
    }
    page.evaluate(
        "([q]) => { localStorage.setItem('tapQueue', q); localStorage.setItem('babyId', 'b'); }",
        [json.dumps([tap])],
    )

    sheet = page.locator("#logout-dialog")
    page.click("#invite-switch")
    expect(sheet).to_be_visible()
    expect(page.locator("#logout-waiting")).to_have_text(en("logout.waiting.one"))
    page.click("#logout-cancel")
    expect(sheet).to_be_hidden()
    expect(page.locator("#view-invite")).to_be_visible()  # still signed in, on the refusal
    expect(page.locator("#invite-switch")).to_be_visible()
    assert _stored(page, "pendingInvite") == token
    assert json.loads(_stored(page, "tapQueue") or "[]") == [tap]

    page.route("**/api/**", lambda route: route.abort())  # no signal from here on
    page.click("#invite-switch")
    expect(sheet).to_be_visible()
    page.click("#logout-anyway")
    expect(page.locator("#view-auth")).to_be_visible()
    assert _stored(page, "pendingInvite") == token, "the invitation stays"
    assert json.loads(_stored(page, "tapQueue") or "[]") == [], "B's waiting tap goes"
    assert _stored(page, "babyId") is None, "B's last baby goes"

    # Back online: the log-in screen offers the invitation; the invited email shows Join.
    page.unroute("**/api/**")
    page.reload()
    expect(page.locator("#invite-banner")).to_be_visible()
    _sign_in(page, invited)
    expect(page.locator("#invite-accept")).to_be_visible()


def test_continue_still_drops_the_invitation_and_nobody_joins(app: App) -> None:
    """Continue is unchanged by #522: it drops the opened invitation and leaves the screen.
    (Account → Log out still deleting it is pinned by test_logout_waiting_taps.py, #363.)"""
    family = app.new_family("Lior")
    other = _signed_in(app)
    page = app.open(other, path=_invite(family, new_person("invited").email))
    page.click("#invite-decline")  # Continue: "Add your baby" for a new account
    expect(page.locator("#view-invite")).to_be_hidden()
    assert _stored(page, "pendingInvite") is None  # Continue drops it, as before
    assert _members(family) == [family.parent.email]


def test_no_switch_button_on_a_cancelled_invitation(app: App) -> None:
    family = app.new_family("Lior")
    other = _signed_in(app)
    path = _invite(family, new_person("invited").email)
    [inv] = family.api.get(f"/api/babies/{family.baby_id}/members")["invitations"]
    url = f"/api/babies/{family.baby_id}/invitations/{inv['id']}"
    family.api.client.delete(url).raise_for_status()
    page = app.open(other, path=path)
    expect(page.locator("#invite-title")).to_have_text(en("invite.invalidTitle"))
    expect(page.locator("#invite-decline")).to_be_visible()
    expect(page.locator("#invite-switch")).to_be_hidden()
