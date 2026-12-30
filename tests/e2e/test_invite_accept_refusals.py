"""A refused Join on the invitation screen, in the app's words (#555).

Before: tapping Join after the invitation was cancelled showed the server's English
"This invitation is revoked", in Hebrew too, and Join stayed, failing again on every tap.
Now each refusal of the accept carries a fixed code (``test_invite_accept_refusal_codes.py``)
and the screen picks its words by the code:

* cancelled, expired or used meanwhile (410): the same screen as opening the link now would
  show ("no longer valid" / "already used"), no Join, Continue only;
* the family filled up meanwhile, or another accept saved at the same moment (409): the app's
  own words under the buttons, and Join stays;
* no code, or one this app doesn't know: the server's text, so the error is never blank.

At 360 px in English and Hebrew the words fit and nothing scrolls sideways. Synthetic
accounts only.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, Family, Person, assert_fits, en, he, isolated, new_person

ACCEPT_URL = "**/api/invitations/*/accept"


def _invite(family: Family, person: Person, role: str = "parent") -> str:
    """The path of a new invitation for ``person`` as ``role`` (made through the API)."""
    body: dict[str, Any] = {"email": person.email, "role": role}
    if role == "consultant":
        body["access_until"] = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    link = family.api.post(f"/api/babies/{family.baby_id}/invitations", json=body)["link"]
    [token] = parse_qs(urlparse(link).query)["invite"]
    return f"/?invite={token}"


def _on_join_screen(app: App, family: Family, role: str = "parent", lang: str = "en") -> Page:
    """A new person, signed in with the invited email, on the Join screen."""
    account_type = "consultant" if role == "consultant" else "parent"
    person = app.auth.add(new_person("invited", account_type))
    app.api(person).get("/api/me")
    page = app.open(person, path=_invite(family, person, role), lang=lang)
    expect(page.locator("#invite-accept")).to_be_visible()
    return page


def _members(family: Family) -> list[str]:
    members = family.api.get(f"/api/babies/{family.baby_id}/members")
    return [m["email"] for m in members["members"]]


def _cancel(family: Family) -> None:
    """The parent cancels the pending invitation (Family, Cancel), through the API."""
    [inv] = family.api.get(f"/api/babies/{family.baby_id}/members")["invitations"]
    url = f"/api/babies/{family.baby_id}/invitations/{inv['id']}"
    family.api.client.delete(url).raise_for_status()


def _answer(page: Page, status: int, body: dict[str, Any]) -> None:
    """Every Join tap from here on gets ``status`` / ``body`` instead of the server's answer."""

    def refuse(route: Route) -> None:
        route.fulfill(status=status, json=body)

    page.route(ACCEPT_URL, refuse)


def _assert_dead_screen(page: Page, text: Any, kind: str, lang: str) -> None:
    """The screen ``showInvite`` shows for a dead link: ``kind`` "invalid" or "used"."""
    expect(page.locator("#invite-title")).to_have_text(text(f"invite.{kind}Title"))
    expect(page.locator("#invite-text")).to_have_text(text(f"invite.{kind}Text"))
    expect(page.locator("#invite-accept")).to_be_hidden()
    expect(page.locator("#invite-switch")).to_be_hidden()
    expect(page.locator("#invite-decline")).to_have_text(text("common.continue"))
    expect(page.locator("#invite-error")).to_have_text("")
    assert "revoked" not in (page.locator("body").inner_text() or "").lower()
    for el in ("#invite-title", "#invite-text", "#invite-decline"):
        assert_fits(page, el, f"dead invitation after Join ({lang})")


@pytest.mark.parametrize(
    ("lang", "role"), [("en", "parent"), ("he", "parent"), ("en", "consultant")]
)
def test_join_after_the_parent_cancelled(app: App, lang: str, role: str) -> None:
    """The bug as found: the invitee is on the Join screen, the parent cancels, Join."""
    text = en if lang == "en" else he
    family = app.new_family("Lior")
    page = _on_join_screen(app, family, role, lang)
    _cancel(family)

    page.click("#invite-accept")
    _assert_dead_screen(page, text, "invalid", lang)

    page.click("#invite-decline")  # Continue
    expect(page.locator("#view-invite")).to_be_hidden()
    assert page.evaluate("() => localStorage.getItem('pendingInvite')") is None
    assert _members(family) == [family.parent.email]  # nobody joined


@pytest.mark.parametrize(
    ("code", "kind"),
    [("invite_accepted", "used"), ("invite_expired", "invalid"), ("invite_revoked", "invalid")],
)
def test_a_dead_invitation_shows_the_dead_link_screen(app: App, code: str, kind: str) -> None:
    family = app.new_family("Lior")
    page = _on_join_screen(app, family)
    _answer(page, 410, {"detail": f"This invitation is {code}", "code": code})
    page.click("#invite-accept")
    _assert_dead_screen(page, en, kind, "en")


@pytest.mark.parametrize("lang", ["en", "he"])
def test_family_already_complete(app: App, lang: str) -> None:
    text = en if lang == "en" else he
    family = app.new_family("Lior")
    page = _on_join_screen(app, family, lang=lang)
    _answer(page, 409, {"detail": "This family is already complete", "code": "invite_family_full"})
    page.click("#invite-accept")
    error = page.locator("#invite-error")
    expect(error).to_have_text(text("invite.familyFull", who=isolated(family.parent.name)))
    expect(page.locator("#invite-accept")).to_be_visible()  # the invitation is still pending
    assert_fits(page, error, f"family complete ({lang})")
    assert_fits(page, "#invite-accept", f"family complete ({lang})")


@pytest.mark.parametrize("lang", ["en", "he"])
def test_saved_at_the_same_moment_then_try_again_joins(app: App, lang: str) -> None:
    text = en if lang == "en" else he
    family = app.new_family("Lior")
    page = _on_join_screen(app, family, lang=lang)
    body = {
        "detail": "Could not accept this invitation, please try again",
        "code": "invite_accept_retry",
    }
    _answer(page, 409, body)
    page.click("#invite-accept")
    error = page.locator("#invite-error")
    expect(error).to_have_text(text("invite.acceptRetry"))
    join = page.locator("#invite-accept")
    expect(join).to_be_visible()
    expect(join).to_be_enabled()
    assert_fits(page, error, f"try again ({lang})")

    page.unroute(ACCEPT_URL)  # the second tap reaches the server
    join.click()
    expect(page.locator("#toast")).to_have_text(text("invite.joined", baby=isolated("Lior")))
    assert len(_members(family)) == 2


@pytest.mark.parametrize(
    "body",
    [
        {"detail": "Some new refusal"},
        {"detail": "Some new refusal", "code": "invite_something_new"},
    ],
)
def test_no_code_or_an_unknown_one_shows_the_servers_text(app: App, body: dict[str, Any]) -> None:
    family = app.new_family("Lior")
    page = _on_join_screen(app, family)
    _answer(page, 409, body)
    page.click("#invite-accept")
    expect(page.locator("#invite-error")).to_have_text("Some new refusal")
    expect(page.locator("#invite-accept")).to_be_visible()


@pytest.mark.parametrize("lang", ["en", "he"])
def test_join_with_no_connection_is_unchanged(app: App, lang: str) -> None:
    """No answer at all: the app's own "can't connect" words, Join stays, the link is kept."""
    text = en if lang == "en" else he
    family = app.new_family("Lior")
    page = _on_join_screen(app, family, lang=lang)
    token = page.evaluate("() => localStorage.getItem('pendingInvite')")
    page.route(ACCEPT_URL, lambda route: route.abort())
    page.click("#invite-accept")
    expect(page.locator("#invite-error")).to_have_text(text("common.err.network"))
    expect(page.locator("#invite-accept")).to_be_visible()
    assert page.evaluate("() => localStorage.getItem('pendingInvite')") == token
    assert _members(family) == [family.parent.email]
