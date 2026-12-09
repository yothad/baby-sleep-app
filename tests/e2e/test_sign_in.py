"""Signing in and signing up through the real screens, with the fake Supabase (#42)."""

from playwright.sync_api import expect

from tests.e2e.harness import PASSWORD, Api, App, en, new_person


def test_log_in_wrong_then_right_password(app: App) -> None:
    family = app.new_family("Maya")
    page = app.open()  # signed out
    expect(page.locator("#view-auth")).to_be_visible()

    page.fill("#login-form input[name=email]", family.parent.email)
    page.fill("#login-form input[name=password]", "not-the-password")
    page.click("#login-form button[type=submit]")
    expect(page.locator("#login-error")).to_have_text(en("auth.err.wrongCredentials"))

    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#baby-select option:checked")).to_have_text("Maya")


def test_sign_up_add_baby_then_log_out(app: App) -> None:
    person = new_person("signup")
    page = app.open()
    page.click("#tab-signup")
    page.fill("#signup-form input[name=display_name]", person.name)
    page.fill("#signup-form input[name=email]", person.email)
    page.fill("#signup-form input[name=password]", PASSWORD)
    page.click("#signup-form button[type=submit]")

    expect(page.locator("#view-add-baby")).to_be_visible()
    page.fill("#add-baby-form input[name=name]", "Noa")
    page.click("#add-baby-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#baby-select option:checked")).to_have_text("Noa")

    # The account and the baby really are on the server, under the name typed at sign-up.
    signed_up = app.auth.people[person.email]
    me = Api(app.base_url, signed_up).get("/api/me")
    assert me["display_name"] == person.name
    assert [(b["name"], b["role"]) for b in me["babies"]] == [("Noa", "parent")]

    # Log out (Account sheet): back to the log-in screen, and a reload stays signed out.
    page.locator("#view-main .account-open").click()
    page.click("#logout-btn")
    expect(page.locator("#view-auth")).to_be_visible()
    page.reload()
    expect(page.locator("#view-auth")).to_be_visible()
