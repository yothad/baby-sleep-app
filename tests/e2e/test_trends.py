"""The trends screen (#33) in a real browser: Log -> 📊 Trends.

Checked against GET /stats for the same window (the numbers on screen are the API's):
the complete-day count, the median / mean written above each chart, the toggle, the
7 / 14 / 30-day switch, a sparse baby (no average, only the dots), and Hebrew. The live
test server is the production variant, which shows the typical-range bands while
``tuning.TYPICAL_RANGES_IN_PRODUCTION`` is on (Yotam, 10 Dec); a second server checks the
staging variant.
"""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.e2e.harness import TZ, App, FakeAuth, days_ago_at, en, new_person
from tests.live_server import LiveServer

CONSULTANT = "qa.consultant@example.com"


def _open_trends_as_consultant(app: App, baby_id: str, lang: str = "en") -> Page:
    """The active consultant opens the Full Baby (a read-only Today, no questions on the way,
    #309), then the Trends tab, and waits for the four charts."""
    page = app.open(app.auth.people[CONSULTANT], lang=lang)
    page.locator(f'.client[data-id="{baby_id}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    page.click("#trends-btn")
    expect(page.locator("#view-trends")).to_be_visible()
    expect(page.locator(".trend-card .main-svg").first).to_be_visible()
    expect(page.locator(".trend-card")).to_have_count(4)
    return page


def _fmt_num(x: float) -> str:
    """fmtNum in app.js, in English: up to one decimal, no trailing ".0"."""
    return f"{x:.1f}".rstrip("0").rstrip(".")


def _fmt_dur(minutes: int) -> str:
    """fmtDur in app.js, in English: "14h 05m", or "45m" under an hour."""
    h, m = divmod(minutes, 60)
    return en("dur.hm", h=h, m=f"{m:02d}") if h else en("dur.m", m=m)


def _total_text(kind: str, days: int, minutes: int) -> str:
    """The sleep chart's line text: "7-day median 14h 12m in total"."""
    return en(kind, days=days, value=en("trends.totalValue", dur=_fmt_dur(minutes)))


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
    assert center_text("sleep") == _total_text(
        "card.typicalMedian", 7, c["total_sleep_min"]["median"]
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
    assert center_text("sleep") == _total_text("card.typicalMean", 7, c["total_sleep_min"]["mean"])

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
    # The production app shows the typical range for the Full Baby's age too (Yotam, 10 Dec;
    # values validated in #215), labelled as guidance, never as a target.
    bands = page.locator(".trend-band")
    expect(bands).to_have_count(2)  # sleep per day and bedtime
    for text in bands.all_inner_texts():
        assert "not a target" in text
    # To the log, with its tab (#309).
    page.click("#log-btn")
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


def test_chart_library_fails_then_try_again_works(app: App, qa_seed: dict[str, Any]) -> None:
    """The chart library can't be fetched (offline before it was ever saved, or a server
    error): "Couldn't load the charts" with Try again, which loads it on a second go."""
    page = app.open(app.auth.people[CONSULTANT])
    plotly = "**/vendor/plotly-basic-4.3.1.min.js"
    page.route(plotly, lambda route: route.abort())
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    page.click("#trends-btn")
    expect(page.locator("#trends-note")).to_have_text(en("trends.loadFailed"))
    expect(page.locator("#trends-retry")).to_be_visible()
    expect(page.locator(".trend-card")).to_have_count(0)
    page.unroute(plotly)
    page.click("#trends-retry")
    expect(page.locator(".trend-card")).to_have_count(4)
    expect(page.locator(".trend-card .main-svg").first).to_be_visible()
    expect(page.locator("#trends-retry")).to_be_hidden()


# ---------- the staging app: typical ranges shown ----------


@pytest.fixture(scope="module")
def staging_app_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[LiveServer]:
    """A second live server that runs as the staging app (APP_VARIANT=staging)."""
    with LiveServer(tmp_path_factory.mktemp("e2e-staging"), {"APP_VARIANT": "staging"}) as s:
        yield s


def test_staging_shows_the_typical_range_as_not_a_target(
    browser: Browser, staging_app_server: LiveServer
) -> None:
    auth = FakeAuth()
    app = App(browser, staging_app_server.url, auth)
    try:
        parent = auth.add(new_person("staging"))
        api = app.api(parent)
        api.get("/api/me")
        birth = (days_ago_at(0, 12) - timedelta(days=7 * 30 + 10)).date().isoformat()
        baby = api.post(
            "/api/babies", json={"name": "Staging Baby", "timezone": str(TZ), "birth_date": birth}
        )
        # Nights 5-7 days ago, so the main screen asks no question that would cover the Log
        # button. "No night sleep logged" (07:00-12:00, services/prompts.py) asks about last
        # night (sleep day D-1) only if a night is logged in the 3 sleep days before it
        # (D-4 to D-2). A night 4 days ago counts, so between 07:00 and 12:00 on the baby's
        # clock the question opened and the test failed.
        for d in (7, 6, 5):
            bed = days_ago_at(d, 19, 30)
            api.add_sleep(baby["id"], bed, bed + timedelta(hours=11))
        assert api.get(f"/api/babies/{baby['id']}/stats/typical")["range"] is not None

        page = app.open(parent)
        page.click("#log-btn")
        page.click("#trends-btn")
        expect(page.locator(".trend-card .main-svg").first).to_be_visible()
        bands = page.locator(".trend-band")
        expect(bands).to_have_count(2)  # sleep per day and bedtime; none for wake-up, wakings
        for text in bands.all_inner_texts():
            assert "not a target" in text
        expect(page.locator('.trend-card[data-chart="sleep"] .trend-band')).to_contain_text(
            "(guidelines)"
        )
        expect(page.locator('.trend-card[data-chart="bedtime"] .trend-band')).to_contain_text(
            "(convention)"
        )
        assert not app.page_errors, app.page_errors
    finally:
        app.close()
