"""A baby name with a line break is refused in the app's own words (#246).

A parent's "Add your baby" and a consultant's "Add a family" send the name to
``POST /api/babies``, which refuses a control character or a line / paragraph separator
with a 422 of type ``control_character``. Each form shows ``addBaby.err.controlChar`` in the
page's language, not Pydantic's English, and nothing is added. At 360 px, in English and
Hebrew, the message fits the screen.

The name has a line separator (U+2028) in the middle: a text input keeps it (it drops only
CR and LF), and ``trim()`` in the form doesn't remove it from the middle. Synthetic data only.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, assert_fits, en, he, new_person

LANGS = ["en", "he"]
NAME_WITH_BREAK = "Bo\u2028by"


def _words(lang: str) -> str:
    return (en if lang == "en" else he)("addBaby.err.controlChar")


def _refused_in_place(page: Page, error: str, lang: str, where: str) -> None:
    expect(page.locator(error)).to_have_text(_words(lang))
    page.locator(error).scroll_into_view_if_needed()
    assert_fits(page, error, where)


@pytest.mark.parametrize("lang", LANGS)
def test_add_your_baby_says_why_the_name_was_refused(app: App, lang: str) -> None:
    parent = app.auth.add(new_person("name", "parent"))
    page = app.open(parent, width=360, lang=lang)
    expect(page.locator("#view-add-baby")).to_be_visible()
    page.fill("#add-baby-form input[name=name]", NAME_WITH_BREAK)
    page.click("#add-baby-form button[type=submit]")

    _refused_in_place(page, "#add-baby-error", lang, "add your baby, refused name")
    expect(page.locator("#view-add-baby")).to_be_visible()
    assert app.api(parent).get("/api/me")["babies"] == []


@pytest.mark.parametrize("lang", LANGS)
def test_add_a_family_says_why_the_name_was_refused(app: App, lang: str) -> None:
    consultant = app.auth.add(new_person("name", "consultant"))
    page = app.open(consultant, width=360, lang=lang)
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    page.fill("#add-family-form input[name=name]", NAME_WITH_BREAK)
    page.fill("#add-family-form input[name=parent1]", "e2e.name.parent@example.com")
    page.click("#add-family-form button[type=submit]")

    _refused_in_place(page, "#add-family-error", lang, "add a family, refused name")
    expect(page.locator("#view-add-family")).to_be_visible()
    assert app.api(consultant).get("/api/me")["babies"] == []


def test_a_name_with_quotes_and_a_slash_is_still_added(app: App) -> None:
    parent = app.auth.add(new_person("name", "parent"))
    page = app.open(parent, width=360)
    page.fill("#add-baby-form input[name=name]", 'O\'Neil "Bo" / Noa;')
    page.click("#add-baby-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#today-baby")).to_have_text('O\'Neil "Bo" / Noa;')
