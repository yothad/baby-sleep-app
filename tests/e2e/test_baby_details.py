"""Baby details (#455 slice 1) in a real browser at 360 px: the four questions on "Add a
baby" and in the "About {baby}" sheet (More, "Baby details").

A parent adds a baby with the questions blank or answered; from More, parents see the
saved answers in the sheet with Save, an active consultant sees them read-only without
Save. Offline, Save says it needs a connection and keeps what was typed; the phone's back
button (the dialog's cancel, Escape here) closes the sheet. English and Hebrew fit 360 px.
Synthetic data only.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, assert_fits, en, he, new_person

LANGS = ["en", "he"]
API = "**/api/**"


def _t(lang: str, key: str, **values: object) -> str:
    return (en if lang == "en" else he)(key, **values)


def _details(family: Family) -> dict[str, object]:
    got: dict[str, object] = family.api.get(f"/api/babies/{family.baby_id}/details")
    return got


def _open_about(page: Page) -> None:
    """From Today: More, Baby details, and the "About {baby}" sheet open."""
    page.click("#tab-more")
    page.click("#more-details")
    expect(page.locator("#details-dialog")).to_be_visible()


@pytest.mark.parametrize("lang", LANGS)
def test_add_a_baby_with_every_question_blank(app: App, lang: str) -> None:
    parent = app.auth.add(new_person("details", "parent"))
    page = app.open(parent, lang=lang)
    expect(page.locator("#view-add-baby")).to_be_visible()
    form = page.locator("#add-baby-form")
    expect(form.locator("select[name=sex] option").first).to_have_text(
        _t(lang, "details.notAnswered")
    )
    expect(form).to_contain_text(_t(lang, "details.noteHint"))
    for target in ("#add-baby-details", "#add-baby-form button[type=submit]"):
        page.locator(target).scroll_into_view_if_needed()
        assert_fits(page, target, f"add a baby, questions ({lang})")
    page.fill("#add-baby-form input[name=name]", "Noa")
    page.click("#add-baby-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()

    api = app.api(parent)
    [baby] = api.get("/api/me")["babies"]
    details = api.get(f"/api/babies/{baby['id']}/details")
    assert {k: details[k] for k in ("sex", "milk", "solids", "note")} == dict.fromkeys(
        ("sex", "milk", "solids", "note")
    )
    assert details["saved_at"] is not None  # asked once, on the form: counts as answered


def test_add_a_baby_with_the_answers(app: App) -> None:
    parent = app.auth.add(new_person("details", "parent"))
    page = app.open(parent)
    page.fill("#add-baby-form input[name=name]", "Noa")
    page.select_option("#add-baby-form select[name=sex]", "boy")
    page.select_option("#add-baby-form select[name=milk]", "bottle")
    page.select_option("#add-baby-form select[name=solids]", "no")
    page.fill("#add-baby-form textarea[name=note]", "  Sleeps best with a fan on.  ")
    page.click("#add-baby-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()

    api = app.api(parent)
    [baby] = api.get("/api/me")["babies"]
    details = api.get(f"/api/babies/{baby['id']}/details")
    assert (details["sex"], details["milk"], details["solids"], details["note"]) == (
        "boy",
        "bottle",
        False,
        "Sleeps best with a fan on.",
    )


@pytest.mark.parametrize("lang", LANGS)
def test_a_parent_changes_the_answers(app: App, lang: str) -> None:
    family = app.new_family("Lior")
    partner = app.auth.add(new_person("partner"))
    partner_api = app.join(family, partner, "parent")
    page = app.open(family.parent, lang=lang)
    page.click("#tab-more")
    expect(page.locator("#more-details")).to_have_text(_t(lang, "more.details"))
    assert_fits(page, "#more-details", f"more, baby details ({lang})")
    _open_about(page)
    expect(page.locator("#details-title")).to_contain_text("Lior")
    expect(page.locator("#details-form select[name=sex]")).to_have_value("")

    page.select_option("#details-form select[name=sex]", "girl")
    page.select_option("#details-form select[name=milk]", "both")
    page.select_option("#details-form select[name=solids]", "yes")
    page.fill("#details-form textarea[name=note]", "Two short lines.\nSecond line.")
    for target in ("#details-form", "#details-cancel", "#details-form button[type=submit]"):
        assert_fits(page, target, f"about the baby sheet ({lang})")
    page.click("#details-form button[type=submit]")
    expect(page.locator("#details-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text(_t(lang, "details.saved"))

    # The other parent sees what the first saved, and the sheet opens with it.
    seen = partner_api.get(f"/api/babies/{family.baby_id}/details")
    assert (seen["sex"], seen["milk"], seen["solids"]) == ("girl", "both", True)
    assert seen["note"] == "Two short lines.\nSecond line."
    page.click("#more-details")
    expect(page.locator("#details-form select[name=milk]")).to_have_value("both")
    expect(page.locator("#details-form textarea[name=note]")).to_have_value(
        "Two short lines.\nSecond line."
    )
    # Every answer can be cleared again.
    for name in ("sex", "milk", "solids"):
        page.select_option(f"#details-form select[name={name}]", "")
    page.fill("#details-form textarea[name=note]", "   ")
    page.click("#details-form button[type=submit]")
    expect(page.locator("#details-dialog")).to_be_hidden()
    cleared = _details(family)
    assert [cleared[k] for k in ("sex", "milk", "solids", "note")] == [None] * 4


def test_offline_save_says_it_needs_a_connection_and_keeps_the_text(app: App) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent)
    _open_about(page)
    page.select_option("#details-form select[name=milk]", "breast")
    page.fill("#details-form textarea[name=note]", "Typed while offline")
    page.route(API, lambda route: route.abort())
    page.click("#details-form button[type=submit]")
    expect(page.locator("#details-error")).to_have_text(en("details.err.offline"))
    expect(page.locator("#details-dialog")).to_be_visible()
    expect(page.locator("#details-form textarea[name=note]")).to_have_value("Typed while offline")
    expect(page.locator("#details-form select[name=milk]")).to_have_value("breast")
    page.unroute(API)
    assert _details(family)["milk"] is None

    page.click("#details-form button[type=submit]")  # back online: it saves
    expect(page.locator("#details-dialog")).to_be_hidden()
    assert _details(family)["note"] == "Typed while offline"


def test_the_back_button_closes_the_sheet_without_saving(app: App) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent)
    _open_about(page)
    page.select_option("#details-form select[name=sex]", "boy")
    page.keyboard.press("Escape")  # what Android's back gesture does to an open dialog
    expect(page.locator("#details-dialog")).to_be_hidden()
    expect(page.locator("#view-more")).to_be_visible()
    assert _details(family)["sex"] is None


@pytest.mark.parametrize("lang", LANGS)
def test_an_active_consultant_sees_the_answers_read_only(app: App, lang: str) -> None:
    family = app.new_family("Lior")
    family.api.client.put(
        f"/api/babies/{family.baby_id}/details",
        json={"sex": "girl", "milk": "bottle", "solids": True, "note": "A synthetic note."},
    ).raise_for_status()
    consultant = app.add_consultant(family)
    page = app.open(consultant, lang=lang)
    page.locator("#client-list .client").first.click()
    _open_about(page)
    form = page.locator("#details-form")
    expect(form.locator("select[name=milk]")).to_have_value("bottle")
    expect(form.locator("select[name=milk]")).to_be_disabled()
    expect(form.locator("textarea[name=note]")).to_have_value("A synthetic note.")
    expect(form.locator("textarea[name=note]")).to_be_disabled()
    expect(form.locator("button[type=submit]")).to_be_hidden()
    expect(page.locator("#details-cancel")).to_have_text(_t(lang, "common.close"))
    assert_fits(page, "#details-form", f"about the baby, consultant ({lang})")
    page.click("#details-cancel")
    expect(page.locator("#details-dialog")).to_be_hidden()
