"""The "Quiet night" day look in the browser (#308, slice 1 of PRD 0002).

By day the page is black with violet actions, and every button, chip, link used as a button
and select is at least 44 px tall (a thumb, one-handed, at night), in English and in Hebrew,
on a 360 px and a 320 px phone, without making any screen wider than the phone.

Each screen is opened the way a parent opens it and every control on it is measured. The
one exception is a link inside a sentence ("Not sent · Try again" in a chat message), as in
the PRD. Synthetic family only.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, days_ago_at, new_person, show_log_day

DAY_BG = "rgb(11, 10, 15)"  # --bg by day: #0b0a0f
VIOLET = "rgb(169, 153, 238)"  # --accent by day: #a999ee
MIN_TAP = 44

# The controls on screen that are shorter than 44 px: [what, height]. A control inside a
# sheet that is closed, or on a hidden screen, isn't on screen and isn't measured.
SHORT_CONTROLS_JS = """(min) => {
  const out = [];
  const controls = "button, select, a.btn-primary, .segmented span";
  for (const el of document.querySelectorAll(controls)) {
    if (!el.checkVisibility() || el.matches(".chat-retry")) continue;
    const h = el.getBoundingClientRect().height;
    if (h < min - 0.01) out.push([el.tagName + "#" + el.id + "." + el.className, h]);
  }
  return out;
}"""


def _check(page: Page, where: str) -> None:
    """Every control on screen is finger-sized and the page is no wider than the phone."""
    assert page.evaluate(SHORT_CONTROLS_JS, MIN_TAP) == [], where
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth"), where


def test_the_day_look_is_black_and_violet(app: App) -> None:
    """At noon: the black background, the phone's own bar the same, violet for actions."""
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(5, 19, 30), days_ago_at(4, 6))
    page = app.open(family.parent, clock=True)
    page.clock.set_system_time(days_ago_at(0, 12))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")
    expect(page.locator("body")).to_have_css("background-color", DAY_BG)
    expect(page.locator('meta[name="theme-color"]')).to_have_attribute("content", "#0b0a0f")
    page.click("#log-btn")
    show_log_day(page, days_ago_at(5, 19, 30))  # the night's sleep day (#312)
    expect(page.locator("#view-log .entry .dur").first).to_have_css("color", VIOLET)


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_every_control_is_finger_sized(app: App, lang: str, width: int) -> None:
    """The main screen, its sheets, the log, one sleep with a comment, the delete question,
    Notes, family (with a pending invitation, #318), Change date, the invite sheet for a
    consultant, trends, the weekly summary, add several, the chat, Account, "Fix start
    time" of a running sleep (#314), Add a baby and Upload sleeps (their Back, #320)."""
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(5, 19, 30), days_ago_at(4, 6))
    family.api.add_sleep(family.baby_id, days_ago_at(4, 9), days_ago_at(4, 10))
    page = app.open(family.parent, width=width, lang=lang)
    expect(page.locator("#earlier-btn")).not_to_have_class("pending")
    _check(page, "main")

    page.click("#earlier-btn")
    expect(page.locator("#when-dialog")).to_be_visible()
    _check(page, "fell asleep earlier")
    page.click("#when-cancel")

    page.click("#manual-btn")
    expect(page.locator("#manual-dialog")).to_be_visible()
    _check(page, "add a sleep")
    page.click("#manual-several")
    expect(page.locator("#view-bulk")).to_be_visible()
    page.click("#bulk-add")
    _check(page, "add several")
    page.click("#bulk-back")

    page.click("#chat-btn")
    expect(page.locator("#view-chat")).to_be_visible()
    _check(page, "chat")
    page.click("#tab-today")

    page.click("#tab-more")  # More, then Account from it (#310)
    expect(page.locator("#view-more")).to_be_visible()
    _check(page, "more")
    page.click("#more-account")
    expect(page.locator("#account-dialog")).to_be_visible()
    _check(page, "account")
    page.click("#account-close")

    page.click("#log-btn")
    show_log_day(page, days_ago_at(4, 9))  # the nap's day under the week's bars (#312)
    expect(page.locator("#view-log .entry").first).to_be_visible()
    _check(page, "log")

    page.locator("#view-log .entry").first.click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    page.fill("#sleep-comment-form textarea", "Slept well.")
    page.click("#sleep-comment-form button[type=submit]")
    expect(page.locator("#sleep-comments .bubble .del")).to_be_visible()
    _check(page, "one sleep, with my comment")
    page.click("#sleep-edit")  # Edit, then Delete: the delete question (#314)
    page.click("#manual-delete")
    expect(page.locator("#delete-confirm")).to_be_enabled()
    _check(page, "delete a sleep")
    page.click("#delete-cancel")
    page.click("#manual-cancel")

    page.click("#tab-more")
    page.click("#more-notes")
    expect(page.locator("#notes-dialog")).to_be_visible()
    _check(page, "notes")
    page.click("#notes-close")

    # The people sheets (#318): the invite sheet for a consultant, then (with a consultant
    # and a pending invitation, which take the last seats) the rows and Change date.
    page.click("#tab-more")
    page.click("#family-btn")
    page.click("#invite-open")
    expect(page.locator("#invite-dialog")).to_be_visible()
    page.locator("#invite-role label:has(input[value=consultant])").click()
    expect(page.locator("#invite-until-label")).to_be_visible()
    _check(page, "invite a consultant")
    page.click("#invite-cancel")
    page.click("#family-close")
    app.add_consultant(family)
    family.api.post(
        f"/api/babies/{family.baby_id}/invitations",
        json={"email": new_person("partner").email, "role": "parent"},
    )
    page.click("#family-btn")
    expect(page.locator("#pending-list [data-act=revoke]")).to_be_visible()
    _check(page, "family, with a pending invitation")
    page.click("#member-list [data-act=until]")
    expect(page.locator("#until-dialog")).to_be_visible()
    _check(page, "change date")
    page.click("#until-cancel")
    page.click("#family-close")

    page.click("#trends-btn")
    expect(page.locator("#trends-note")).not_to_be_empty()
    _check(page, "trends")
    page.click("#tab-more")

    page.click("#weekly-btn")
    expect(page.locator("#view-summary")).to_be_visible()
    expect(page.locator("#weekly-email")).to_be_visible()
    _check(page, "weekly summary")

    family.api.post(f"/api/babies/{family.baby_id}/sleep/start")
    page.click("#weekly-back")
    page.click("#tab-today")
    page.click("#fix-start-btn")
    expect(page.locator("#when-dialog")).to_be_visible()
    _check(page, "fix start time")
    page.click("#when-cancel")

    # Back as a line arrow and the word (#320), on Add a baby and on Upload sleeps. The cards'
    # drawn ✕ (44 x 44 px) are measured in test_icons_layout.py, where the cards are shown.
    page.click("#tab-more")
    page.click("#more-add-baby")
    expect(page.locator("#add-baby-back")).to_be_visible()
    _check(page, "add a baby")
    page.click("#add-baby-back")
    page.click("#log-btn")
    page.set_input_files(
        "#import-file", {"name": "sleeps.csv", "mimeType": "text/csv", "buffer": b"start,end\n"}
    )
    expect(page.locator("#import-back")).to_be_visible()
    _check(page, "upload sleeps")


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_the_consultants_controls_are_finger_sized(app: App, lang: str, width: int) -> None:
    """A consultant (#319): My families (the rows, Account, Add a family), Add a family (✕,
    the fields' neighbours, the submit), the result banner (Copy invite link, Dismiss), and
    "Families" link on Today."""
    family = app.new_family()
    consultant = app.add_consultant(family)
    page = app.open(consultant, width=width, lang=lang)
    expect(page.locator("#client-list .client")).to_have_count(1)
    _check(page, "my families")
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    _check(page, "add a family")
    page.fill("#add-family-form [name=name]", "Second Baby")
    page.fill("#add-family-form [name=parent1]", new_person("parent").email)
    page.click("#add-family-form button[type=submit]")
    expect(page.locator("#add-family-result [data-act=dismiss]")).to_be_visible()
    expect(page.locator("#add-family-result button[data-copy]")).to_have_count(1)
    _check(page, "my families, with the result")
    page.click("#add-family-result [data-act=dismiss]")
    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    expect(page.locator("#view-main .families-open")).to_be_visible()
    _check(page, "today, a consultant")


@pytest.mark.parametrize("lang", ["en", "he"])
def test_sign_in_controls_are_finger_sized(app: App, lang: str) -> None:
    """Signed out: log in, forgot password, and sign up with its parent / consultant chips."""
    page = app.open(lang=lang)
    expect(page.locator("#view-auth")).to_be_visible()
    _check(page, "log in")
    page.click("#forgot-btn")
    _check(page, "forgot password")
    page.click("#forgot-back")
    page.click("#tab-signup")
    expect(page.locator("#signup-type")).to_be_visible()
    _check(page, "sign up")
