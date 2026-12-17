"""The log sheet's "Still asleep: reopen" button, at 360 px (#175).

The button is shown only where the server's ``can_reopen`` says the reopen will be accepted:
not on a sleep past its automatic stop time, but still on a wake-up tapped by mistake a few
minutes ago. A reopen refused on a stale screen shows a translated message, in English and
Hebrew, never the server's English. Synthetic families only.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import STATIC, App, Family, days_ago_at, show_log_sleep

_LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    for lang in ("en", "he")
}


def _open_row(app: App, family: Family, sleep_id: str, lang: str) -> Page:
    """The app at 360 px in ``lang``, on the log, with the sheet of ``sleep_id`` open."""
    page = app.open(family.parent, lang=lang)
    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    show_log_sleep(page, sleep_id)  # its day may be older than the two shown first (#312)
    page.locator(f'.entry[data-id="{sleep_id}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    return page


@pytest.mark.parametrize("lang", ["en", "he"])
def test_no_reopen_on_a_sleep_past_its_automatic_stop(app: App, lang: str) -> None:
    """The issue's case: the newest sleep, typed in, long past its stop time."""
    family = app.new_family()
    day = days_ago_at(3, 0)
    sleep = family.api.add_sleep(
        family.baby_id, day + timedelta(hours=9), day + timedelta(hours=10, minutes=30)
    )
    page = _open_row(app, family, sleep["id"], lang)
    expect(page.locator("#sleep-edit")).to_be_visible()  # editing the end is the way
    expect(page.locator("#sleep-reopen")).to_be_hidden()


def test_a_wake_up_tapped_by_mistake_can_be_reopened(app: App) -> None:
    family = app.new_family()
    now = datetime.now(UTC).replace(microsecond=0)
    sleep = family.api.add_sleep(family.baby_id, now - timedelta(minutes=30))
    family.api.post(f"/api/babies/{family.baby_id}/sleep/stop")
    page = _open_row(app, family, sleep["id"], "en")
    expect(page.locator("#sleep-reopen")).to_be_visible()
    page.click("#sleep-reopen")
    expect(page.locator("#toast")).to_have_text(_LOCALES["en"]["sleep.reopened"])
    [saved] = family.api.sleeps(family.baby_id)
    assert saved["id"] == sleep["id"] and saved["end_at"] is None


@pytest.mark.parametrize("lang", ["en", "he"])
def test_a_refused_reopen_shows_a_translated_message(app: App, lang: str) -> None:
    """The sheet was opened while the reopen was allowed; meanwhile the other parent's phone
    started a new sleep, so the server refuses it (409)."""
    family = app.new_family()
    now = datetime.now(UTC).replace(microsecond=0)
    sleep = family.api.add_sleep(
        family.baby_id, now - timedelta(minutes=30), now - timedelta(minutes=5)
    )
    page = _open_row(app, family, sleep["id"], lang)
    expect(page.locator("#sleep-reopen")).to_be_visible()
    family.api.add_sleep(family.baby_id, now - timedelta(minutes=1))  # the stale screen
    page.click("#sleep-reopen")
    expect(page.locator("#sleep-error")).to_have_text(_LOCALES[lang]["sleep.reopenRefused"])
    expect(page.locator("#sleep-reopen")).to_be_hidden()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    newest = family.api.sleeps(family.baby_id)
    assert [s["end_at"] is None for s in newest] == [True, False]  # the old one stays ended
