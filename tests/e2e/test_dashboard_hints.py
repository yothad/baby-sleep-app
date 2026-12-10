""" "Some days look incomplete" on the dashboard card (#36), in the browser.

The baby has no birth date, so the "too long awake" limit is the longest one,
``tuning.FORGOT_SLEEP_NO_AGE`` (7 h 30 m), and an open nap is stopped after 3 h 30 m
(``AUTO_STOP_NO_AGE``). The logged days are 4+ days back, so none of the main screen's
questions (#30) opens over the card: the missing-night question looks at the last 3
nights only, and "Did you forget…?" at the last 24 hours.
"""

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import expect

from tests.e2e.harness import App, Family, days_ago_at, en, new_person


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


def _hints(family: Family) -> dict[str, Any]:
    body: dict[str, Any] = family.api.get(f"/api/babies/{family.baby_id}/stats/hints")
    return body


def test_parent_sees_a_day_that_looks_incomplete(app: App) -> None:
    family = app.new_family("Hint Baby")
    _log_days(family, nap_missing_on=6)
    assert [h["longest_awake_min"] for h in _hints(family)["long_awake"]] == [570]

    page = app.open(family.parent)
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
    expect(page.locator("#dash-main .dash-stat").first).to_be_visible()
    expect(page.locator("#dash-main .dash-hints")).to_have_count(0)


def test_consultant_sees_hints_including_a_sleep_past_its_limit(app: App) -> None:
    """A nap left running since 10:00 four days ago: the consultant's read never stops it
    (tested in test_stats_hints.py), but the hint shows it as it will be, past the
    3 h 30 m limit."""
    family = app.new_family("Hint Baby 2")
    _log_days(family, nap_missing_on=6)
    family.api.add_sleep(family.baby_id, days_ago_at(4, 10))  # started, never ended

    consultant = app.auth.add(new_person("consultant", "consultant"))
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    invite = family.api.post(
        f"/api/babies/{family.baby_id}/invitations",
        json={"email": consultant.email, "role": "consultant", "access_until": until},
    )
    [token] = parse_qs(urlparse(invite["link"]).query)["invite"]
    api = app.api(consultant)
    api.get("/api/me")
    api.post(f"/api/invitations/{token}/accept")

    page = app.open(consultant)
    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    expect(page.locator("#view-log")).to_be_visible()
    hints = page.locator("#dash-log .dash-hints")
    expect(hints).to_be_visible()
    expect(hints.locator("li")).to_have_count(2)
    expect(hints.locator("li").nth(0)).to_contain_text("9h 30m")
    # Worded as stopped, as the consultant's log shows it (#176), and with no "fix it in the
    # log" advice: a consultant can't edit.
    expect(hints.locator("li").nth(1)).to_contain_text("3h 30m")
    expect(hints.locator("li").nth(1)).to_contain_text("stopped automatically")
    expect(hints.locator("li").nth(1)).not_to_contain_text("Tap it in the log")
    expect(hints.locator(".dash-note")).to_have_count(0)
