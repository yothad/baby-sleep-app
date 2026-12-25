"""The More screen and Today's top line in the browser (#310, slice 3 of PRD 0002 "Quiet night").

* A parent with two babies taps More: each row opens its sheet or screen (family, notes,
  weekly summary, both downloads, account); choosing the other baby lands on Today with that
  baby's name and state; Add a baby has a Back to More.
* The Notes number (on Today's top line and on More) counts the unread comments in the
  general notes only: a comment on a sleep doesn't raise it, opening Notes clears it.
* A consultant's More has "My families" (back to the list) and no babies.
* At 320 and 360 px, in English and Hebrew: nothing wider than the screen, every row at least
  44 px tall.

Synthetic families only. Sleeps are 4 days back, so none of Today's questions (#30) opens.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, Person, days_ago_at, en, he, new_person

AWAKE = en("main.awake")  # "Awake", from GET /sleep/status

# Each visible button or link on More (and the tabs): its box, and whether its text is cut.
BOXES_JS = """(sel) => [...document.querySelectorAll(sel)]
  .filter((b) => b.checkVisibility())
  .map((b) => { const r = b.getBoundingClientRect();
    return { id: b.id || b.textContent.trim(), left: r.left, right: r.right,
             height: r.height }; })"""


def _current_tab(page: Page) -> list[str]:
    ids: list[str] = page.locator('#tabbar [aria-current="page"]').evaluate_all(
        "els => els.map(e => e.id)"
    )
    return ids


def _open_more(page: Page) -> None:
    page.click("#tab-more")
    expect(page.locator("#view-more")).to_be_visible()
    assert _current_tab(page) == ["tab-more"]


def _comment(app: App, who: Person, family: Family, body: str, sleep_id: str | None) -> None:
    payload = {"body": body, **({"sleep_session_id": sleep_id} if sleep_id else {})}
    app.api(who).post(f"/api/babies/{family.baby_id}/comments", json=payload)


def _check_fits(page: Page, where: str) -> None:
    """Nothing wider than the phone; every row, button and tab at least 44 px tall."""
    width = page.evaluate("innerWidth")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), where
    boxes = page.evaluate(BOXES_JS, "#view-more button, #view-more a, #tabbar button")
    assert boxes, where
    for b in boxes:
        assert b["left"] >= -0.5 and b["right"] <= width + 0.5, (where, b)
        assert b["height"] >= 44 - 0.01, (where, b)


def test_parent_more_rows_open_their_sheets(app: App) -> None:
    family = app.new_family("First Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    page = app.open(family.parent)
    expect(page.locator("#today-baby")).to_have_text("First Baby")
    _open_more(page)
    expect(page.locator("#tabbar")).to_be_visible()
    # A parent sees the babies and Add a baby, not the consultant's "My families".
    expect(page.locator("#baby-list")).to_be_visible()
    expect(page.locator("#more-add-baby")).to_be_visible()
    expect(page.locator("#more-families")).to_be_hidden()

    page.click("#family-btn")
    expect(page.locator("#family-dialog")).to_be_visible()
    page.click("#family-close")
    page.click("#more-notes")
    expect(page.locator("#notes-dialog")).to_be_visible()
    page.click("#notes-close")
    page.click("#more-account")
    expect(page.locator("#account-dialog")).to_be_visible()
    page.click("#account-close")

    with page.expect_download() as got:
        page.click("#export-csv-btn")
    assert got.value.suggested_filename.endswith(".csv")
    expect(page.locator("#toast")).to_have_text(en("log.csvDownloaded"))
    with page.expect_download() as got:
        page.click("#export-btn")
    assert got.value.suggested_filename.endswith(".xlsx")
    expect(page.locator("#toast")).to_have_text(en("log.excelDownloaded"))

    # The weekly summary has no tabs; its Back returns to More.
    page.click("#weekly-btn")
    expect(page.locator("#view-summary")).to_be_visible()
    expect(page.locator("#tabbar")).to_be_hidden()
    page.click("#weekly-back")
    expect(page.locator("#view-more")).to_be_visible()
    assert _current_tab(page) == ["tab-more"]


def test_parent_switches_baby_from_more(app: App) -> None:
    family = app.new_family("First Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    second = family.api.post(
        "/api/babies",
        json={"name": "Second Baby", "timezone": "Asia/Jerusalem", "birth_date": "2026-05-01"},
    )
    # Each baby's own state: awake since 14:30 and since 09:00, four days ago (so the line
    # also names that day, #222; only the time is checked here).
    family.api.add_sleep(second["id"], days_ago_at(4, 8), days_ago_at(4, 9))
    page = app.open(family.parent, baby_id=family.baby_id)
    expect(page.locator("#status-label")).to_have_text(AWAKE)
    expect(page.locator("#status-since")).to_contain_text("14:30")
    _open_more(page)

    babies = page.locator("#baby-list button")
    expect(babies).to_have_count(2)
    current = page.locator('#baby-list [aria-current="true"]')
    expect(current).to_have_count(1)
    expect(current).to_contain_text("First Baby")
    # The age only where a birth date is known.
    expect(babies.filter(has_text="Second Baby")).to_contain_text(
        en("more.ageMonths", n="").strip()
    )
    expect(babies.filter(has_text="First Baby")).not_to_contain_text("·")

    babies.filter(has_text="Second Baby").click()
    expect(page.locator("#view-main")).to_be_visible()
    assert _current_tab(page) == ["tab-today"]
    expect(page.locator("#today-baby")).to_have_text("Second Baby")
    expect(page.locator("#status-label")).to_have_text(AWAKE)
    expect(page.locator("#status-since")).to_contain_text("09:00")
    page.click("#log-btn")
    expect(page.locator("#log-baby")).to_have_text("Second Baby")
    _open_more(page)
    expect(page.locator('#baby-list [aria-current="true"]')).to_contain_text("Second Baby")

    # Add a baby, then Back: still on More, nothing added.
    page.click("#more-add-baby")
    expect(page.locator("#view-add-baby")).to_be_visible()
    page.click("#add-baby-back")
    expect(page.locator("#view-more")).to_be_visible()
    expect(babies).to_have_count(2)

    # Add a baby for real: the new one is current on Today.
    page.click("#more-add-baby")
    page.fill("#add-baby-form input[name=name]", "Third Baby")
    page.click("#add-baby-form button[type=submit]")
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#today-baby")).to_have_text("Third Baby")


def test_first_baby_screen_has_no_back(app: App) -> None:
    parent = app.auth.add(new_person("parent"))
    page = app.open(parent)
    expect(page.locator("#view-add-baby")).to_be_visible()
    expect(page.locator("#add-baby-back")).to_be_hidden()


def test_notes_number_counts_general_notes_only(app: App) -> None:
    family = app.new_family("Noa")
    consultant = app.add_consultant(family)
    sleep = family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    _comment(app, consultant, family, "Plan for this week", None)
    _comment(app, consultant, family, "Bedtime 19:00", None)
    _comment(app, consultant, family, "Was she fed?", str(sleep["id"]))

    page = app.open(family.parent)
    count = page.locator("#today-notes .notes-count")
    expect(page.locator("#today-notes")).to_contain_text(en("notes.title"))
    expect(count).to_have_text("2")  # the sleep's comment isn't counted
    expect(page.locator("#today-notes")).to_have_attribute("aria-label", en("more.notesNew", n=2))
    # The "n new comments" box still counts all threads.
    expect(page.locator("#unread-main .unread-head strong")).to_contain_text(
        en("unread.count", n=3)
    )
    _open_more(page)
    expect(page.locator("#more-notes .notes-count")).to_have_text("2")

    # A new comment on a sleep doesn't raise it.
    _comment(app, consultant, family, "And this one?", str(sleep["id"]))
    page.click("#tab-today")
    expect(page.locator("#unread-main .unread-head strong")).to_contain_text(
        en("unread.count", n=4)
    )
    expect(count).to_have_text("2")

    # Opening Notes clears it, on Today and on More.
    page.click("#today-notes")
    expect(page.locator("#notes-dialog")).to_be_visible()
    expect(page.locator("#notes-thread")).to_contain_text("Bedtime 19:00")
    expect(count).to_be_hidden()
    page.click("#notes-close")
    _open_more(page)
    expect(page.locator("#more-notes .notes-count")).to_be_hidden()
    expect(page.locator("#more-notes")).not_to_have_attribute(
        "aria-label", en("more.notesNew", n=2)
    )


def test_consultant_more_has_my_families_and_no_babies(app: App) -> None:
    family = app.new_family("Read Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    consultant = app.add_consultant(family)
    page = app.open(consultant)
    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    expect(page.locator("#today-baby")).to_have_text("Read Baby")
    _open_more(page)
    expect(page.locator("#more-families")).to_be_visible()
    expect(page.locator("#more-families")).to_contain_text(en("clients.title"))
    expect(page.locator("#baby-list")).to_be_hidden()
    expect(page.locator("#more-add-baby")).to_be_hidden()
    for row in ("#family-btn", "#more-notes", "#weekly-btn", "#export-btn", "#export-csv-btn"):
        expect(page.locator(row)).to_be_visible()
    with page.expect_download() as got:
        page.click("#export-csv-btn")
    assert got.value.suggested_filename.endswith(".csv")

    page.click("#more-families")
    expect(page.locator("#view-clients")).to_be_visible()
    expect(page.locator("#tabbar")).to_be_hidden()


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_more_fits_a_small_phone(app: App, lang: str, width: int) -> None:
    family = app.new_family("A baby with a rather long name for a small phone")
    family.api.post(
        "/api/babies",
        json={"name": "נועה", "timezone": "Asia/Jerusalem", "birth_date": "2026-11-20"},
    )
    consultant = app.add_consultant(family)
    _comment(app, consultant, family, "Plan for this week", None)
    page = app.open(family.parent, width=width, lang=lang, baby_id=family.baby_id)
    expect(page.locator("#today-notes .notes-count")).to_have_text("1")
    words = he if lang == "he" else en
    expect(page.locator("#today-notes")).to_contain_text(words("notes.title"))
    if lang == "he":  # a Latin name (dir="auto") stays on the Hebrew page's side
        expect(page.locator("#today-baby")).to_have_css("text-align", "right")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "today"
    notes = page.locator("#today-notes").bounding_box()
    assert notes and notes["height"] >= 44 - 0.01 and notes["x"] + notes["width"] <= width + 0.5
    _open_more(page)
    expect(page.locator("#more-add-baby .more-text")).to_have_text(words("more.addBaby"))
    _check_fits(page, f"parent {lang} {width}")
    page.click("#log-btn")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), "log"

    cons = app.open(consultant, width=width, lang=lang)
    cons.locator(f'.client[data-id="{family.baby_id}"]').click()
    expect(cons.locator("#view-main")).to_be_visible()
    assert cons.evaluate("document.documentElement.scrollWidth <= innerWidth"), "consultant today"
    _open_more(cons)
    _check_fits(cons, f"consultant {lang} {width}")
