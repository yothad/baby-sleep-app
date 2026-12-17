"""Inviting a partner and joining through the link, and what consultants see (#42).

The invitation flow is the one #9 broke (a JavaScript error on the join screen that only a
browser shows); the ``app`` fixture fails any test whose page throws one.

Since #318 the Family sheet lists the people, and its **Invite someone** button opens the
invite sheet (role, email, the consultant's end date, Cancel and Send invitation). The
invite flow end to end: a partner who signs up and joins, a consultant invited with an end
date, a pending invitation cancelled, and a partner who already has an account and logs in.
"""

import re
from datetime import date, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Page, Response, expect

from tests.e2e.harness import PASSWORD, App, Family, days_ago_at, en, isolated, new_person


def open_invite(page: Page, role: str = "parent") -> None:
    """From Today: More, Family, Invite someone, and the role's card (#318)."""
    page.click("#tab-more")
    page.click("#family-btn")
    expect(page.locator("#family-dialog")).to_be_visible()
    page.click("#invite-open")
    expect(page.locator("#invite-dialog")).to_be_visible()
    page.locator(f"#invite-role label:has(input[value={role}])").click()
    expect(page.locator(f"#invite-role input[value={role}]")).to_be_checked()


def _members(family: Family) -> dict[str, Any]:
    got: dict[str, Any] = family.api.get(f"/api/babies/{family.baby_id}/members")
    return got


def test_invite_a_partner_who_signs_up_and_joins(app: App) -> None:
    family = app.new_family("Lior")
    partner = new_person("partner")

    # The parent invites by email from the Family sheet. The test server has no Supabase
    # secret key, so no email goes out and the sheet offers the link to copy (#172).
    page = app.open(family.parent)
    open_invite(page)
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
    expect(other.locator("#today-baby")).to_have_text("Lior")

    members: list[dict[str, Any]] = _members(family)["members"]
    assert sorted((m["email"], m["role"]) for m in members) == sorted(
        [(family.parent.email, "parent"), (partner.email, "parent")]
    )


def test_invite_a_consultant_with_an_end_date(app: App) -> None:
    """(b) The consultant's card shows the date (8 weeks ahead by default); the result says the
    email couldn't be sent (no Supabase here) with Copy invite link, inside the invite sheet,
    and the invitation is pending with its role. Its seat taken, the consultant's card goes."""
    family = app.new_family("Maya")
    consultant = new_person("consultant", "consultant")
    page = app.open(family.parent)
    open_invite(page, "consultant")
    until = page.locator("#invite-form input[name=access_until]")
    expect(until).to_be_visible()
    expect(until).not_to_have_value("")
    end = (date.today() + timedelta(days=20)).isoformat()
    until.fill(end)
    page.fill("#invite-form input[name=email]", consultant.email)
    with page.expect_response(lambda r: r.url.endswith("/invitations") and r.ok) as sent:
        page.click("#invite-form button[type=submit]")
    assert sent.value.json()["role"] == "consultant"
    result = page.locator("#invite-dialog #invite-result")
    expect(result).to_contain_text(consultant.email)
    expect(result.locator("button[data-copy]")).to_have_text(en("family.copyLink"))

    # The one consultant seat is now taken: that card goes, the partner's stays.
    expect(page.locator("#invite-role label:has(input[value=consultant])")).to_be_hidden()
    expect(page.locator("#invite-role input[value=parent]")).to_be_checked()
    expect(page.locator("#invite-until-label")).to_be_hidden()

    [invitation] = _members(family)["invitations"]
    assert (invitation["email"], invitation["role"]) == (consultant.email, "consultant")
    # The Family sheet behind lists it as pending.
    page.click("#invite-close")
    expect(page.locator("#invite-dialog")).to_be_hidden()
    expect(page.locator("#pending-list")).to_contain_text(consultant.email)


def test_the_invite_card_opens_the_invite_sheet(app: App) -> None:
    """Today's invite card: Invite opens the invite sheet alone, the partner's card chosen;
    sending dismisses the card for this baby."""
    family = app.new_family()
    page = app.open(family.parent)
    expect(page.locator("#invite-card")).to_be_visible()
    page.click("#invite-card-btn")
    expect(page.locator("#invite-dialog")).to_be_visible()
    expect(page.locator("#family-dialog")).to_be_hidden()
    expect(page.locator("#invite-role input[value=parent]")).to_be_checked()
    page.fill("#invite-form input[name=email]", new_person("partner").email)
    page.click("#invite-form button[type=submit]")
    expect(page.locator("#invite-result button[data-copy]")).to_be_visible()
    page.click("#invite-cancel")  # now reads Close
    expect(page.locator("#invite-dialog")).to_be_hidden()
    expect(page.locator("#invite-card")).to_be_hidden()


def test_an_error_from_sending_shows_in_the_invite_sheet(app: App) -> None:
    """Inviting your own address is refused: the reason is under the form in the invite
    sheet, not in the Family sheet behind it."""
    family = app.new_family()
    page = app.open(family.parent)
    open_invite(page)
    page.fill("#invite-form input[name=email]", family.parent.email)
    page.click("#invite-form button[type=submit]")
    expect(page.locator("#invite-send-error")).not_to_be_empty()
    expect(page.locator("#family-error")).to_be_empty()
    expect(page.locator("#invite-result")).to_be_hidden()


def test_cancel_a_pending_invitation(app: App) -> None:
    """(c) A parent cancels a pending invitation: its row goes, and so does the invitation."""
    family = app.new_family()
    grandma = new_person("grandma")
    family.api.post(
        f"/api/babies/{family.baby_id}/invitations", json={"email": grandma.email, "role": "parent"}
    )
    page = app.open(family.parent)
    page.click("#tab-more")
    page.click("#family-btn")
    row = page.locator("#pending-list li", has_text=grandma.email)
    expect(row).to_be_visible()
    with page.expect_response(lambda r: "/invitations/" in r.url and r.ok):
        row.locator("[data-act=revoke]").click()
    expect(row).to_have_count(0)
    expect(page.locator("#pending-wrap")).to_be_hidden()
    assert _members(family)["invitations"] == []


def test_a_partner_with_an_account_logs_in_and_joins(app: App) -> None:
    """(d) The partner already has an account: they open the link, log in (not sign up), tap
    Join, land on the baby's Today and are listed as a parent."""
    family = app.new_family("Omer")
    partner = app.auth.add(new_person("partner"))
    app.api(partner).get("/api/me")  # their account exists before the invitation
    page = app.open(family.parent)
    open_invite(page)
    page.fill("#invite-form input[name=email]", partner.email)
    with page.expect_response(lambda r: r.url.endswith("/invitations") and r.ok) as sent:
        page.click("#invite-form button[type=submit]")
    link = sent.value.json()["link"]

    other = app.open(path=link.removeprefix(app.base_url))
    expect(other.locator("#invite-banner")).to_contain_text("Omer")
    other.click("#tab-login")
    expect(other.locator("#login-form input[name=email]")).to_have_value(partner.email)
    other.fill("#login-form input[name=password]", PASSWORD)
    other.click("#login-form button[type=submit]")
    expect(other.locator("#view-invite")).to_be_visible()
    other.click("#invite-accept")
    expect(other.locator("#view-main")).to_be_visible()
    expect(other.locator("#today-baby")).to_have_text("Omer")

    members = _members(family)["members"]
    assert (partner.email, "parent") in [(m["email"], m["role"]) for m in members]


def test_a_failed_members_load_hides_invite_someone(app: App) -> None:
    """Invite someone is hidden before the members load: if it fails, the sheet shows the
    error and never the state of the family it showed before (review on #348)."""
    family = app.new_family()
    page = app.open(family.parent)
    page.click("#tab-more")
    page.click("#family-btn")
    expect(page.locator("#invite-open")).to_be_visible()
    page.click("#family-close")
    page.route(
        re.compile(r".*/api/babies/[^/]+/members$"),
        lambda route: route.fulfill(
            status=500, content_type="application/json", body='{"detail": "Server error"}'
        ),
    )
    page.click("#family-btn")
    expect(page.locator("#family-error")).not_to_be_empty()
    expect(page.locator("#invite-open")).to_be_hidden()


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


def test_a_consultant_adds_a_family_with_two_parents(app: App) -> None:
    """Add a family end to end (#319): the consultant lands on My families with the new row,
    "Access until {date} · 56 days left" (8 weeks ahead by default), and the baby has two
    pending parent invitations. A parent who joins can log; the consultant still can't (403):
    the restyle left write access alone."""
    consultant = app.auth.add(new_person("consultant", "consultant"))
    parent = app.auth.add(new_person("parent"))
    partner = new_person("partner")
    # The phone's clock at noon: the default end date (8 weeks) and the days left are counted
    # on the same day, even if the test runs over midnight.
    page = app.open(consultant, clock=True)
    page.clock.set_system_time(days_ago_at(0, 12))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.locator("#view-clients")).to_be_visible()
    links: dict[str, str] = {}  # each invitation's link, by email (the POST's answer)

    def keep_link(r: Response) -> None:
        if r.request.method == "POST" and r.url.endswith("/invitations") and r.ok:
            body = r.json()
            links[body["email"]] = body["link"]

    page.on("response", keep_link)
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    page.fill("#add-family-form [name=name]", "Added Baby")
    page.fill("#add-family-form [name=parent1]", parent.email)
    page.fill("#add-family-form [name=parent2]", partner.email)
    page.click("#add-family-form button[type=submit]")

    expect(page.locator("#view-clients")).to_be_visible()
    row = page.locator("#client-list .client", has_text="Added Baby")
    expect(row).to_have_count(1)
    expect(row.locator(".sub")).to_contain_text(en("family.daysLeft", n=56))
    expect(row.locator(".sub")).to_contain_text(en("clients.accessUntil", date="").strip())
    baby_id = row.get_attribute("data-id")
    assert baby_id

    consultant_api = app.api(consultant)
    members = consultant_api.get(f"/api/babies/{baby_id}/members")
    pending = sorted((i["email"], i["role"]) for i in members["invitations"])
    assert pending == sorted([(parent.email, "parent"), (partner.email, "parent")]), pending

    # The parent joins through their link and logs; the consultant still may not write.
    assert sorted(links) == sorted([parent.email, partner.email]), links
    [token] = parse_qs(urlparse(links[parent.email]).query)["invite"]
    parent_api = app.api(parent)
    parent_api.get("/api/me")  # the first call creates the account
    parent_api.post(f"/api/invitations/{token}/accept")
    parent_api.post(f"/api/babies/{baby_id}/sleep/start")
    r = consultant_api.client.post(f"/api/babies/{baby_id}/sleep/start")
    assert r.status_code == 403, r.text
