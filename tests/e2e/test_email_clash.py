"""The "Email not updated" notice (#13, #289), with the fake sign-in.

A parent changes their email in Supabase to one another account here already has. The
server keeps the old email on our row (the one their family and consultant see) and says
so in /api/me (``email_not_updated``); the app tells the parent once per session, in a sheet
with both addresses.

Also the 409 for a new Supabase account whose email is on a row linked to another one: the
app shows its own words for the 409's ``code`` under the log-in form, or under the
sign-up form when an invite link opened the app (QA on #289).
"""

import uuid
from dataclasses import replace
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect

from tests.e2e.harness import App, Family, Person, en, he, new_person


def _clash(app: App) -> tuple[Family, Person]:
    """A family whose parent then changed their Supabase email to another account's one.
    Returns the family and the parent as they sign in now (same Supabase id, new email)."""
    family = app.new_family("Maya")
    other = app.auth.add(new_person("other"))
    app.api(other).get("/api/me")  # the other account, already here with that email
    changed = app.auth.add(replace(family.parent, email=other.email))
    return family, changed


def test_parent_is_told_once_when_their_new_email_clashed(app: App) -> None:
    family, changed = _clash(app)
    page = app.open(changed)

    sheet = page.locator("#email-clash-dialog")
    expect(sheet).to_be_visible()
    expect(sheet.locator("h3")).to_have_text(en("account.emailNotUpdated.title"))
    text = en("account.emailNotUpdated", new=changed.email, old=family.parent.email)
    expect(page.locator("#email-clash-text")).to_have_text(text)
    # The addresses keep their left-to-right order, also inside Hebrew (checked below).
    # (The new one twice: "couldn't be changed to {new}" and "you sign in with {new}".)
    expect(page.locator("#email-clash-text bdi")).to_have_count(3)
    ok = page.locator("#email-clash-ok")
    box = ok.bounding_box()
    assert box is not None and box["height"] >= 44  # a finger-sized tap target

    ok.click()
    expect(sheet).to_be_hidden()
    expect(page.locator("#view-main")).to_be_visible()
    page.reload()  # the same session: not again
    page.wait_for_selector("#view-loading", state="hidden")
    expect(page.locator("#view-main")).to_be_visible()
    expect(sheet).to_be_hidden()


def test_email_clash_notice_in_hebrew(app: App) -> None:
    family, changed = _clash(app)
    page = app.open(changed, lang="he")

    expect(page.locator("#email-clash-dialog")).to_be_visible()
    text = he("account.emailNotUpdated", new=changed.email, old=family.parent.email)
    expect(page.locator("#email-clash-text")).to_have_text(text)
    expect(page.locator("#email-clash-ok")).to_have_text(he("account.emailNotUpdated.ok"))
    # Nothing wider than the 360 px screen.
    assert page.evaluate("document.documentElement.scrollWidth") <= 360


def test_no_notice_without_a_clash(app: App) -> None:
    family = app.new_family("Maya")
    page = app.open(family.parent)
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#email-clash-dialog")).to_be_hidden()


def _new_login_for_a_linked_email(app: App) -> Person:
    """A new Supabase account (a new id) with the email of a parent already linked here,
    for example a sign-up after that parent's Supabase login was deleted."""
    family = app.new_family("Maya")
    return app.auth.add(replace(family.parent, auth_id=uuid.uuid4()))


def _invite_link_path(app: App) -> str:
    """The path of a pending invitation link (from another family, to a new email)."""
    inviter = app.new_family("Noa")
    body = {"email": new_person("invited").email, "role": "parent"}
    invite = inviter.api.post(f"/api/babies/{inviter.baby_id}/invitations", json=body)
    [token] = parse_qs(urlparse(invite["link"]).query)["invite"]
    return f"/?invite={token}"


def _check_refused_login(app: App, lang: str, words: str, *, invite: bool = False) -> None:
    """The refused login's words stay on the screen. With a pending invite link the sign-up
    tab is shown (QA S3 on #289), so the words go under that form instead."""
    person = _new_login_for_a_linked_email(app)
    path = _invite_link_path(app) if invite else "/"
    page = app.open(person, lang=lang, path=path, clock=True)
    expect(page.locator("#view-auth")).to_be_visible()
    if invite:
        expect(page.locator("#invite-banner")).to_be_visible()
        expect(page.locator("#signup-form")).to_be_visible()
    notice = page.locator("#signup-error" if invite else "#login-error")
    expect(notice).to_be_visible()
    expect(notice).to_have_text(words)
    # Longer than a toast lasts (3.2 s), on the page's fake clock: every timer the page set
    # meanwhile fires, and the words stay.
    page.clock.run_for(4000)
    expect(notice).to_have_text(words)
    assert page.evaluate("document.documentElement.scrollWidth") <= 360


def test_new_login_for_a_linked_email_is_told_why(app: App) -> None:
    _check_refused_login(app, "en", en("auth.err.emailLinkedElsewhere"))


def test_new_login_for_a_linked_email_is_told_why_in_hebrew(app: App) -> None:
    _check_refused_login(app, "he", he("auth.err.emailLinkedElsewhere"))


def test_new_login_for_a_linked_email_with_an_invite_link(app: App) -> None:
    _check_refused_login(app, "en", en("auth.err.emailLinkedElsewhere"), invite=True)


def test_new_login_for_a_linked_email_with_an_invite_link_in_hebrew(app: App) -> None:
    _check_refused_login(app, "he", he("auth.err.emailLinkedElsewhere"), invite=True)
