"""The trends screen (#33) in a real browser: Log -> 📊 Trends.

Checked against GET /stats for the same window (the numbers on screen are the API's):
the complete-day count, the median / mean written above each chart, the toggle, the
7 / 14 / 30-day switch, a sparse baby (no average, only the dots), and Hebrew. The live
test server is the production variant, so no typical-range band is shown (the ranges are
for staging until confirmed; the API tests cover both).
"""

from datetime import timedelta
from typing import Any

from playwright.sync_api import Page, expect

from tests.e2e.harness import App, days_ago_at, en

CONSULTANT = "qa.consultant@example.com"


def _open_trends_as_consultant(app: App, baby_id: str, lang: str = "en") -> Page:
    """The active consultant opens the Full Baby's log (no main-screen questions on the
    way), then the trends screen, and waits for the four charts."""
    page = app.open(app.auth.people[CONSULTANT], lang=lang)
    page.locator(f'.client[data-id="{baby_id}"]').click()
    expect(page.locator("#view-log")).to_be_visible()
    page.click("#trends-btn")
    expect(page.locator("#view-trends")).to_be_visible()
    expect(page.locator(".trend-card .main-svg").first).to_be_visible()
    expect(page.locator(".trend-card")).to_have_count(4)
    return page


def _fmt_num(x: float) -> str:
    """fmtNum in app.js, in English: up to one decimal, no trailing ".0"."""
    return f"{x:.1f}".rstrip("0").rstrip(".")


def test_trends_match_the_stats_api_and_toggle(app: App, qa_seed: dict[str, Any]) -> None:
    baby = qa_seed["babies"]["full"]
    page = _open_trends_as_consultant(app, baby)
    page.evaluate("localStorage.removeItem('dashCenter')")  # start from the default: median
    api = app.api(app.auth.people[CONSULTANT])

    week = api.get(f"/api/babies/{baby}/stats", params={"days": 7})
    s, c = week["summary"], week["centers"]
    assert s["complete_days"] >= 3, "the QA family should have a full week"
    expect(page.locator("#trends-note")).to_have_text(
        en("card.complete", n=s["complete_days"], days=7)
    )
    expect(page.locator('#trends-days [data-days="7"]')).to_have_attribute("aria-pressed", "true")

    def center_text(key: str) -> str:
        return page.locator(f'.trend-card[data-chart="{key}"] .trend-center').inner_text()

    # Median by default, as on the main-screen card.
    expect(page.locator('#trends-center [data-center="median"]')).to_have_attribute(
        "aria-pressed", "true"
    )
    assert center_text("bedtime") == en(
        "card.typicalMedian", days=7, value=c["bedtime"]["median"][:5]
    )
    assert center_text("wakings") == en(
        "card.typicalMedian", days=7, value=_fmt_num(c["night_wakings"]["median"])
    )
    # The mean, without fetching again.
    page.click('#trends-center [data-center="mean"]')
    expect(page.locator('.trend-card[data-chart="bedtime"] .trend-center')).to_have_text(
        en("card.typicalMean", days=7, value=c["bedtime"]["mean"][:5])
    )
    assert center_text("wakings") == en(
        "card.typicalMean", days=7, value=_fmt_num(c["night_wakings"]["mean"])
    )
    assert center_text("wake") == en("card.typicalMean", days=7, value=c["wake_time"]["mean"][:5])

    # One bar per sleep day of the window, from the API's rows.
    bars = page.evaluate(
        "() => document.querySelector('.trend-card[data-chart=\"sleep\"] .trend-plot').data[0].y"
    )
    by_date = {r["date"]: r["night_sleep_min"] for r in week["daily"]}
    assert len(bars) == 7
    assert [b for b in bars if b is not None] == [v for v in by_date.values() if v is not None]

    # 30 days: a new window, the same numbers as the API's 30-day summary.
    month = api.get(f"/api/babies/{baby}/stats", params={"days": 30})
    page.click('#trends-days [data-days="30"]')
    expect(page.locator("#trends-note")).to_have_text(
        en("card.complete", n=month["summary"]["complete_days"], days=30)
    )
    expect(page.locator('.trend-card[data-chart="bedtime"] .trend-center')).to_have_text(
        en("card.typicalMean", days=30, value=month["centers"]["bedtime"]["mean"][:5])
    )
    # The production app shows no typical range until it is confirmed (#33).
    expect(page.locator(".trend-band")).to_have_count(0)
    # Back to the log.
    page.click("#trends-back")
    expect(page.locator("#view-log")).to_be_visible()


def test_sparse_baby_shows_no_average(app: App) -> None:
    """One night, five days ago: "0 of 7 days complete", no toggle and no lines."""
    family = app.new_family("Sparse Trends Baby")
    bed = days_ago_at(5, 19, 30)
    family.api.add_sleep(family.baby_id, bed, bed + timedelta(hours=11))
    page = app.open(family.parent)
    page.click("#log-btn")
    page.click("#trends-btn")
    expect(page.locator(".trend-card .main-svg").first).to_be_visible()
    expect(page.locator("#trends-note")).to_have_text(
        en("card.complete", n=0, days=7) + " · " + en("card.tooFew")
    )
    expect(page.locator("#trends-center")).to_be_hidden()
    expect(page.locator(".trend-center")).to_have_count(0)


def test_no_completed_night_yet(app: App) -> None:
    family = app.new_family("Empty Trends Baby")
    page = app.open(family.parent)
    page.click("#log-btn")
    page.click("#trends-btn")
    expect(page.locator("#trends-note")).to_have_text(en("trends.noData"))
    expect(page.locator(".trend-card")).to_have_count(0)


def test_trends_in_hebrew(app: App, qa_seed: dict[str, Any]) -> None:
    """The Hebrew screen loads and draws (right to left around the charts)."""
    page = _open_trends_as_consultant(app, qa_seed["babies"]["full"], lang="he")
    expect(page.locator("#view-trends .topbar-title")).to_have_text("מגמות")
    assert page.evaluate("document.documentElement.dir") == "rtl"
    # The charts themselves read left to right, oldest day on the left.
    direction = page.eval_on_selector(".trend-plot", "el => getComputedStyle(el).direction")
    assert direction == "ltr"
