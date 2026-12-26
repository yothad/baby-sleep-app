"""The Add / Edit sheet asks "Is this right?" before saving a very long sleep (#236).

A wrong day or year in the picker made a 34-hour (or a year-long) sleep, saved at once with no
question, while "Add several" asks for any row over 16 h (``tuning.BULK_LONG_SLEEP_MIN``). The
sheet now asks the same question by the same number; a second Save with the same times saves
it as it is. An edit asks only when it changes the times. The exact rules (16 h 00 m saves at
once, other times ask again, "Add it") are in ``tests/js/manual_sheet.test.cjs``; these run the
real screens and the real server.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

from playwright.sync_api import Page, expect

from tests.e2e.harness import (
    App,
    Family,
    assert_fits,
    days_ago_at,
    en,
    fmt_dur,
    he,
    local_input,
    show_log_day,
)

SAVE = "#manual-form button[type=submit]"


def _hours_after(start: datetime, hours: int) -> datetime:
    """``hours`` real hours after ``start``. Added in UTC: on the baby's clock Python adds wall
    hours, so across a daylight-saving change "16 h later" would really be 15 or 17 h."""
    return start.astimezone(UTC) + timedelta(hours=hours)


def _real_minutes(start: datetime, end: datetime) -> int:
    """The real minutes between two times on the baby's clock (in UTC, for the same reason)."""
    return int((end.astimezone(UTC) - start.astimezone(UTC)).total_seconds() // 60)


def _assert_not_hidden_by_save(page: Page) -> None:
    """The question line is on screen and above the sticky Save row (#236): the sheet is
    taller than the phone, and a line left under the note would sit behind Save, so the tap
    would look like it did nothing. Polled: the sheet scrolls to it smoothly."""
    expect(page.locator("#manual-error")).to_be_in_viewport(ratio=1)
    above = """() => document.getElementById("manual-error").getBoundingClientRect().bottom
        <= document.querySelector("#manual-form .sheet-actions").getBoundingClientRect().top"""
    page.wait_for_function(above)


def test_add_sheet_asks_before_saving_a_very_long_sleep(app: App) -> None:
    """QA's test from the issue: 20:00 three days ago to 06:00 yesterday (34 h) isn't saved
    on the first Save; the sheet stays open with the question. The second Save saves it."""
    family = app.new_family()
    page = app.open(family.parent)
    start, end = days_ago_at(3, 20), days_ago_at(1, 6)
    # 34 h, but 33 or 35 h on the nights of a daylight-saving change: the app counts real time.
    minutes = _real_minutes(start, end)
    page.click("#manual-btn")
    page.fill("#manual-form input[name=start_at]", local_input(start))
    page.fill("#manual-form input[name=end_at]", local_input(end))
    page.click(SAVE)
    question = f"{en('bulk.warn.long', dur=fmt_dur(minutes))} {en('manual.err.checkLong')}"
    expect(page.locator("#manual-error")).to_have_text(question)
    expect(page.locator("#manual-error")).to_have_class("error is-warning")
    # The sheet is taller than the 360 x 780 screen: the question is brought into view, not
    # left under the note behind the sticky Save, so the tap doesn't look like it did nothing.
    _assert_not_hidden_by_save(page)
    page.wait_for_timeout(500)  # let a save land, if there were one
    expect(page.locator("#manual-dialog")).to_be_visible()
    assert family.api.sleeps(family.baby_id) == []

    with page.expect_response("**/sleep") as saved:
        page.click(SAVE)
    assert saved.value.status == 201
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.added"))
    [sleep] = family.api.sleeps(family.baby_id)
    assert sleep["duration_minutes"] == minutes

    # The log shows it.
    page.click("#log-btn")
    show_log_day(page, start)
    expect(page.locator(f'.entry[data-id="{sleep["id"]}"] .dur')).to_contain_text(
        en("dur.hm", h=minutes // 60, m=f"{minutes % 60:02d}")
    )


def test_exactly_16_hours_saves_at_once(app: App) -> None:
    """16 h 00 m is the limit itself: saved on the first Save, no question."""
    family = app.new_family()
    page = app.open(family.parent)
    start = days_ago_at(3, 14)
    page.click("#manual-btn")
    page.fill("#manual-form input[name=start_at]", local_input(start))
    page.fill("#manual-form input[name=end_at]", local_input(_hours_after(start, 16)))
    page.click(SAVE)
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.added"))
    [sleep] = family.api.sleeps(family.baby_id)
    assert sleep["duration_minutes"] == 16 * 60


def _open_edit(
    app: App, start_days: int, hours: int, lang: str = "en"
) -> tuple[Family, Page, datetime, Any]:
    """A family with one sleep of ``hours`` from 19:00 ``start_days`` ago, and its Edit sheet."""
    family = app.new_family()
    start = days_ago_at(start_days, 19)
    sleep = family.api.add_sleep(family.baby_id, start, _hours_after(start, hours))
    family.skip_log_questions()
    page = app.open(family.parent, lang=lang)
    page.click("#log-btn")
    show_log_day(page, start)
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    page.click("#sleep-edit")
    expect(page.locator("#manual-dialog")).to_be_visible()
    return family, page, start, sleep


def test_edit_to_20_hours_asks(app: App) -> None:
    """Edit: a 2 h sleep's wake-up moved to 20 h after the start asks; the second Save saves."""
    family, page, start, _ = _open_edit(app, 4, 2)
    page.fill("#manual-form input[name=end_at]", local_input(_hours_after(start, 20)))
    page.click(SAVE)
    expect(page.locator("#manual-error")).to_contain_text(
        en("bulk.warn.long", dur=fmt_dur(20 * 60))
    )
    [unchanged] = family.api.sleeps(family.baby_id)
    assert unchanged["duration_minutes"] == 2 * 60
    page.click(SAVE)
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.updated"))
    [saved] = family.api.sleeps(family.baby_id)
    assert saved["duration_minutes"] == 20 * 60


def test_note_only_edit_of_a_17_hour_sleep_saves_at_once(app: App) -> None:
    """The times are the sleep's own: a note-only edit doesn't ask again."""
    family, page, _, _ = _open_edit(app, 4, 17)
    page.fill("#manual-form textarea[name=notes]", "a long one")
    page.click(SAVE)
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.updated"))
    [saved] = family.api.sleeps(family.baby_id)
    assert saved["notes"] == "a long one"
    assert saved["duration_minutes"] == 17 * 60


def test_the_question_fits_the_sheet_at_360_px_in_hebrew(app: App) -> None:
    """The question, Save and Delete stay inside a 360 px screen in Hebrew (right to left)."""
    _, page, start, _ = _open_edit(app, 4, 2, lang="he")
    page.fill("#manual-form input[name=end_at]", local_input(_hours_after(start, 34)))
    page.click(SAVE)
    question = f"{he('bulk.warn.long', dur=fmt_dur(34 * 60, 'he'))} {he('manual.err.checkLong')}"
    expect(page.locator("#manual-error")).to_have_text(question)
    _assert_not_hidden_by_save(page)
    for target in ("#manual-error", SAVE, "#manual-delete"):
        assert_fits(page, target, "he 360 px")
