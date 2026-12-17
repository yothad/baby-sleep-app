"""The consultant's screens fit a small phone (#319, slice 12 of the "Quiet night" redesign).

At 320 and 360 px, in English and Hebrew, every row of "My families", Account, Add a family,
the ✕, the fields and the submit of "Add a family", and the result banner's Copy invite link
and Dismiss lie wholly inside the screen, with their labels not cut, and nothing scrolls
sideways. Checking the page's scrollWidth alone isn't enough: in Hebrew an overflow goes off
the left edge, so each control is checked (``harness.assert_fits``).

On a short phone (360 x 568; CI fonts render taller than local ones) an active row stays two
lines (the name; "Access until … · n days left"), the last of four rows can be scrolled
fully above Add a family, and the submit and the error line of Add a family can be scrolled
into view.

The consultant here is a new one (the QA consultant's families are shared by other tests),
with the QA family's name, a family with a 100-character name, an ended one (ended by the
parent with End now) and a fourth. Synthetic data only.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, Person, assert_fits, days_ago_at, en, new_person

WIDTHS = [320, 360]
LANGS = ["en", "he"]
DAY_DANGER = "rgb(229, 143, 125)"  # --danger by day: #e58f7d
DAY_VIOLET = "rgb(169, 153, 238)"  # --accent by day: #a999ee
LONG_NAME = "Supercalifragilistic" * 5  # 100 characters, no space to wrap at

# How many lines an element's text takes: the distinct tops of its text's line boxes.
LINES_JS = """(el) => {
  const range = document.createRange();
  range.selectNodeContents(el);
  return new Set([...range.getClientRects()].map((r) => Math.round(r.top))).size;
}"""


def _join(app: App, family: Family, consultant: Person, until: datetime | None = None) -> None:
    """``consultant`` joins with access until ``until`` (default: 30 days from now)."""
    end = until or datetime.now(UTC) + timedelta(days=30)
    app.join(family, consultant, "consultant", end.isoformat())


def _end_access(family: Family, consultant: Person) -> None:
    """The parent ends the consultant's access now (Change date, End now)."""
    members: dict[str, Any] = family.api.get(f"/api/babies/{family.baby_id}/members")
    [member] = [m for m in members["members"] if m["email"] == consultant.email]
    r = family.api.client.patch(
        f"/api/babies/{family.baby_id}/members/{member['id']}", json={"end_now": True}
    )
    r.raise_for_status()


def _consultant_with_families(
    app: App, until: datetime | None = None
) -> tuple[Person, dict[str, str]]:
    """A new consultant following four families: two active, one with a 100-character name,
    one whose access has ended. The active ones end at ``until`` (default: in 30 days).
    Returns the consultant and the babies' ids by name."""
    consultant = app.auth.add(new_person("consultant", "consultant"))
    ids = {}
    for name in ("Full Baby", LONG_NAME, "Ended Baby", "Fourth Baby"):
        family = app.new_family(name)
        _join(app, family, consultant, until)
        if name == "Ended Baby":
            _end_access(family, consultant)
        ids[name] = family.baby_id
    return consultant, ids


def _open_families(app: App, consultant: Person, width: int, lang: str, height: int = 780) -> Page:
    page = app.open(consultant, width=width, height=height, lang=lang)
    expect(page.locator("#view-clients")).to_be_visible()
    expect(page.locator("#client-list .client")).to_have_count(4)
    return page


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width", WIDTHS)
def test_my_families_fits(app: App, width: int, lang: str) -> None:
    """Every row (the long name and the ended one too), Account and Add a family."""
    consultant, ids = _consultant_with_families(app)
    page = _open_families(app, consultant, width, lang)
    expect(page.locator(f'.client[data-id="{ids["Ended Baby"]}"] .sub.ended')).to_be_visible()
    for row in page.locator("#client-list .client").all():
        assert_fits(page, row, "my families, row")
        for part in (".name", ".sub"):
            assert_fits(page, row.locator(part), f"my families, row {part}")
    assert_fits(page, "#view-clients .account-open", "my families")
    assert_fits(page, "#add-family-btn", "my families")


@pytest.mark.parametrize("lang", LANGS)
@pytest.mark.parametrize("width", WIDTHS)
def test_add_a_family_and_its_result_fit(app: App, width: int, lang: str) -> None:
    """✕, every field and the submit; after adding (the harness sends no email), the result
    banner's Copy invite link for each parent and Dismiss."""
    consultant = app.auth.add(new_person("consultant", "consultant"))
    page = app.open(consultant, width=width, lang=lang)
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    for sel in ("#add-family-back", "#view-add-family .topbar-title"):
        assert_fits(page, sel, "add a family")
    for name in ("name", "birth_date", "parent1", "parent2", "access_until"):
        assert_fits(page, f"#add-family-form [name={name}]", "add a family")
    assert_fits(page, "#add-family-form button[type=submit]", "add a family")

    page.fill("#add-family-form [name=name]", LONG_NAME)
    page.fill("#add-family-form [name=parent1]", new_person("parent").email)
    page.fill("#add-family-form [name=parent2]", new_person("partner").email)
    page.click("#add-family-form button[type=submit]")
    expect(page.locator("#add-family-result")).to_be_visible()
    copies = page.locator("#add-family-result button[data-copy]")
    expect(copies).to_have_count(2)
    for btn in copies.all():
        assert_fits(page, btn, "my families, result")
    assert_fits(page, "#add-family-result [data-act=dismiss]", "my families, result")
    assert_fits(page, f'.client:has-text("{LONG_NAME[:20]}")', "my families, new row")


@pytest.mark.parametrize("lang", LANGS)
def test_short_phone_rows_stay_two_lines_and_scroll_above_the_button(app: App, lang: str) -> None:
    """360 x 568: an active row is its name and one line ("days left" on the same line),
    and with four families the last row scrolls fully above Add a family."""
    consultant, ids = _consultant_with_families(app)
    page = _open_families(app, consultant, 360, lang, height=568)
    for name in ("Full Baby", "Fourth Baby", "Ended Baby"):
        row = page.locator(f'.client[data-id="{ids[name]}"]')
        for part in (".name", ".sub"):
            assert row.locator(part).evaluate(LINES_JS) == 1, (name, part)

    page.evaluate("() => window.scrollTo(0, document.documentElement.scrollHeight)")
    last = page.locator("#client-list .client").last.bounding_box()
    add = page.locator("#add-family-btn").bounding_box()
    assert last and add, (last, add)
    assert last["y"] >= 0 and last["y"] + last["height"] <= add["y"] + 0.5, (last, add)
    assert add["y"] + add["height"] <= 568 + 0.5, add


@pytest.mark.parametrize("lang", LANGS)
def test_short_phone_add_a_family_reaches_its_submit_and_error(app: App, lang: str) -> None:
    """360 x 568: the submit and an error under it can be scrolled into view."""
    consultant = app.auth.add(new_person("consultant", "consultant"))
    page = app.open(consultant, width=360, height=568, lang=lang)
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    page.locator("#add-family-error").evaluate(
        "(el) => { el.textContent = 'Something went wrong. Please try again in a minute.'; }"
    )
    for sel in ("#add-family-form button[type=submit]", "#add-family-error"):
        el = page.locator(sel)
        el.scroll_into_view_if_needed()
        box = el.bounding_box()
        assert box and box["y"] >= 0 and box["y"] + box["height"] <= 568 + 0.5, (sel, box)


def test_access_ended_is_in_the_warning_colour_and_add_is_violet(app: App) -> None:
    """At midday (the day look): "Access ended" is the day's --danger, Add a family is the
    day's violet, and an active row has its days left on the access line. The clock and the
    end date come from one noon, so the days left are 30 even if the test runs over midnight."""
    noon = days_ago_at(0, 12)
    consultant, ids = _consultant_with_families(app, until=noon + timedelta(days=30))
    page = app.open(consultant, clock=True)
    page.clock.set_system_time(noon)
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")
    expect(page.locator("#client-list .client")).to_have_count(4)
    ended = page.locator(f'.client[data-id="{ids["Ended Baby"]}"] .sub')
    expect(ended).to_have_class(re.compile(r"\bended\b"))
    expect(ended).to_have_css("color", DAY_DANGER)
    expect(page.locator("#add-family-btn")).to_have_css("background-color", DAY_VIOLET)
    expect(page.locator(f'.client[data-id="{ids["Full Baby"]}"] .sub')).to_contain_text(
        en("family.daysLeft", n=30)
    )
