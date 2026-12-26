"""Choosing a baby on sign-in (#363 review, Yotam's answer on PR #476).

The phone remembers the last baby chosen (``babyId``). Log out deletes it, and a new phone
never had it. Then a person with two or more babies gets a "Which baby?" screen before any
baby opens: a tap opens that baby's Today and is remembered, so the next opening skips the
question. One baby opens directly, as before. A remembered baby still opens directly.

For every parent account (also a parent of two families). A consultant account keeps its own
families list, where it already chooses on every opening.

Synthetic families only: made-up baby names, made through the API.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import PASSWORD, App, Family, Person, assert_fits, en, he

TZ_NAME = "Asia/Jerusalem"


def _second_baby(family: Family, name: str = "Second Baby") -> str:
    """Another baby for the family's parent; returns its id."""
    baby = family.api.post(
        "/api/babies", json={"name": name, "timezone": TZ_NAME, "birth_date": "2026-05-01"}
    )
    return str(baby["id"])


def _picker_names(page: Page) -> list[str]:
    names: list[str] = page.locator("#pick-baby-list .baby-name").all_inner_texts()
    return names


def _sign_in(page: Page, person: Person) -> None:
    page.fill("#login-form input[name=email]", person.email)
    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")


def test_two_babies_and_no_remembered_baby_shows_the_choice(app: App) -> None:
    family = app.new_family("First Baby")
    second = _second_baby(family)
    page = app.open(family.parent)

    expect(page.locator("#view-pick-baby")).to_be_visible()
    expect(page.locator("#view-main")).to_be_hidden()
    expect(page.locator("#tabbar")).to_be_hidden()  # no baby yet: no tabs
    expect(page.locator("#view-pick-baby h2")).to_have_text(en("pickBaby.title"))
    assert _picker_names(page) == ["First Baby", "Second Baby"]
    # The age where the birth date is known, as on More's list.
    rows = page.locator("#pick-baby-list button")
    expect(rows.filter(has_text="Second Baby")).to_contain_text(en("more.ageMonths", n="").strip())
    expect(page.locator("#pick-baby-list [aria-current]")).to_have_count(0)

    rows.filter(has_text="Second Baby").click()
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#today-baby")).to_have_text("Second Baby")
    assert page.evaluate("localStorage.getItem('babyId')") == second

    # Remembered: opening the app again goes straight to that baby.
    page.reload()
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#today-baby")).to_have_text("Second Baby")
    expect(page.locator("#view-pick-baby")).to_be_hidden()


def test_one_baby_opens_directly(app: App) -> None:
    family = app.new_family("Only Baby")
    page = app.open(family.parent)
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#today-baby")).to_have_text("Only Baby")
    expect(page.locator("#view-pick-baby")).to_be_hidden()


def test_log_out_then_sign_in_again_asks_which_baby(app: App) -> None:
    family = app.new_family("First Baby")
    _second_baby(family)
    page = app.open(family.parent)
    page.locator("#pick-baby-list button").filter(has_text="First Baby").click()
    expect(page.locator("#today-baby")).to_have_text("First Baby")

    page.click("#tab-more")
    page.click("#more-account")
    page.click("#logout-btn")
    expect(page.locator("#view-auth")).to_be_visible()

    _sign_in(page, family.parent)
    expect(page.locator("#view-pick-baby")).to_be_visible()
    page.locator("#pick-baby-list button").filter(has_text="Second Baby").click()
    expect(page.locator("#today-baby")).to_have_text("Second Baby")


def test_a_remembered_baby_that_is_gone_asks_again(app: App) -> None:
    """The remembered baby is no longer one of the person's (left, or access ended): ask."""
    family = app.new_family("First Baby")
    _second_baby(family)
    page = app.open(family.parent)
    page.evaluate("localStorage.setItem('babyId', 'not-a-baby-of-mine')")
    page.reload()
    expect(page.locator("#view-pick-baby")).to_be_visible()


def test_a_parent_of_two_families_chooses_too(app: App) -> None:
    """A parent of their own baby who was also invited as a parent of another family's baby:
    the two babies are listed together, whichever family they come from."""
    family = app.new_family("Own Baby")
    other = app.new_family("Partner Baby")
    app.join(other, family.parent, "parent")
    page = app.open(family.parent)
    expect(page.locator("#view-pick-baby")).to_be_visible()
    assert sorted(_picker_names(page)) == ["Own Baby", "Partner Baby"]
    page.locator("#pick-baby-list button").filter(has_text="Partner Baby").click()
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#today-baby")).to_have_text("Partner Baby")


def test_a_consultant_account_keeps_its_families_list(app: App) -> None:
    """A consultant account already chooses on its families list every time (accepting a
    consultant invitation makes the account a consultant one), so nothing changes there."""
    family = app.new_family("First Baby")
    other = app.new_family("Other Baby")
    consultant = app.add_consultant(family)
    app.join(other, consultant, "consultant", "2099-01-01T00:00:00+00:00")
    page = app.open(consultant)
    expect(page.locator("#view-clients")).to_be_visible()
    expect(page.locator("#view-pick-baby")).to_be_hidden()


@pytest.mark.parametrize("lang", ["en", "he"])
def test_the_choice_fits_a_small_phone(app: App, lang: str) -> None:
    family = app.new_family("Synthetic Baby With A Rather Long Name")
    _second_baby(family, "שירה")
    page = app.open(family.parent, width=360, lang=lang)
    expect(page.locator("#view-pick-baby")).to_be_visible()
    title = en("pickBaby.title") if lang == "en" else he("pickBaby.title")
    expect(page.locator("#view-pick-baby h2")).to_have_text(title)
    assert page.evaluate("document.documentElement.dir") == ("rtl" if lang == "he" else "ltr")
    assert_fits(page, "#view-pick-baby", f"pick baby {lang}")
    for box in page.locator("#pick-baby-list button").evaluate_all(
        "els => els.map(e => e.getBoundingClientRect().height)"
    ):
        assert box >= 44, box
