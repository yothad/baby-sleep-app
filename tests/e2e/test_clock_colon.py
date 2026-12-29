"""Clock times always have a colon, "20:05", never "20.05" (Yotam, 29 Dec).

Some phones' locale data writes a dot between the hour and the minutes. Chromium's Hebrew
writes a colon, so a phone set to Finnish stands in for such a phone: its Chromium writes
"20.05", and the app's English uses the phone's own clock format. The log's row, Today's
"since" line and a comment's time are checked, in English and Hebrew, at 360 px.

A fresh synthetic family only.
"""

import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, days_ago_at, show_log_day
from tests.e2e.test_log_week import _open_log

# "20.05", but not a Finnish date ("27.12." or "27.12.2026").
DOT_TIME = re.compile(r"(?<![\d.])\d{1,2}\.\d{2}(?![\d.])")


def _no_dot_time(page: Page, selector: str) -> str:
    text = page.locator(selector).inner_text()
    assert not DOT_TIME.search(text), (selector, text)
    return text


@pytest.mark.e2e
@pytest.mark.parametrize("lang", ["en", "he"])
def test_hours_have_a_colon_on_a_phone_whose_locale_writes_a_dot(app: App, lang: str) -> None:
    family = app.new_family("Dot Baby")
    nap = family.api.add_sleep(family.baby_id, days_ago_at(2, 9, 5), days_ago_at(2, 10, 40))
    family.api.add_sleep(family.baby_id, days_ago_at(2, 20, 5), days_ago_at(1, 6, 40))
    family.api.post(
        f"/api/babies/{family.baby_id}/comments",
        json={"body": "Fine.", "sleep_session_id": nap["id"]},
    )
    page = app.open(family.parent, lang=lang, locale="fi-FI")
    # Today: "since 06:40" (or with its day).
    expect(page.locator("#status-since")).to_contain_text("06:40")
    _no_dot_time(page, "#view-main")
    page.screenshot(path=f"test-results/clock-colon-today-{lang}-360.png")
    _open_log(page)
    show_log_day(page, days_ago_at(2, 9, 5))
    row = page.locator(f'.entry[data-id="{nap["id"]}"]')
    expect(row).to_contain_text("09:05")
    expect(row).to_contain_text("10:40")
    _no_dot_time(page, "#log-list")
    page.screenshot(path=f"test-results/clock-colon-log-{lang}-360.png")
    row.click()
    # A comment's time ("29 Dec, 21:47").
    expect(page.locator("#sleep-comments .bubble .who")).to_be_visible()
    _no_dot_time(page, "#sleep-comments")
    page.screenshot(path=f"test-results/clock-colon-comment-{lang}-360.png")
