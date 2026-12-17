"""The people sheets fit a small phone (#318, slice 11 of the "Quiet night" redesign).

At 320 and 360 px, in English and Hebrew, every button of the Family, Invite, Change date and
Account sheets lies wholly inside the screen and inside its sheet, with its label not cut,
and nothing scrolls sideways. Checking the page's scrollWidth alone isn't enough: in Hebrew
an overflow goes off the left edge. An inline Save and a round Send overflowed twice this
cycle (QA on #341, #347), so the buttons are checked one by one, including Remove and Leave
after the first tap, when they read "Tap to confirm".

The Family rows are the QA Full family (two parents, an active and an ended consultant). The
seat limits (two parents, one consultant) leave it no room for an invitation, so the pending
row and the invite sheet use a new family with one parent. Synthetic data only.
"""

from datetime import date, timedelta
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, assert_fits, days_ago_at, new_person

WIDTHS = [320, 360]
LANGS = ["en", "he"]


def _open_family(page: Page) -> None:
    # The QA family's log may raise a question at start (#30, "Did you forget…?"): not this
    # test's subject, so "Not now" (as in test_today.py).
    page.wait_for_load_state("networkidle")
    if page.locator("#prompt-dialog").is_visible():
        page.click("#prompt-later")
        expect(page.locator("#prompt-dialog")).to_be_hidden()
    page.click("#tab-more")
    page.click("#family-btn")
    expect(page.locator("#family-dialog")).to_be_visible()
    expect(page.locator("#member-list .person").first).to_be_visible()


def _fits_all(page: Page, sel: str, where: str) -> int:
    """Every visible element matching ``sel`` fits; returns how many were checked."""
    items = [el for el in page.locator(sel).all() if el.is_visible()]
    for el in items:
        assert_fits(page, el, where)
    return len(items)


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width", WIDTHS)
def test_family_rows_as_a_parent(app: App, qa_seed: dict[str, Any], width: int, lang: str) -> None:
    """Leave (2 parents), Change date and Remove (active consultant), Extend and Remove (ended
    consultant), before and after the first tap; then the Change date sheet."""
    page = app.open(app.auth.people["qa.parent1@example.com"], width=width, lang=lang)
    _open_family(page)
    assert_fits(page, "#family-close", "family")
    assert _fits_all(page, "#member-list button", "family") >= 5
    for act in ("remove", "leave"):
        for btn in page.locator(f"#member-list button[data-act={act}]").all():
            btn.click()  # the first tap only asks to confirm
            expect(btn).to_have_attribute("data-confirm", "1")
    assert _fits_all(page, "#member-list button", "family, tap to confirm") >= 5
    expect(page.locator("#invite-open")).to_be_hidden()  # no seat left in this family

    # Change date on the active consultant: End now, Cancel and Save in one row.
    page.locator("#member-list button[data-act=until]").first.click()
    expect(page.locator("#until-dialog")).to_be_visible()
    for sel in ("#until-end-now", "#until-cancel", "#until-form button[type=submit]"):
        assert_fits(page, sel, "until")
    # The three may wrap their labels: a later `.sheet-actions button { nowrap }` once won, and
    # "Tap to confirm" pushed Save 4 px off a 320 px screen with CI's fonts.
    for sel in ("#until-end-now", "#until-cancel", "#until-form button[type=submit]"):
        assert page.eval_on_selector(sel, "e => getComputedStyle(e).whiteSpace") == "normal", sel
    page.click("#until-end-now")  # "Tap to confirm"
    for sel in ("#until-end-now", "#until-cancel", "#until-form button[type=submit]"):
        assert_fits(page, sel, "until, tap to confirm")
    tops = {
        round(page.locator(sel).bounding_box()["y"])  # type: ignore[index]
        for sel in ("#until-end-now", "#until-cancel", "#until-form button[type=submit]")
    }
    assert len(tops) == 1, f"until: not one row {tops}"
    page.click("#until-cancel")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width", WIDTHS)
def test_family_rows_as_a_consultant(
    app: App, qa_seed: dict[str, Any], width: int, lang: str
) -> None:
    """The active consultant on the Full family: Change date and Leave (and its confirm)."""
    page = app.open(app.auth.people["qa.consultant@example.com"], width=width, lang=lang)
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    _open_family(page)
    for sel in ("#member-list button[data-act=until]", "#member-list button[data-act=leave]"):
        assert_fits(page, sel, "family, consultant")
    page.click("#member-list button[data-act=leave]")
    expect(page.locator("#member-list button[data-act=leave]")).to_have_attribute(
        "data-confirm", "1"
    )
    assert_fits(page, "#member-list button[data-act=leave]", "family, consultant, confirm")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width", WIDTHS)
def test_invite_sheet_and_pending_row(app: App, width: int, lang: str) -> None:
    """The invite sheet with the consultant's date: the role cards, Cancel and Send invitation
    side by side, ✕; after sending, Copy invite link; then the pending row's Cancel."""
    family = app.new_family("Full Baby")
    page = app.open(family.parent, width=width, lang=lang)
    _open_family(page)
    assert_fits(page, "#invite-open", "family")
    page.click("#invite-open")
    expect(page.locator("#invite-dialog")).to_be_visible()
    page.locator("#invite-role label:has(input[value=consultant])").click()
    expect(page.locator("#invite-until-label")).to_be_visible()
    for sel in (
        "#invite-close",
        "#invite-role label:has(input[value=parent]) span",
        "#invite-role label:has(input[value=consultant]) span",
        "#invite-form input[name=email]",
        "#invite-form input[name=access_until]",
        "#invite-cancel",
        "#invite-form button[type=submit]",
    ):
        assert_fits(page, sel, "invite")
    cancel = page.locator("#invite-cancel").bounding_box()
    send = page.locator("#invite-form button[type=submit]").bounding_box()
    assert cancel and send and abs(cancel["y"] - send["y"]) < 1, "invite: not side by side"

    page.fill("#invite-form input[name=email]", new_person("consultant").email)
    page.fill(
        "#invite-form input[name=access_until]", (date.today() + timedelta(days=30)).isoformat()
    )
    page.click("#invite-form button[type=submit]")
    assert_fits(page, "#invite-result button[data-copy]", "invite, result")
    assert_fits(page, "#invite-form button[type=submit]", "invite, result")
    page.click("#invite-close")

    expect(page.locator("#pending-list li")).to_have_count(1)
    assert_fits(page, "#pending-list button[data-act=revoke]", "family, pending")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width", WIDTHS)
def test_account_sheet(app: App, width: int, lang: str) -> None:
    """The name's Save, Change password, Log out and ✕."""
    family = app.new_family()
    page = app.open(family.parent, width=width, lang=lang)
    page.click("#tab-more")
    page.click("#more-account")
    expect(page.locator("#account-dialog")).to_be_visible()
    for sel in (
        "#account-close",
        "#name-form button[type=submit]",
        "#password-form button[type=submit]",
        "#logout-btn",
        "#lang-select",
        "#night-mode-select",
    ):
        assert_fits(page, sel, "account")


def test_access_ended_is_in_the_warning_colour(app: App, qa_seed: dict[str, Any]) -> None:
    """At midday (the day look): the ended consultant's "access ended" is --danger, and the
    active one's line has the days left."""
    page = app.open(app.auth.people["qa.parent1@example.com"], clock=True)
    page.clock.set_system_time(days_ago_at(0, 12))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")
    _open_family(page)
    danger = page.evaluate(
        """() => { const p = document.createElement("p"); p.style.color = "var(--danger)";
        document.body.append(p); const c = getComputedStyle(p).color; p.remove(); return c; }"""
    )
    ended = page.locator("#member-list .ended")
    expect(ended).to_have_count(1)
    expect(ended).to_have_css("color", danger)
    expect(page.locator("#member-list .person", has_text="Active Consultant")).to_contain_text(
        "days left"
    )


# How far a sheet scrolls, and how much room is left under its tallest allowed height
# (92dvh): a sheet that fits has scroll 0, and the room is the margin for CI's fonts,
# which draw a little taller than a developer's machine.
SHEET_ROOM_JS = """(sel) => {
  const d = document.querySelector(sel);
  return { scroll: d.scrollHeight - d.clientHeight,
           room: parseFloat(getComputedStyle(d).maxHeight) - d.scrollHeight };
}"""
# On a 360 x 568 phone, `dev` before this slice scrolled Account 189 px and the Full
# family's Family sheet 33 px (QA on #348). These sheets must not scroll more than that.
# CI_MARGIN: the room a sheet that fits a 360 x 780 phone keeps under its 92dvh limit.
DEV_SCROLL_568 = {"#account-dialog": 189, "#family-dialog": 33}
CI_MARGIN = 24  # px


def _sheet_room(page: Page, sel: str) -> dict[str, float]:
    got: dict[str, float] = page.evaluate(SHEET_ROOM_JS, sel)
    return got


def _open_family_then_account(page: Page, check: Any) -> None:
    _open_family(page)
    page.wait_for_load_state("networkidle")
    check("#family-dialog")
    page.click("#family-close")
    page.click("#more-account")
    expect(page.locator("#account-dialog")).to_be_visible()
    check("#account-dialog")


@pytest.mark.parametrize("lang", LANGS)
def test_account_and_family_fit_a_phone_without_scrolling(
    app: App, qa_seed: dict[str, Any], lang: str
) -> None:
    """360 x 780 (QA on #348): Account (Log out included) and the Full family's Family sheet
    are wholly on screen, with room to spare for taller fonts."""
    page = app.open(app.auth.people["qa.parent1@example.com"], lang=lang, height=780)

    def check(sel: str) -> None:
        got = _sheet_room(page, sel)
        assert got["scroll"] <= 0 and got["room"] >= CI_MARGIN, (sel, got)

    _open_family_then_account(page, check)
    box = page.locator("#logout-btn").bounding_box()
    assert box and box["y"] + box["height"] <= 780, box


@pytest.mark.parametrize("lang", LANGS)
def test_a_short_phone_scrolls_no_more_than_before(
    app: App, qa_seed: dict[str, Any], lang: str
) -> None:
    """360 x 568: Account and Family scroll no more than on `dev` before this slice. Locally
    they scroll 108 and 0 px, which leaves room for CI's taller fonts."""
    page = app.open(app.auth.people["qa.parent1@example.com"], lang=lang, height=568)

    def check(sel: str) -> None:
        got = _sheet_room(page, sel)
        assert got["scroll"] <= DEV_SCROLL_568[sel], (sel, got)

    _open_family_then_account(page, check)
