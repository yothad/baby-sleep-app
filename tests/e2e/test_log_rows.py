"""The log's rows and header in the browser (#313, slice 6 of PRD 0002 "Quiet night"; #92).

* One row per sleep, divided by hairlines (no cards), at least 52 px tall: the time range,
  "nap" or "night", the comment count with a line icon, the duration. A tap opens the sleep's
  sheet, where "added manually" now is (it left the row).
* Each shown day's header: the day's total, which equals ``/stats?days=30``
  ``total_sleep_min`` on every complete day (#92: the sum of each sleep's ``whole_minutes``),
  and its night's wakings, equal to ``night_wakings`` (left out at 0 or while unknown).
* At the top: "+" (the add sheet), Weekly summary (Back returns to the log), Notes with the
  unread count, and a "more" menu with add several, import and both downloads. A consultant
  gets no "+", add several or import; the downloads stay.
* English and Hebrew at 320 and 360 px: nothing wider than the phone, every control 44 px.

The QA seed family (31 days of synthetic sleeps) and fresh synthetic families only.
"""

from datetime import timedelta
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, days_ago_at, en, fmt_dur, he, show_log_day
from tests.e2e.test_log_week import QA_CONSULTANT, QA_PARENT, _open_log, _today
from tests.e2e.test_quiet_night_day import _check as _check_finger_sized

# Every shown day's header as drawn: [data-day, name, total, wakings].
HEADERS_JS = """() => [...document.querySelectorAll("#log-list section.day")].map((s) => [
  s.dataset.day, s.querySelector(".day-name").textContent.trim(),
  s.querySelector(".day-total")?.textContent.trim() ?? "",
  s.querySelector(".day-wakings")?.textContent.trim() ?? ""])"""

# Each row: [height, border-top width, border-top style, background, text].
ROWS_JS = """() => [...document.querySelectorAll("#log-list .entry")].map((e) => {
  const cs = getComputedStyle(e);
  return [e.getBoundingClientRect().height, cs.borderTopWidth, cs.borderTopStyle,
          getComputedStyle(e.parentElement).backgroundColor, e.textContent];
})"""


def _wakings_text(n: int) -> str:
    return en("today.wakings.one") if n == 1 else en("today.wakings", n=n)


def _check_headers_against_stats(page: Page, daily: dict[str, dict[str, Any]]) -> int:
    """Tap each day of the week on screen; its header must equal its /stats row. Returns how
    many complete days were compared."""
    compared = 0
    for day in page.locator("#log-week .log-day").evaluate_all(
        "els => els.map(e => e.dataset.day)"
    ):
        page.locator(f'#log-week .log-day[data-day="{day}"]').click()
        page.locator(f'#log-list section.day[data-day="{day}"]').wait_for()
        [(shown_day, name, total, wakings)] = page.evaluate(HEADERS_JS)
        assert shown_day == day and name
        row = daily.get(day)
        if row is None or row["night_sleep_min"] is None:
            continue  # today, or a night still running: not complete
        assert total == fmt_dur(row["total_sleep_min"]), (day, total, row)
        n = row["night_wakings"]
        assert wakings == (_wakings_text(n) if n else ""), (day, wakings, n)
        compared += 1
    return compared


def test_day_headers_equal_the_stats(app: App, qa_seed: dict[str, Any]) -> None:
    """#92's browser check: every complete day's total and wakings = GET /stats?days=30."""
    parent = app.auth.people[QA_PARENT]
    baby_id = qa_seed["babies"]["full"]
    page = app.open(parent)
    _open_log(page)
    stats = app.api(parent).get(f"/api/babies/{baby_id}/stats", params={"days": 30})
    daily = {d["date"]: d for d in stats["daily"]}
    compared = _check_headers_against_stats(page, daily)
    page.click("#log-prev-week")
    expect(page.locator("#log-week .log-day").first).to_have_attribute(
        "data-day", (_today() - timedelta(days=7)).isoformat()
    )
    compared += _check_headers_against_stats(page, daily)
    assert compared >= 10, compared
    assert any(d["night_wakings"] for d in daily.values()), "the seed has nights with wakings"


def test_rows_are_hairline_rows_that_open_the_sheet(app: App) -> None:
    family = app.new_family("Rows Baby")
    night = family.api.add_sleep(family.baby_id, days_ago_at(3, 19, 30), days_ago_at(2, 6, 15))
    nap = family.api.add_sleep(family.baby_id, days_ago_at(2, 9), days_ago_at(2, 10, 30))
    for body in ("Slept well.", "Woke once."):
        family.api.post(
            f"/api/babies/{family.baby_id}/comments",
            json={"body": body, "sleep_session_id": nap["id"]},
        )
    page = app.open(family.parent)
    _open_log(page)
    show_log_day(page, days_ago_at(2, 9))  # the nap's day; the night is the day before's
    nap_row = page.locator(f'.entry[data-id="{nap["id"]}"]')
    expect(nap_row.locator(".kind")).to_have_text(en("log.nap"))
    expect(nap_row.locator(".comments")).to_have_text("2")
    expect(nap_row.locator(".comments svg")).to_have_attribute("aria-hidden", "true")
    expect(nap_row.locator(".comments")).to_have_attribute("aria-label", en("log.comments", n=2))
    expect(nap_row.locator(".dur")).to_have_text(fmt_dur(90))
    expect(nap_row).not_to_contain_text(en("log.addedManually"))
    for height, width, style, background, text in page.evaluate(ROWS_JS):
        assert height >= 52 - 0.01, (height, text)
        assert (width, style) == ("1px", "solid"), text
        assert background == "rgba(0, 0, 0, 0)", "rows, not a card"
        assert "💬" not in text
    show_log_day(page, days_ago_at(3, 19, 30))
    night_row = page.locator(f'.entry[data-id="{night["id"]}"]')
    expect(night_row.locator(".kind")).to_have_text(en("log.night"))
    expect(night_row.locator(".comments")).to_have_count(0)
    # The header: name, the day's total (10h 45m night).
    [(_, _, total, wakings)] = page.evaluate(HEADERS_JS)
    assert total == fmt_dur(645) and wakings == ""
    # A tap opens the sheet; "added manually" is there.
    night_row.click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    expect(page.locator("#sleep-sub")).to_contain_text(en("log.addedManually"))


def test_add_menu_and_notes_count(app: App) -> None:
    family = app.new_family("Menu Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10))
    consultant = app.add_consultant(family)
    app.api(consultant).post(f"/api/babies/{family.baby_id}/comments", json={"body": "Hello."})
    page = app.open(family.parent)
    _open_log(page)
    expect(page.locator("#notes-btn .notes-count")).to_have_text("1")
    # "+": the add sheet.
    page.click("#log-add")
    expect(page.locator("#manual-dialog")).to_be_visible()
    page.click("#manual-cancel")
    # The menu opens and closes (Escape, a tap outside).
    menu = page.locator("#log-menu")
    expect(menu).to_be_hidden()
    page.click("#log-more")
    expect(page.locator("#log-more")).to_have_attribute("aria-expanded", "true")
    expect(menu).to_be_visible()
    page.keyboard.press("Escape")
    expect(menu).to_be_hidden()
    expect(page.locator("#log-more")).to_have_attribute("aria-expanded", "false")
    page.click("#log-more")
    page.click("#log-week-range")
    expect(menu).to_be_hidden()
    # Both downloads.
    for item, ext in (("#log-excel", ".xlsx"), ("#log-csv", ".csv")):
        page.click("#log-more")
        with page.expect_download() as dl:
            page.click(item)
        assert dl.value.suggested_filename.endswith(ext)
        expect(menu).to_be_hidden()
    # Import: the file picker.
    page.click("#log-more")
    with page.expect_file_chooser() as chooser:
        page.click("#log-import")
    assert chooser.value.element.get_attribute("id") == "import-file"
    # Add several.
    page.click("#log-more")
    page.click("#log-bulk")
    expect(page.locator("#view-bulk")).to_be_visible()


def test_weekly_summary_goes_back_where_it_was_opened(app: App) -> None:
    family = app.new_family("Weekly Back Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(10, 9), days_ago_at(10, 10))
    page = app.open(family.parent)
    _open_log(page)
    page.click("#log-prev-week")
    first = (_today() - timedelta(days=7)).isoformat()
    expect(page.locator("#log-week .log-day").first).to_have_attribute("data-day", first)
    week = page.locator("#log-week-range").text_content()
    page.click("#log-weekly")
    expect(page.locator("#view-summary")).to_be_visible()
    page.click("#weekly-back")
    expect(page.locator("#view-log")).to_be_visible()
    expect(page.locator("#log-week .log-day").first).to_have_attribute("data-day", first)
    expect(page.locator("#log-week-range")).to_have_text(week or "")
    page.click("#tab-more")
    page.click("#weekly-btn")
    expect(page.locator("#view-summary")).to_be_visible()
    page.click("#weekly-back")
    expect(page.locator("#view-more")).to_be_visible()


def test_consultant_gets_no_add_bulk_or_import(app: App, qa_seed: dict[str, Any]) -> None:
    baby_id = qa_seed["babies"]["full"]
    page = app.open(app.auth.people[QA_CONSULTANT])
    page.locator(f'.client[data-id="{baby_id}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    _open_log(page)
    expect(page.locator("#log-add")).to_be_hidden()
    expect(page.locator("#log-weekly")).to_be_visible()
    expect(page.locator("#notes-btn")).to_be_visible()
    page.click("#log-more")
    expect(page.locator("#log-bulk")).to_be_hidden()
    expect(page.locator("#log-import")).to_be_hidden()
    expect(page.locator("#log-excel")).to_be_visible()
    expect(page.locator("#log-csv")).to_be_visible()


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_the_log_fits_small_phones_in_both_languages(app: App, lang: str, width: int) -> None:
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(2, 19, 30), days_ago_at(1, 6, 15))
    nap = family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10, 30))
    family.api.post(
        f"/api/babies/{family.baby_id}/comments",
        json={"body": "Ok.", "sleep_session_id": nap["id"]},
    )
    family.skip_log_questions()  # at any hour: no question (#30) over the page
    page = app.open(family.parent, width=width, lang=lang)
    page.click("#log-btn")
    expect(page.locator("#log-list .entry").first).to_be_visible()
    _check_finger_sized(page, f"log {lang} {width}")
    t = en if lang == "en" else he
    expect(page.locator(f'.entry[data-id="{nap["id"]}"] .kind')).to_have_text(t("log.nap"))
    page.click("#log-more")
    expect(page.locator("#log-menu")).to_be_visible()
    _check_finger_sized(page, f"log menu {lang} {width}")
    for el in ("#log-menu", "#log-more", "#log-add", "#log-weekly", "#notes-btn"):
        box = page.locator(el).bounding_box()
        assert box and box["x"] >= -0.5 and box["x"] + box["width"] <= width + 0.5, (el, box)
    for box in page.locator("#log-list .entry").evaluate_all(
        "els => els.map(e => e.getBoundingClientRect().toJSON())"
    ):
        assert box["left"] >= -0.5 and box["right"] <= width + 0.5, box
