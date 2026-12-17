"""Inviting a partner and joining through the link, and what consultants see (#42).

The invitation flow is the one #9 broke (a JavaScript error on the join screen that only a
browser shows); the ``app`` fixture fails any test whose page throws one.
"""

from typing import Any

from playwright.sync_api import expect

from tests.e2e.harness import PASSWORD, App, en, isolated, new_person


def test_invite_a_partner_who_signs_up_and_joins(app: App) -> None:
    family = app.new_family("Lior")
    partner = new_person("partner")

    # The parent invites by email from the Family sheet. The test server has no Supabase
    # secret key, so no email goes out and the sheet offers the link to copy (#172).
    page = app.open(family.parent)
    page.click("#log-btn")
    page.click("#family-btn")
    expect(page.locator("#invite-form")).to_be_visible()
    page.fill("#invite-form input[name=email]", partner.email)
    with page.expect_response(lambda r: r.url.endswith("/invitations") and r.ok) as sent:
        page.click("#invite-form button[type=submit]")
    link = sent.value.json()["link"]
    expect(page.locator("#invite-result")).to_contain_text(partner.email)
    expect(page.locator("#invite-result button[data-copy]")).to_have_text(en("family.copyLink"))

    # The partner opens the link on their own phone, not signed in: the sign-up form is
    # ready, with the invitation explained and their address filled in.
    other = app.open(path=link.removeprefix(app.base_url))
    expect(other.locator("#invite-banner")).to_be_visible()
    expect(other.locator("#invite-banner")).to_contain_text("Lior")
    expect(other.locator("#signup-form")).to_be_visible()
    expect(other.locator("#signup-form input[name=email]")).to_have_value(partner.email)
    other.fill("#signup-form input[name=display_name]", partner.name)
    other.fill("#signup-form input[name=password]", PASSWORD)
    other.click("#signup-form button[type=submit]")

    expect(other.locator("#view-invite")).to_be_visible()
    expect(other.locator("#invite-title")).to_have_text(
        en("invite.joinTitle", baby=isolated("Lior"))
    )
    other.click("#invite-accept")
    expect(other.locator("#view-main")).to_be_visible()
    expect(other.locator("#baby-select option:checked")).to_have_text("Lior")

    members: list[dict[str, Any]] = family.api.get(f"/api/babies/{family.baby_id}/members")[
        "members"
    ]
    assert sorted((m["email"], m["role"]) for m in members) == sorted(
        [(family.parent.email, "parent"), (partner.email, "parent")]
    )


def test_active_consultant_reads_the_log(app: App, qa_seed: dict[str, Any]) -> None:
    page = app.open(app.auth.people["qa.consultant@example.com"])
    expect(page.locator("#view-clients")).to_be_visible()
    client = page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]')
    expect(client).to_contain_text("Full Baby")
    client.click()
    expect(page.locator("#view-main")).to_be_visible()  # a read-only Today (#309)
    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    expect(page.locator("#log-list .entry").first).to_be_visible()
    # A consultant only reads: no Add, no Edit (DEVELOPMENT.md, consultants never write).
    page.locator("#log-list .entry").first.click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    expect(page.locator("#sleep-edit")).to_be_hidden()


def test_consultant_whose_access_ended_sees_no_log(app: App, qa_seed: dict[str, Any]) -> None:
    ended = app.auth.people["qa.consultant.ended@example.com"]
    # The server itself refuses (not only the screen hiding it): 404, as for a stranger.
    r = app.api(ended).client.get(f"/api/babies/{qa_seed['babies']['full']}/sleep")
    assert r.status_code == 404, r.text
    page = app.open(ended)
    client = page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]')
    expect(client.locator(".ended")).to_contain_text(en("clients.accessEnded"))
    client.click()
    # Only their own access is shown, to ask for more time: no log, no members.
    expect(page.locator("#family-dialog")).to_be_visible()
    expect(page.locator("#member-list [data-act=extend-self]")).to_be_visible()
    expect(page.locator("#view-log")).to_be_hidden()
