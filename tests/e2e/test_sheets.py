"""The sheets in the browser (#314, slice 7 of the "Quiet night" redesign).

Each sheet has the drawings' shape: 28 px top corners, fields at least 52 px (48 px on Add
several), one filled violet button. With the keyboard open (a 360 x 480 phone), in Hebrew,
the sheet's Save or Send is on screen without scrolling. Add several's Back returns to the
screen it was opened from: Today from the add sheet, the log from the log's "more" menu
(#313). A consultant's sleep sheet
has the comment box and none of the parents' buttons.

The page's clock is pinned to 12:00 so these run in the day look, never night mode.
Synthetic family only.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, assert_fits, days_ago_at, show_log_day

# The sheet's sizes, in px: its top-left corner, and its shortest visible field.
SHAPE_JS = """(sel) => {
  const box = document.querySelector(sel);
  const fields = [...box.querySelectorAll("input, textarea, select")]
    .filter((el) => el.checkVisibility() && !["checkbox", "radio", "file"].includes(el.type));
  return {
    corner: parseFloat(getComputedStyle(box).borderTopLeftRadius),
    field: Math.min(...fields.map((el) => el.getBoundingClientRect().height)),
    primaries: [...box.querySelectorAll(".btn-primary")]
      .filter((el) => el.checkVisibility()).length,
  };
}"""

# Whether an element is wholly inside the viewport (the page itself not scrolled).
IN_VIEW_JS = """(el) => {
  const r = el.getBoundingClientRect();
  return r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth;
}"""


def _day(page: Page) -> None:
    page.clock.set_system_time(days_ago_at(0, 12))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")


def _family(app: App) -> Family:
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(4, 9), days_ago_at(4, 10))
    return family


def _shape(page: Page, sel: str, field: int = 52, corner: bool = True) -> None:
    got = page.evaluate(SHAPE_JS, sel)
    if corner:
        assert got["corner"] == 28, (sel, got)
    assert got["field"] >= field - 0.01, (sel, got)
    assert got["primaries"] == 1, (sel, got)


def _open_sleep(page: Page) -> None:
    page.click("#log-btn")
    show_log_day(page, days_ago_at(4, 9))
    page.locator("#view-log .entry").first.click()
    expect(page.locator("#sleep-dialog")).to_be_visible()


def test_each_sheet_has_the_drawings_shape(app: App) -> None:
    family = _family(app)
    page = app.open(family.parent, clock=True)
    _day(page)

    page.click("#earlier-btn")
    expect(page.locator("#when-dialog")).to_be_visible()
    _shape(page, "#when-dialog")
    page.click("#when-cancel")

    page.click("#manual-btn")
    expect(page.locator("#manual-dialog")).to_be_visible()
    _shape(page, "#manual-dialog")
    page.click("#manual-several")
    expect(page.locator("#view-bulk")).to_be_visible()
    _shape(page, "#view-bulk", field=48, corner=False)
    page.click("#bulk-back")
    expect(page.locator("#view-main")).to_be_visible()

    page.click("#today-notes")
    expect(page.locator("#notes-dialog")).to_be_visible()
    _shape(page, "#notes-dialog")
    page.click("#notes-close")

    _open_sleep(page)
    _shape(page, "#sleep-dialog")
    expect(page.locator("#sleep-kind")).to_have_text("Nap")
    page.click("#sleep-edit")
    expect(page.locator("#manual-dialog")).to_be_visible()
    page.click("#manual-delete")
    expect(page.locator("#delete-dialog")).to_be_visible()
    got = page.evaluate(SHAPE_JS, "#delete-dialog")
    assert got["corner"] == 28 and got["primaries"] == 0, got


def test_save_and_send_stay_on_screen_with_the_keyboard_open(app: App) -> None:
    """A 360 x 480 phone (the keyboard takes the rest), in Hebrew: each sheet's action is in
    the viewport without scrolling anything."""
    family = _family(app)
    page = app.open(family.parent, height=480, lang="he", clock=True)
    _day(page)

    def on_screen(sel: str) -> None:
        el = page.locator(sel)
        expect(el).to_be_visible()
        assert el.evaluate(IN_VIEW_JS), sel

    page.click("#earlier-btn")
    on_screen("#when-form button[type=submit]")
    page.click("#when-cancel")

    page.click("#manual-btn")
    on_screen("#manual-form button[type=submit]")
    page.click("#manual-several")
    for _ in range(3):
        page.click("#bulk-add")
    on_screen("#bulk-save")
    page.click("#bulk-back")

    page.click("#today-notes")
    on_screen("#notes-form button[type=submit]")
    page.click("#notes-close")

    _open_sleep(page)
    on_screen("#sleep-comment-form button[type=submit]")


def test_add_several_goes_back_to_today_from_the_add_sheet(app: App) -> None:
    family = _family(app)
    page = app.open(family.parent)
    page.click("#manual-btn")
    page.click("#manual-several")
    expect(page.locator("#view-bulk")).to_be_visible()
    page.click("#bulk-cancel")
    expect(page.locator("#view-main")).to_be_visible()


def test_add_several_goes_back_to_the_log_when_opened_there(app: App) -> None:
    """From the log's "more" menu (#313): ✕ and Cancel return to the log, on the same week."""
    family = _family(app)
    page = app.open(family.parent)
    page.click("#log-btn")
    show_log_day(page, days_ago_at(4, 9))
    week = page.locator("#log-week-range").inner_text()
    for close in ("#bulk-back", "#bulk-cancel"):
        page.click("#log-more")
        page.click("#log-bulk")
        expect(page.locator("#view-bulk")).to_be_visible()
        page.click(close)
        expect(page.locator("#view-log")).to_be_visible()
        expect(page.locator("#log-week-range")).to_have_text(week)


@pytest.mark.parametrize("lang", ["en", "he"])
def test_add_several_fits_a_small_phone_after_a_save(app: App, lang: str) -> None:
    """After Save all, the bottom row is Add more and View log (Cancel goes): no sideways
    scroll at 320 px."""
    family = _family(app)
    page = app.open(family.parent, width=320, lang=lang)
    page.click("#manual-btn")
    page.click("#manual-several")
    row = page.locator("#bulk-rows .bulk-row").first
    row.locator("[data-f=date]").fill(days_ago_at(2, 12).strftime("%Y-%m-%d"))
    row.locator("[data-f=start]").fill("13:00")
    row.locator("[data-f=end]").fill("14:00")
    page.click("#bulk-save")
    expect(page.locator("#bulk-done")).to_be_visible()
    expect(page.locator("#bulk-cancel")).to_be_hidden()
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")


def test_a_consultant_comments_but_cannot_edit(app: App) -> None:
    family = _family(app)
    consultant = app.add_consultant(family)
    page = app.open(consultant, clock=True)
    _day(page)
    page.get_by_text(family.baby_name).first.click()
    _open_sleep(page)
    expect(page.locator("#sleep-comment-form textarea")).to_be_visible()
    for el in ("#sleep-edit", "#sleep-edit-start", "#sleep-reopen"):
        expect(page.locator(el)).to_be_hidden()
    expect(page.locator("#sleep-kind")).to_have_text("Nap")


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
@pytest.mark.parametrize("who", ["parent", "consultant"])
def test_send_close_and_save_stay_inside_a_small_screen(
    app: App, who: str, width: int, lang: str
) -> None:
    """A sleep's sheet with a comment, Notes with a note, and Account's name Save: each
    button wholly on screen, nothing scrolls sideways (QA on #341)."""
    family = _family(app)
    consultant = app.add_consultant(family)
    person = family.parent if who == "parent" else consultant
    api = family.api if who == "parent" else app.api(consultant)
    api.post(f"/api/babies/{family.baby_id}/comments", json={"body": "A general note."})
    page = app.open(person, width=width, lang=lang)
    if who == "consultant":
        page.locator(f'.client[data-id="{family.baby_id}"]').click()

    _open_sleep(page)
    page.fill("#sleep-comment-form textarea", "Was she fed before this nap?")
    page.click("#sleep-comment-form button[type=submit]")
    expect(page.locator("#sleep-comments .bubble")).to_have_count(1)
    for sel in ("#sleep-comment-form button[type=submit]", "#sleep-close"):
        assert_fits(page, sel, "sleep")
    page.click("#sleep-close")

    page.click("#tab-more")
    page.click("#more-notes")
    expect(page.locator("#notes-thread .bubble")).to_have_count(1)
    for sel in ("#notes-form button[type=submit]", "#notes-close"):
        assert_fits(page, sel, "notes")
    page.click("#notes-close")

    page.click("#more-account")
    assert_fits(page, "#name-form button[type=submit]", "account")


def _color(page: Page, sel: str) -> str:
    return str(page.locator(sel).evaluate("(el) => getComputedStyle(el).color"))


@pytest.mark.parametrize("lang", ["en", "he"])
def test_add_several_long_sleep_question_is_amber_and_duplicates_say_nothing_new(
    app: App, lang: str
) -> None:
    """#164: "Is this right?" under the buttons is amber like the row, not red; a batch of
    duplicates only says "Nothing new to add", never "Added 0 sleeps"."""
    family = _family(app)
    page = app.open(family.parent, width=360, lang=lang)
    _day(page)
    page.click("#manual-btn")
    page.click("#manual-several")
    row = page.locator("#bulk-rows .bulk-row").first
    row.locator("[data-f=date]").fill(days_ago_at(2, 12).strftime("%Y-%m-%d"))
    row.locator("[data-f=start]").fill("14:30")
    row.locator("[data-f=end]").fill("14:15")
    page.click("#bulk-save")
    expect(page.locator(".bulk-warning")).to_be_visible()
    expect(page.locator("#bulk-error")).not_to_be_empty()
    expect(page.locator("#bulk-error")).to_have_attribute("role", "alert")
    assert _color(page, "#bulk-error") == _color(page, ".bulk-warning")

    # The same nap as the one already logged: a duplicate only.
    row.locator("[data-f=date]").fill(days_ago_at(4, 12).strftime("%Y-%m-%d"))
    row.locator("[data-f=start]").fill("09:00")
    row.locator("[data-f=end]").fill("10:00")
    page.click("#bulk-save")
    summary = page.locator("#bulk-summary")
    expect(summary).to_be_visible()
    if lang == "en":
        expect(summary).to_have_text("Nothing new to add: 1 duplicate skipped.")
    expect(summary).not_to_contain_text("0")
    assert not app.page_errors, app.page_errors


def test_add_several_spring_gap_time_says_it_does_not_exist(app: App) -> None:
    """#164: 02:30 -> 03:15 on Jerusalem's spring-forward night (27 Mar 2026): 02:30 doesn't
    exist, so the row says so instead of "The wake-up must be after the sleep started"."""
    family = _family(app)
    page = app.open(family.parent, width=360)
    page.click("#manual-btn")
    page.click("#manual-several")
    row = page.locator("#bulk-rows .bulk-row").first
    row.locator("[data-f=date]").fill("2026-03-27")
    row.locator("[data-f=start]").fill("02:30")
    row.locator("[data-f=end]").fill("03:15")
    page.click("#bulk-save")
    expect(row.locator(".bulk-problem")).to_have_text(
        "This time doesn't exist on the baby's clock (the clocks moved forward)."
    )
    assert not app.page_errors, app.page_errors
