"""A baby name with nothing visible is refused in the app's own words (#442).

Three spaces, or a single zero-width space (U+200B), typed as the name on "Add your baby"
(a new parent), "Add a baby" (More, a parent with a baby already) or "Add a family" (a
consultant): ``POST /api/babies`` answers 422 of type ``blank_name`` and the form shows
``addBaby.err.blank`` in the page's language, not Pydantic's English. Nothing is added, the
form stays open and the other fields keep what was typed. At 360 px, in English and Hebrew,
the message fits the screen. Synthetic data only.

Set ``BLANK_NAME_SHOTS`` to a folder to also save screenshots (for the PR).
"""

import os
from pathlib import Path

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, assert_fits, en, he, new_person

LANGS = ["en", "he"]
# What a person may type that shows nothing: spaces (the form's trim() sends ""), and a
# zero-width space, which trim() keeps.
BLANKS = {"spaces": "   ", "zero-width": "\u200b"}
BIRTH = "2026-10-01"
SHOTS = os.environ.get("BLANK_NAME_SHOTS")


def _refused_in_place(page: Page, error: str, lang: str, where: str) -> None:
    expect(page.locator(error)).to_have_text((en if lang == "en" else he)("addBaby.err.blank"))
    page.locator(error).scroll_into_view_if_needed()
    assert_fits(page, error, where)
    if SHOTS:
        Path(SHOTS).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(SHOTS) / f"{where.replace(' ', '-')}-{lang}.png"))


def _fill_add_baby(page: Page, name: str) -> None:
    form = page.locator("#add-baby-form")
    form.locator("input[name=name]").fill(name)
    form.locator("input[name=birth_date]").fill(BIRTH)
    form.locator("select[name=milk]").select_option("formula")
    form.locator("button[type=submit]").click()


def _add_baby_kept_the_rest(page: Page, name: str) -> None:
    form = page.locator("#add-baby-form")
    expect(page.locator("#view-add-baby")).to_be_visible()
    expect(form.locator("input[name=name]")).to_have_value(name)
    expect(form.locator("input[name=birth_date]")).to_have_value(BIRTH)
    expect(form.locator("select[name=milk]")).to_have_value("formula")


@pytest.mark.parametrize("name", BLANKS.values(), ids=BLANKS.keys())
@pytest.mark.parametrize("lang", LANGS)
def test_add_your_baby_refuses_a_blank_name(app: App, lang: str, name: str) -> None:
    parent = app.auth.add(new_person("blank", "parent"))
    page = app.open(parent, width=360, lang=lang)
    expect(page.locator("#view-add-baby")).to_be_visible()
    _fill_add_baby(page, name)

    _refused_in_place(page, "#add-baby-error", lang, "add your baby")
    _add_baby_kept_the_rest(page, name)
    assert app.api(parent).get("/api/me")["babies"] == []


@pytest.mark.parametrize("name", BLANKS.values(), ids=BLANKS.keys())
@pytest.mark.parametrize("lang", LANGS)
def test_add_a_baby_from_more_refuses_a_blank_name(app: App, lang: str, name: str) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent, width=360, lang=lang)
    page.click("#tab-more")
    page.click("#more-add-baby")
    _fill_add_baby(page, name)

    _refused_in_place(page, "#add-baby-error", lang, "add a baby")
    _add_baby_kept_the_rest(page, name)
    assert [b["name"] for b in family.api.get("/api/me")["babies"]] == ["Lior"]


@pytest.mark.parametrize("name", BLANKS.values(), ids=BLANKS.keys())
@pytest.mark.parametrize("lang", LANGS)
def test_add_a_family_refuses_a_blank_name(app: App, lang: str, name: str) -> None:
    consultant = app.auth.add(new_person("blank", "consultant"))
    page = app.open(consultant, width=360, lang=lang)
    page.click("#add-family-btn")
    form = page.locator("#add-family-form")
    form.locator("input[name=name]").fill(name)
    form.locator("input[name=birth_date]").fill(BIRTH)
    form.locator("input[name=parent1]").fill("e2e.blank.parent@example.com")
    until = form.locator("input[name=access_until]").input_value()
    form.locator("button[type=submit]").click()

    _refused_in_place(page, "#add-family-error", lang, "add a family")
    expect(page.locator("#view-add-family")).to_be_visible()
    expect(form.locator("input[name=name]")).to_have_value(name)
    expect(form.locator("input[name=birth_date]")).to_have_value(BIRTH)
    expect(form.locator("input[name=parent1]")).to_have_value("e2e.blank.parent@example.com")
    expect(form.locator("input[name=access_until]")).to_have_value(until)
    assert app.api(consultant).get("/api/me")["babies"] == []
