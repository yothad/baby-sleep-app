""" "Some days look incomplete" on the dashboard card (#36), in the browser.

The baby has no birth date, so the "too long awake" limit is the longest one,
``tuning.FORGOT_SLEEP_NO_AGE`` (7 h 30 m), and an open nap is stopped after 3 h 30 m
(``AUTO_STOP_NO_AGE``). The logged days are 4+ days back, so none of the main screen's
questions (#30) opens over the card: the missing-night question looks at the last 3
nights only, and "Did you forget…?" at the last 24 hours.
"""

import json
from datetime import UTC
from typing import Any

from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import STATIC, Api, App, Family, Person, days_ago_at, en, show_log_day

_HE: dict[str, str] = json.loads((STATIC / "locales" / "he.json").read_text(encoding="utf-8"))


def _log_days(family: Family, *, nap_missing_on: int) -> None:
    """Nights 19:30-06:00 on the evenings 8 to 5 days ago, and naps 09:00-10:00 and
    13:00-14:30 on the days between, except the afternoon nap ``nap_missing_on`` days ago:
    that day is awake 10:00-19:30 (9 h 30 m), longer than the 7 h 30 m limit."""
    for n in (8, 7, 6, 5):
        family.api.add_sleep(family.baby_id, days_ago_at(n, 19, 30), days_ago_at(n - 1, 6))
    for n in (7, 6, 5):
        family.api.add_sleep(family.baby_id, days_ago_at(n, 9), days_ago_at(n, 10))
        if n != nap_missing_on:
            family.api.add_sleep(family.baby_id, days_ago_at(n, 13), days_ago_at(n, 14, 30))


def _hints(family: Family, api: Api | None = None) -> dict[str, Any]:
    """``GET /stats/hints``, as the family's parent or as ``api``'s person."""
    body: dict[str, Any] = (api or family.api).get(f"/api/babies/{family.baby_id}/stats/hints")
    return body


def _add_consultant(app: App, family: Family) -> Person:
    """A consultant invited by the family's parent, with access for the next 30 days."""
    return app.add_consultant(family)


def _open_trends(page: Page) -> None:
    """Open Trends, where the stats card (#32) is first, for parents and consultants (#311)."""
    page.click("#trends-btn")
    expect(page.locator("#view-trends")).to_be_visible()


def _open_as_consultant(app: App, consultant: Person, family: Family, lang: str = "en") -> Page:
    """The consultant's view of the baby's stats card: they land on Today (#309) and the card
    is on Trends (#311)."""
    page = app.open(consultant, lang=lang)
    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    _open_trends(page)
    return page


def test_parent_sees_a_day_that_looks_incomplete(app: App) -> None:
    family = app.new_family("Hint Baby")
    _log_days(family, nap_missing_on=6)
    assert [h["longest_awake_min"] for h in _hints(family)["long_awake"]] == [570]

    page = app.open(family.parent)
    _open_trends(page)
    hints = page.locator("#dash-main .dash-hints")
    expect(hints).to_be_visible()
    expect(hints.locator("h4")).to_have_text(en("hints.title"))
    expect(hints.locator("li")).to_have_count(1)
    expect(hints.locator("li")).to_contain_text("9h 30m")
    expect(hints.locator("li")).to_contain_text("7h 30m")
    expect(hints.locator(".dash-note")).to_have_text(en("hints.footer"))
    # A hint, not an error: no error styling, and the rest of the card is still there.
    expect(page.locator("#dash-main .dash-note").first).to_be_visible()
    # Fits a 360 px phone: nothing wider than the screen.
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 360, width


def test_no_hints_block_for_a_complete_log(app: App) -> None:
    family = app.new_family("Tidy Baby")
    _log_days(family, nap_missing_on=0)
    page = app.open(family.parent)
    _open_trends(page)
    expect(page.locator("#dash-main .dash-stat").first).to_be_visible()
    expect(page.locator("#dash-main .dash-hints")).to_have_count(0)


def test_consultant_sees_hints_including_a_sleep_past_its_limit(app: App) -> None:
    """A nap left running since 10:00 four days ago: the consultant's read never stops it
    (tested in test_stats_hints.py), but the hint shows it as it will be, past the
    3 h 30 m limit."""
    family = app.new_family("Hint Baby 2")
    _log_days(family, nap_missing_on=6)
    family.api.add_sleep(family.baby_id, days_ago_at(4, 10))  # started, never ended

    consultant = _add_consultant(app, family)
    page = _open_as_consultant(app, consultant, family)
    hints = page.locator("#dash-main .dash-hints")
    expect(hints).to_be_visible()
    expect(hints.locator("li")).to_have_count(2)
    expect(hints.locator("li").nth(0)).to_contain_text("9h 30m")
    # Worded as stopped, as the consultant's log shows it (#176), and with no "fix it in the
    # log" advice: a consultant can't edit.
    expect(hints.locator("li").nth(1)).to_contain_text("3h 30m")
    expect(hints.locator("li").nth(1)).to_contain_text("stopped automatically")
    expect(hints.locator("li").nth(1)).not_to_contain_text("Tap it in the log")
    expect(hints.locator(".dash-note")).to_have_count(0)


def test_consultant_card_says_a_sleep_past_its_limit_is_not_counted_yet(app: App) -> None:
    """#199, option 3: the consultant's log shows a forgotten nap stopped automatically
    (#176), but the stats card above it is built from the saved stats, which leave it out
    until a parent opens the app. So the card says so. A parent never sees the note: their
    own read saves the stop. Once it is saved, the note is gone for the consultant too."""
    family = app.new_family("Note Baby")
    _log_days(family, nap_missing_on=0)
    family.api.add_sleep(family.baby_id, days_ago_at(4, 10))  # started, never ended
    consultant = _add_consultant(app, family)

    page = _open_as_consultant(app, consultant, family)
    note = page.locator("#dash-main .dash-unsaved")
    expect(note).to_have_text(en("card.unsavedNap"))
    # Under the card's numbers, and the log agrees that the nap was stopped.
    expect(page.locator("#dash-main .dash-stat").first).to_be_visible()
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 360, width
    page.click("#log-btn")
    show_log_day(page, days_ago_at(4, 10))  # the nap's day (#312)
    expect(page.locator("#log-list")).to_contain_text(en("log.autoStopped"))
    # Hebrew too, right to left, still within the phone's width.
    he = _open_as_consultant(app, consultant, family, lang="he")
    expect(he.locator("#dash-main .dash-unsaved")).to_have_text(_HE["card.unsavedNap"])
    width = he.evaluate("document.documentElement.scrollWidth")
    assert width <= 360, width
    # Nothing was saved by the consultant's reads: the stop is still only shown. (Asked as
    # the consultant: a parent's read would save it.)
    assert _hints(family, app.api(consultant))["auto_stopped"][-1]["running"] is True

    # A parent opens the app: the stop is saved first, so their card never has the note.
    parent = app.open(family.parent)
    # The parent lands on Today, which asks "Was this right?" about the stopped nap (#30):
    # answer "Not now" first, or the sheet covers the Trends tab before the click.
    expect(parent.locator("#when-dialog")).to_be_visible()
    parent.click("#when-cancel")
    expect(parent.locator("#when-dialog")).to_be_hidden()
    _open_trends(parent)
    expect(parent.locator("#dash-main .dash-stat").first).to_be_visible()
    expect(parent.locator("#dash-main .dash-hints")).to_be_visible()
    expect(parent.locator(".dash-unsaved")).to_have_count(0)

    # The consultant's next look counts the nap, and the note is gone.
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    _open_trends(page)
    expect(page.locator("#dash-main .dash-hints")).to_be_visible()
    expect(page.locator("#dash-main .dash-unsaved")).to_have_count(0)


def test_parent_never_gets_the_not_counted_note(app: App) -> None:
    """#199: the note is for a consultant only. A parent's card can still get a stop shown
    but not saved (``running``): the card's one-minute refresh reads ``/stats/hints``
    without the status read that saves the stop. Here the hints answer is given such a stop
    directly, so only the parent check in ``fillDashboard`` keeps the note away."""
    family = app.new_family("Guard Baby")
    _log_days(family, nap_missing_on=0)
    running = {
        "sleep_id": "00000000-0000-0000-0000-000000000199",
        "date": days_ago_at(4, 10).date().isoformat(),
        "night": False,
        "start_at": days_ago_at(4, 10).astimezone(UTC).isoformat(),
        "end_at": days_ago_at(4, 13, 30).astimezone(UTC).isoformat(),
        "minutes": 210,
        "running": True,
    }

    def hints_with_a_running_stop(route: Route) -> None:
        body = route.fetch().json()
        body["auto_stopped"].append(running)
        route.fulfill(json=body)

    page = app.open(family.parent)
    # Load again with the hints answer changed (app.open has already loaded the page once).
    page.route("**/stats/hints*", hints_with_a_running_stop)
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    _open_trends(page)
    hints = page.locator("#dash-main .dash-hints")
    # The running stop reached the card (its hint is drawn), and still no note.
    expect(hints.locator("li")).to_contain_text("3h 30m")
    expect(page.locator("#dash-main .dash-stat").first).to_be_visible()
    expect(page.locator(".dash-unsaved")).to_have_count(0)
