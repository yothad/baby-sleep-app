"""The "Email not updated" notice (#13, #289), with the fake sign-in.

A parent changes their email in Supabase to one another account here already has. The
server keeps the old email on our row (for invitations and the weekly summary) and says so
in /api/me (``email_not_updated``); the app tells the parent once per session, in a sheet
with both addresses.
"""

from dataclasses import replace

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
    expect(page.locator("#email-clash-text bdi")).to_have_count(2)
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
