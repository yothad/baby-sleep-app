"""An invitation opened while signed in with another email than the invited one (#478).

Only the invited email may join (Yotam's option (b)). The invitation screen says so at once,
in the app's language: the invited address, the one signed in, and what to do. There is no
Join button, and Continue leaves the screen. If the app's copy of the email is out of date
and Join is offered anyway, the server's refusal (403, ``invite_other_email``) shows the same
words. At 360 px in English and Hebrew the words fit and nothing scrolls sideways. Synthetic
accounts only.
"""

from urllib.parse import parse_qs, urlparse

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, Family, Person, assert_fits, en, he, isolated, new_person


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
    assert_fits(page, "#invite-text", f"invite refusal ({lang})")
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
    expect(page.locator("#invite-error")).to_have_text("")
