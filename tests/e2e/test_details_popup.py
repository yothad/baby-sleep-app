"""The "Tell us about {baby}" pop-up (#455 slice 2) in a real browser at 360 px.

A parent of a baby with no baby details saved (a baby added before #455, or by a consultant)
is asked the five questions when the app opens, without signing in again. After Save (also
with every question blank) neither parent is asked again; a consultant is never asked.
"Not now" (or the phone's back button) puts it off until the baby's next sleep day (from
07:00) or the next sign-in. With two babies, each is asked about by name, one after the
other. It never opens over a question about the log (§5), an invitation or offline.
Synthetic families only, made through the API.
"""

from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import (
    PASSWORD,
    TZ,
    App,
    Family,
    Person,
    assert_fits,
    days_ago_at,
    en,
    he,
    new_person,
)

LANGS = ["en", "he"]
SHEET = "#details-dialog"


def _t(lang: str, key: str, **values: object) -> str:
    return (en if lang == "en" else he)(key, **values)


def _saved_at(family: Family, baby_id: str | None = None) -> object:
    got = family.api.get(f"/api/babies/{baby_id or family.baby_id}/details")
    return got["saved_at"]


def _unasked_baby(family: Family, name: str) -> str:
    """Another baby of the family's parent, with no details saved; returns its id."""
    baby = family.api.post("/api/babies", json={"name": name, "timezone": str(TZ), "details": None})
    return str(baby["id"])


def _come_back(page: Page) -> None:
    """The app comes back to the front (the check runs again), and its requests end."""
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    page.wait_for_load_state("networkidle")


def _settled(page: Page) -> None:
    """Today is shown and the opening checks (status, questions, details) have answered."""
    expect(page.locator("#view-main")).to_be_visible()
    page.wait_for_load_state("networkidle")


def _forget_not_now(page: Page, baby_id: str) -> None:
    """Forget this phone's "Not now" for the baby (the app's key for it), as on the next
    sleep day, so the next check may ask again."""
    key = f"detailsLater:{baby_id}"
    page.wait_for_function(f"localStorage.getItem('{key}') !== null")  # "Not now" was kept
    page.evaluate(f"localStorage.removeItem('{key}')")


# True once the sheet's error line is the topmost element at its own centre and lies wholly
# above the sticky Save row (as tests/e2e/test_sheet_error_visible.py checks for the Add
# sheet, #411). Polled: the sheet scrolls to it smoothly.
ERROR_ON_SCREEN_JS = """() => {
  const err = document.getElementById("details-error");
  const row = document.querySelector("#details-form .sheet-actions");
  const r = err.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return err.textContent !== "" && !!hit && err.contains(hit)
    && r.bottom <= row.getBoundingClientRect().top;
}"""


def _sign_in(page: Page, person: Person) -> None:
    page.fill("#login-form input[name=email]", person.email)
    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")


@pytest.mark.parametrize("lang", LANGS)
def test_asked_on_opening_and_never_again_after_save(app: App, lang: str) -> None:
    family = app.new_family("Lior", details_saved=False)
    partner = app.auth.add(new_person("partner"))
    app.join(family, partner, "parent")
    page = app.open(family.parent, lang=lang)  # already signed in: no new sign-in

    sheet = page.locator(SHEET)
    expect(sheet).to_be_visible()
    expect(page.locator("#details-title")).to_have_text(
        _t(lang, "details.ask.title", baby="\u2068Lior\u2069")
    )
    expect(page.locator("#details-intro")).to_have_text(_t(lang, "details.ask.intro"))
    expect(page.locator("#details-cancel")).to_have_text(_t(lang, "prompt.notNow"))
    expect(page.locator("#details-form select[name=sex]")).to_have_value("")
    for target in ("#details-title", "#details-intro", "#details-cancel", f"{SHEET} [type=submit]"):
        assert_fits(page, target, f"tell us about the baby ({lang})")

    page.click(f"{SHEET} [type=submit]")  # every question left blank
    expect(sheet).to_be_hidden()
    expect(page.locator("#toast")).to_contain_text(_t(lang, "details.saved"))
    assert _saved_at(family) is not None

    page.reload()
    _settled(page)
    expect(sheet).to_be_hidden()
    other = app.open(partner, lang=lang)  # the other parent, on their phone
    _settled(other)
    expect(other.locator(SHEET)).to_be_hidden()

    # The usual sheet (More, Baby details) is still "About {baby}" with Cancel.
    page.click("#tab-more")
    page.click("#more-details")
    expect(page.locator("#details-title")).to_have_text(
        _t(lang, "details.title", baby="\u2068Lior\u2069")
    )
    expect(page.locator("#details-intro")).to_be_hidden()
    expect(page.locator("#details-cancel")).to_have_text(_t(lang, "common.cancel"))


def test_the_answers_typed_in_the_pop_up_are_saved(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    page = app.open(family.parent)
    expect(page.locator(SHEET)).to_be_visible()
    page.select_option("#details-form select[name=sex]", "girl")
    page.select_option("#details-form select[name=solids]", "no")
    page.click(f"{SHEET} [type=submit]")
    expect(page.locator(SHEET)).to_be_hidden()
    got = family.api.get(f"/api/babies/{family.baby_id}/details")
    assert (got["sex"], got["solids"], got["milk"]) == ("girl", False, None)


def test_a_consultant_is_never_asked(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    consultant = app.add_consultant(family)
    page = app.open(consultant, baby_id=family.baby_id)
    expect(page.locator("#view-clients")).to_be_visible()
    page.click(f'#client-list .client[data-id="{family.baby_id}"]')
    _settled(page)
    _come_back(page)
    expect(page.locator(SHEET)).to_be_hidden()
    assert _saved_at(family) is None


def test_not_now_waits_for_the_next_sleep_day(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    page = app.open(family.parent, clock=True)
    noon = days_ago_at(0, 12)
    page.clock.set_system_time(noon)
    sheet = page.locator(SHEET)
    expect(sheet).to_be_visible()
    page.click("#details-cancel")  # Not now
    expect(sheet).to_be_hidden()
    _come_back(page)
    expect(sheet).to_be_hidden()

    # After midnight it is still the same sleep day (until 07:00): a night waking isn't asked.
    page.clock.set_system_time(noon + timedelta(hours=18, minutes=30))  # 06:30 next morning
    _come_back(page)
    expect(sheet).to_be_hidden()
    page.clock.set_system_time(noon + timedelta(hours=19, minutes=30))  # 07:30
    _come_back(page)
    expect(sheet).to_be_visible()
    expect(page.locator("#details-title")).to_contain_text("Lior")
    assert _saved_at(family) is None


def test_the_back_button_is_not_now_and_a_new_sign_in_asks_again(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    page = app.open(family.parent)
    sheet = page.locator(SHEET)
    expect(sheet).to_be_visible()
    page.select_option("#details-form select[name=sex]", "boy")
    page.keyboard.press("Escape")  # what Android's back gesture does to an open dialog
    expect(sheet).to_be_hidden()
    expect(page.locator("#view-main")).to_be_visible()
    assert _saved_at(family) is None

    page.reload()  # opened again the same day: not asked
    _settled(page)
    expect(sheet).to_be_hidden()

    page.click("#tab-more")
    page.click("#more-account")
    page.click("#logout-btn")
    expect(page.locator("#view-auth")).to_be_visible()
    _sign_in(page, family.parent)
    expect(sheet).to_be_visible()
    expect(page.locator("#details-form select[name=sex]")).to_have_value("")


def test_two_babies_are_asked_one_after_the_other_by_name(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    second = _unasked_baby(family, "Maya")
    page = app.open(family.parent, baby_id=second)  # Maya is the baby on screen
    title = page.locator("#details-title")
    expect(page.locator(SHEET)).to_be_visible()
    expect(title).to_contain_text("Maya")  # the current baby first
    page.click("#details-cancel")
    expect(page.locator(SHEET)).to_be_visible()
    expect(title).to_contain_text("Lior")
    page.select_option("#details-form select[name=milk]", "formula")
    page.click(f"{SHEET} [type=submit]")
    expect(page.locator(SHEET)).to_be_hidden()
    assert family.api.get(f"/api/babies/{family.baby_id}/details")["milk"] == "formula"
    assert _saved_at(family, second) is None  # Maya: put off, not saved

    page.reload()
    _settled(page)
    expect(page.locator(SHEET)).to_be_hidden()


def test_it_waits_for_a_question_about_the_log(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    # Awake for 10 hours, longer than usual: "Did you forget to log a sleep?" (§5).
    now = datetime.now(UTC)
    family.api.add_sleep(family.baby_id, now - timedelta(hours=11), now - timedelta(hours=10))
    page = app.open(family.parent)
    expect(page.locator("#prompt-dialog")).to_be_visible()
    page.wait_for_load_state("networkidle")
    expect(page.locator(SHEET)).to_be_hidden()
    page.click("#prompt-no")
    expect(page.locator("#prompt-dialog")).to_be_hidden()
    _come_back(page)  # the next check, with the question answered
    expect(page.locator(SHEET)).to_be_visible()


def test_it_waits_for_an_open_sheet(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    page = app.open(family.parent)
    expect(page.locator(SHEET)).to_be_visible()
    page.click("#details-cancel")
    _forget_not_now(page, family.baby_id)
    page.click("#manual-btn")  # "Add a past sleep": a sheet open on Today
    expect(page.locator("#manual-dialog")).to_be_visible()
    _come_back(page)
    expect(page.locator(SHEET)).to_be_hidden()
    page.keyboard.press("Escape")
    expect(page.locator("#manual-dialog")).to_be_hidden()
    _come_back(page)
    expect(page.locator(SHEET)).to_be_visible()


def test_not_over_an_invitation(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    partner = app.auth.add(new_person("partner"))
    invite = family.api.post(
        f"/api/babies/{family.baby_id}/invitations", json={"email": partner.email, "role": "parent"}
    )
    page = app.open(partner, path=invite["link"].removeprefix(app.base_url))
    expect(page.locator("#view-invite")).to_be_visible()
    page.wait_for_load_state("networkidle")
    expect(page.locator(SHEET)).to_be_hidden()
    page.click("#invite-accept")
    # Joined: the next check, on Today, asks the new parent about the baby.
    expect(page.locator(SHEET)).to_be_visible()
    expect(page.locator("#details-title")).to_contain_text("Lior")


def test_offline_it_does_not_open_and_save_keeps_what_was_typed(app: App) -> None:
    family = app.new_family("Lior", details_saved=False)
    page = app.open(family.parent)
    expect(page.locator(SHEET)).to_be_visible()
    page.click("#details-cancel")
    _forget_not_now(page, family.baby_id)
    page.context.set_offline(True)
    _come_back(page)
    expect(page.locator(SHEET)).to_be_hidden()

    page.context.set_offline(False)
    _come_back(page)
    expect(page.locator(SHEET)).to_be_visible()
    page.fill("#details-form textarea[name=note]", "Typed while offline")
    page.context.set_offline(True)
    page.click(f"{SHEET} [type=submit]")
    expect(page.locator("#details-error")).to_have_text(en("details.err.offline"))
    page.wait_for_function(ERROR_ON_SCREEN_JS, timeout=3000)  # not behind the Save row
    expect(page.locator(SHEET)).to_be_visible()
    expect(page.locator("#details-form textarea[name=note]")).to_have_value("Typed while offline")
    assert _saved_at(family) is None
