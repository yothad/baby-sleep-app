"""Baby details (#455 slice 1) in a real browser at 360 px: the questions on "Add a
baby" and in the "About {baby}" sheet (More, "Baby details").

A parent adds a baby with the questions blank or answered; from More, parents see the
saved answers in the sheet with Save, an active consultant sees them read-only without
Save. Offline, Save says it needs a connection and keeps what was typed; the phone's back
button (the dialog's cancel, Escape here) closes the sheet. On a slow connection, an answer
that comes after the sheet was closed or opened again neither closes it nor is lost silently.
English and Hebrew fit 360 px. Synthetic data only.
"""

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, Family, assert_fits, en, he, new_person

LANGS = ["en", "he"]
API = "**/api/**"


def _t(lang: str, key: str, **values: object) -> str:
    return (en if lang == "en" else he)(key, **values)


def _details(family: Family) -> dict[str, object]:
    got: dict[str, object] = family.api.get(f"/api/babies/{family.baby_id}/details")
    return got


DETAILS_URL = "**/api/babies/*/details"


def _hold(page: Page, method: str) -> list[Route]:
    """Holds every ``method`` request to the details URL (a slow connection) until the
    test answers it; the list fills as they come."""
    held: list[Route] = []

    def handle(route: Route) -> None:
        if route.request.method == method:
            held.append(route)
        else:
            route.continue_()

    page.route(DETAILS_URL, handle)
    return held


def _wait_for(page: Page, held: list[Route], count: int = 1) -> None:
    """Waits until ``count`` requests are held (the browser's events run meanwhile)."""
    for _ in range(100):
        if len(held) >= count:
            return
        page.wait_for_timeout(50)
    raise AssertionError(f"expected {count} held request(s), got {len(held)}")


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
    answers = ("sex", "milk", "feeding", "solids", "note")
    assert {k: details[k] for k in answers} == dict.fromkeys(answers)
    assert details["saved_at"] is not None  # asked once, on the form: counts as answered


def test_add_a_baby_with_the_answers(app: App) -> None:
    parent = app.auth.add(new_person("details", "parent"))
    page = app.open(parent)
    page.fill("#add-baby-form input[name=name]", "Noa")
    page.select_option("#add-baby-form select[name=sex]", "boy")
    page.select_option("#add-baby-form select[name=milk]", "formula")
    page.select_option("#add-baby-form select[name=feeding]", "bottle")
    page.select_option("#add-baby-form select[name=solids]", "no")
    page.fill("#add-baby-form textarea[name=note]", "  Sleeps best with a fan on.  ")
    page.click("#add-baby-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()

    api = app.api(parent)
    [baby] = api.get("/api/me")["babies"]
    details = api.get(f"/api/babies/{baby['id']}/details")
    got = tuple(details[k] for k in ("sex", "milk", "feeding", "solids", "note"))
    assert got == (
        "boy",
        "formula",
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
    # Two questions about milk (Yotam, 24 Dec): what milk, and how it is given.
    milk = page.locator("#details-form select[name=milk]")
    feeding = page.locator("#details-form select[name=feeding]")
    expect(page.locator("#details-form")).to_contain_text(_t(lang, "details.milk"))
    expect(page.locator("#details-form")).to_contain_text(_t(lang, "details.feeding"))
    for value in ("breast_milk", "formula", "both"):
        expect(milk.locator(f"option[value={value}]")).to_have_text(
            _t(lang, f"details.milk.{value}")
        )
    for value in ("breast", "bottle", "both"):
        expect(feeding.locator(f"option[value={value}]")).to_have_text(
            _t(lang, f"details.feeding.{value}")
        )
    milk.select_option("both")
    feeding.select_option("breast")
    page.select_option("#details-form select[name=solids]", "yes")
    page.fill("#details-form textarea[name=note]", "Two short lines.\nSecond line.")
    for target in ("#details-form", "#details-cancel", "#details-form button[type=submit]"):
        assert_fits(page, target, f"about the baby sheet ({lang})")
    page.click("#details-form button[type=submit]")
    expect(page.locator("#details-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text(_t(lang, "details.saved"))

    # The other parent sees what the first saved, and the sheet opens with it.
    seen = partner_api.get(f"/api/babies/{family.baby_id}/details")
    got = (seen["sex"], seen["milk"], seen["feeding"], seen["solids"])
    assert got == ("girl", "both", "breast", True)
    assert seen["note"] == "Two short lines.\nSecond line."
    page.click("#more-details")
    expect(milk).to_have_value("both")
    expect(feeding).to_have_value("breast")
    expect(page.locator("#details-form textarea[name=note]")).to_have_value(
        "Two short lines.\nSecond line."
    )
    # Every answer can be cleared again.
    for name in ("sex", "milk", "feeding", "solids"):
        page.select_option(f"#details-form select[name={name}]", "")
    page.fill("#details-form textarea[name=note]", "   ")
    page.click("#details-form button[type=submit]")
    expect(page.locator("#details-dialog")).to_be_hidden()
    cleared = _details(family)
    assert [cleared[k] for k in ("sex", "milk", "feeding", "solids", "note")] == [None] * 5


def test_offline_save_says_it_needs_a_connection_and_keeps_the_text(app: App) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent)
    _open_about(page)
    page.select_option("#details-form select[name=milk]", "breast_milk")
    page.fill("#details-form textarea[name=note]", "Typed while offline")
    page.route(API, lambda route: route.abort())
    page.click("#details-form button[type=submit]")
    expect(page.locator("#details-error")).to_have_text(en("details.err.offline"))
    expect(page.locator("#details-dialog")).to_be_visible()
    expect(page.locator("#details-form textarea[name=note]")).to_have_value("Typed while offline")
    expect(page.locator("#details-form select[name=milk]")).to_have_value("breast_milk")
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
        json={
            "sex": "girl",
            "milk": "formula",
            "feeding": "bottle",
            "solids": True,
            "note": "A synthetic note.",
        },
    ).raise_for_status()
    consultant = app.add_consultant(family)
    page = app.open(consultant, lang=lang)
    page.locator("#client-list .client").first.click()
    _open_about(page)
    form = page.locator("#details-form")
    expect(form.locator("select[name=milk]")).to_have_value("formula")
    expect(form.locator("select[name=milk]")).to_be_disabled()
    expect(form.locator("select[name=feeding]")).to_have_value("bottle")
    expect(form.locator("select[name=feeding]")).to_be_disabled()
    expect(form.locator("textarea[name=note]")).to_have_value("A synthetic note.")
    expect(form.locator("textarea[name=note]")).to_be_disabled()
    expect(form.locator("button[type=submit]")).to_be_hidden()
    expect(form.locator(".hint")).to_be_hidden()  # "don't write names" is for parents
    expect(page.locator("#details-cancel")).to_have_text(_t(lang, "common.close"))
    assert_fits(page, "#details-form", f"about the baby, consultant ({lang})")
    page.click("#details-cancel")
    expect(page.locator("#details-dialog")).to_be_hidden()


def test_a_save_that_fails_after_cancel_says_so(app: App) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent)
    _open_about(page)
    expect(page.locator("#details-form .hint")).to_be_visible()  # parents see the hint
    page.fill("#details-form textarea[name=note]", "Lost on a slow line")
    held = _hold(page, "PUT")
    page.click("#details-form button[type=submit]")
    _wait_for(page, held)
    page.click("#details-cancel")
    held[0].fulfill(status=500, json={"detail": "Something went wrong"})
    expect(page.locator("#toast")).to_contain_text(en("details.err.notSaved"))
    expect(page.locator("#details-dialog")).to_be_hidden()
    assert _details(family)["note"] is None


def test_an_older_save_does_not_close_a_reopened_sheet(app: App) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent)
    _open_about(page)
    page.select_option("#details-form select[name=sex]", "girl")
    held = _hold(page, "PUT")
    page.click("#details-form button[type=submit]")
    _wait_for(page, held)
    page.click("#details-cancel")
    page.click("#more-details")
    expect(page.locator("#details-dialog")).to_be_visible()
    page.fill("#details-form textarea[name=note]", "Typed in the new sheet")
    held[0].continue_()  # the first save arrives now
    expect(page.locator("#toast")).to_contain_text(en("details.saved"))
    expect(page.locator("#details-dialog")).to_be_visible()
    expect(page.locator("#details-form textarea[name=note]")).to_have_value(
        "Typed in the new sheet"
    )
    assert _details(family)["sex"] == "girl"


def test_a_slow_load_does_not_open_the_sheet_over_another_screen(app: App) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent)
    page.click("#tab-more")
    held = _hold(page, "GET")
    page.click("#more-details")
    _wait_for(page, held)
    page.click("#tab-today")
    expect(page.locator("#view-main")).to_be_visible()
    held[0].continue_()
    page.wait_for_timeout(300)  # the answer has come and been handled
    expect(page.locator("#details-dialog")).to_be_hidden()


def test_add_a_baby_back_and_again_keeps_the_answers(app: App) -> None:
    family = app.new_family("Lior")
    page = app.open(family.parent)
    page.click("#tab-more")
    page.click("#more-add-baby")
    form = page.locator("#add-baby-form")
    form.locator("input[name=name]").fill("Second")
    form.locator("select[name=milk]").select_option("formula")
    form.locator("select[name=feeding]").select_option("bottle")
    form.locator("textarea[name=note]").fill("Kept after Back")
    page.click("#add-baby-back")
    expect(page.locator("#view-more")).to_be_visible()
    page.click("#more-add-baby")
    expect(form.locator("input[name=name]")).to_have_value("Second")
    expect(form.locator("select[name=milk]")).to_have_value("formula")
    expect(form.locator("select[name=feeding]")).to_have_value("bottle")
    expect(form.locator("textarea[name=note]")).to_have_value("Kept after Back")


def test_a_forced_sign_out_forgets_the_answers_on_screen(app: App) -> None:
    """On a shared phone, a sign-out the app didn't ask for (Supabase refused the session)
    closes the "About {baby}" sheet and empties "Add a baby" (review on #466)."""
    family = app.new_family("Lior")
    page = app.open(family.parent)
    page.click("#tab-more")
    page.click("#more-add-baby")
    form = page.locator("#add-baby-form")
    form.locator("input[name=name]").fill("Second")
    form.locator("select[name=milk]").select_option("formula")
    form.locator("select[name=feeding]").select_option("bottle")
    form.locator("textarea[name=note]").fill("Typed before the sign-out")
    page.click("#add-baby-back")
    _open_about(page)
    page.evaluate("window.__e2eForceSignOut()")  # Supabase refused the session
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#details-dialog")).to_be_hidden()
    # The next person signs in on the same phone, same page, and opens "Add a baby":
    # nothing is left.
    other = app.new_family("Maya")
    page.fill("#login-form input[name=email]", other.parent.email)
    page.fill("#login-form input[name=password]", other.parent.password)
    page.click("#login-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()
    page.click("#tab-more")
    page.click("#more-add-baby")
    form = page.locator("#add-baby-form")
    expect(form.locator("input[name=name]")).to_have_value("")
    expect(form.locator("select[name=milk]")).to_have_value("")
    expect(form.locator("select[name=feeding]")).to_have_value("")
    expect(form.locator("textarea[name=note]")).to_have_value("")
