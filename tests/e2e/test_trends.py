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
from itertools import pairwise
from typing import Any

import pytest
from playwright.sync_api import Browser, Page, expect

from tests.e2e.harness import TZ, App, FakeAuth, days_ago_at, en, fmt_dur, he, new_person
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


def _total_text(kind: str, days: int, minutes: int) -> str:
    """The sleep chart's line text: "7-day median 14h 12m in total"."""
    return en(kind, days=days, value=en("trends.totalValue", dur=fmt_dur(minutes)))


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
    # The card still has its averages: the median / mean switch stays for it (#315).
    expect(page.locator("#dash-main .dash-stat .typical").first).to_be_visible()
    expect(page.locator("#trends-center")).to_be_visible()
    page.unroute(plotly)
    page.click("#trends-retry")
    expect(page.locator(".trend-card")).to_have_count(4)
    expect(page.locator(".trend-card .main-svg").first).to_be_visible()
    expect(page.locator("#trends-retry")).to_be_hidden()


# ---------- the "Quiet night" Trends (#315) ----------

# The vs-last-week lines of the card's "This week" block that moved (up or down), and the
# ones about the same, as the card writes them.
CARD_LINES_JS = """() => {
  const list = document.querySelector("#dash-main .dash-week .dash-changes");
  const text = (sel) => [...list.querySelectorAll(sel)].map((li) => li.textContent.trim());
  return { moved: text(".change-up, .change-down"), same: text(".change-same") };
}"""


def _sentences(phrases: list[str]) -> str:
    return " ".join(f"{p}." for p in phrases)


def test_headline_says_what_the_card_says(app: App, qa_seed: dict[str, Any]) -> None:
    """The headline is GET /stats/compare's "vs last week", in the card's own words and sizes
    (nothing recomputed), and stays the same on the 30-day tab."""
    baby = qa_seed["babies"]["full"]
    page = _open_trends_as_consultant(app, baby)
    week = app.api(app.auth.people[CONSULTANT]).get(f"/api/babies/{baby}/stats/compare")["week"]
    vs_last = next(c for c in week["comparisons"] if c["against"] == "previous_week")
    assert vs_last["enough_data"], "the QA family should have two full weeks"
    moved_api = [c for c in vs_last["changes"] if c["direction"] in ("up", "down")]

    headline = page.locator("#trends-headline")
    expect(headline).to_be_visible()
    expect(page.locator("#dash-main .dash-week .dash-changes").first).to_be_visible()
    card = page.evaluate(CARD_LINES_JS)
    assert len(card["moved"]) == len(moved_api)
    big, small = headline.locator(".headline-big"), headline.locator(".headline-small")
    label = headline.locator(".headline-label")
    if moved_api:
        expect(label).to_have_text(en("trends.headlineCompared"))
        expect(big).to_have_text(_sentences(card["moved"][:2]))
        rest = card["moved"][2:] + ([en("trends.headlineRest")] if card["same"] else [])
        if rest:
            expect(small).to_have_text(_sentences(rest))
        else:
            expect(small).to_be_hidden()
    else:
        expect(label).to_be_hidden()
        expect(big).to_have_text(en("trends.headlineSame"))
        expect(small).to_be_hidden()
    before = headline.inner_text()

    page.click('#trends-days [data-days="30"]')
    expect(page.locator("#trends-note")).to_contain_text("30")
    expect(headline).to_be_visible()
    assert headline.inner_text() == before
    # One median / mean switch on the screen: the card has none of its own.
    expect(page.locator("#dash-main .dash-toggle")).to_have_count(0)
    expect(page.locator("#trends-center")).to_be_visible()


def test_one_compare_request_per_opening(app: App, qa_seed: dict[str, Any]) -> None:
    """The card and the headline share one GET /stats/compare when Trends opens (QA on #342),
    and the 30-day tab sends none."""
    page = app.open(app.auth.people[CONSULTANT])
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    sent: list[str] = []
    page.on("request", lambda r: sent.append(r.url) if "/stats/compare" in r.url else None)
    page.click("#trends-btn")
    expect(page.locator("#trends-headline")).to_be_visible()
    expect(page.locator(".trend-card")).to_have_count(4)
    page.click('#trends-days [data-days="30"]')
    expect(page.locator("#trends-note")).to_contain_text("30")
    assert len(sent) == 1, sent


def test_one_switch_drives_the_card_and_the_charts(app: App, qa_seed: dict[str, Any]) -> None:
    baby = qa_seed["babies"]["full"]
    page = _open_trends_as_consultant(app, baby)
    page.evaluate("localStorage.removeItem('dashCenter')")
    page.click('#trends-center [data-center="median"]')
    c = app.api(app.auth.people[CONSULTANT]).get(f"/api/babies/{baby}/stats", params={"days": 7})
    expect(page.locator("#dash-main .dash-stat .typical").first).to_have_text(
        en("card.typicalMedian", days=7, value=c["centers"]["bedtime"]["median"][:5])
    )
    page.click('#trends-center [data-center="mean"]')
    expect(page.locator("#dash-main .dash-stat .typical").first).to_have_text(
        en("card.typicalMean", days=7, value=c["centers"]["bedtime"]["mean"][:5])
    )
    expect(page.locator('.trend-card[data-chart="bedtime"] .trend-center')).to_have_text(
        en("card.typicalMean", days=7, value=c["centers"]["bedtime"]["mean"][:5])
    )


def test_headline_hidden_without_enough_to_compare(app: App) -> None:
    """A sparse week (one night) and an empty log: no headline."""
    family = app.new_family("Sparse Headline Baby")
    bed = days_ago_at(5, 19, 30)
    family.api.add_sleep(family.baby_id, bed, bed + timedelta(hours=11))
    page = app.open(family.parent)
    page.click("#trends-btn")
    expect(page.locator(".trend-card .main-svg").first).to_be_visible()
    expect(page.locator("#trends-headline")).to_be_hidden()
    empty = app.new_family("Empty Headline Baby")
    page = app.open(empty.parent)
    page.click("#trends-btn")
    expect(page.locator("#trends-note")).to_have_text(en("trends.noData"))
    expect(page.locator("#trends-headline")).to_be_hidden()


def _family_whose_bedtime_moved(app: App) -> Any:
    """A family with two full weeks of nights: bedtime 19:00 last week, 20:00 this week, the
    same 06:30 wake-up, so the week comparison has changes (bedtime 1h later, night sleep
    shorter) and the headline always shows them, whatever day the test runs."""
    family = app.new_family("Later Bedtime Baby")
    # Nights from 15 to 2 days ago (last night left out, so it never ends in the future).
    for days in range(15, 1, -1):
        bed = days_ago_at(days, 20 if days <= 7 else 19)
        family.api.add_sleep(family.baby_id, bed, days_ago_at(days - 1, 6, 30))
    family.skip_log_questions()
    return family


def test_headline_names_what_it_compares_with(app: App) -> None:
    """The headline compares this week with last week whatever the tab (#355), so a small
    "Compared with last week" sits above the big line; a bare "Bedtime 1h later" would read
    as being about last night's numbers right under it. Same words on the 30-day tab, and
    in Hebrew."""
    family = _family_whose_bedtime_moved(app)
    page = app.open(family.parent)
    page.click("#trends-btn")
    headline = page.locator("#trends-headline")
    label = headline.locator(".headline-label")
    expect(headline).to_be_visible()
    expect(label).to_have_text(en("trends.headlineCompared"))
    expect(headline.locator(".headline-big")).to_contain_text("Bedtime")
    # The label comes before the big line (it's read first, also by a screen reader).
    assert headline.locator("p").first.get_attribute("class") == "headline-label"
    page.click('#trends-days [data-days="30"]')
    expect(page.locator("#trends-note")).to_contain_text("30")
    expect(label).to_have_text(en("trends.headlineCompared"))
    page.click('#trends-days [data-days="14"]')
    expect(page.locator("#trends-note")).to_contain_text("14")
    expect(label).to_have_text(en("trends.headlineCompared"))

    he_page = app.open(family.parent, lang="he")
    he_page.click("#trends-btn")
    expect(he_page.locator("#trends-headline .headline-label")).to_have_text(
        he("trends.headlineCompared")
    )


FITS_JS = """() => {
  const v = document.getElementById("view-trends");
  return v.scrollWidth <= v.clientWidth && document.documentElement.scrollWidth <= innerWidth;
}"""
TALL_ENOUGH_JS = """(min) => [...document.querySelectorAll(
    "#view-trends .families-open, #trends-days button, #trends-center button, #trends-retry")]
  .filter((el) => el.checkVisibility())
  .map((el) => [el.id || el.className || el.textContent, el.getBoundingClientRect().height])
  .filter(([, h]) => h < min - 0.01)"""


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_trends_fit_a_small_phone(app: App, qa_seed: dict[str, Any], lang: str, width: int) -> None:
    """With the headline shown: nothing wider than the screen; tabs, switch and "Families"
    at least 44 px tall; the tabs mirror in Hebrew (7 days on the right)."""
    page = app.open(app.auth.people[CONSULTANT], lang=lang, width=width)
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    page.click("#trends-btn")
    expect(page.locator(".trend-card")).to_have_count(4)
    expect(page.locator("#trends-headline")).to_be_visible()
    expect(page.locator("#trends-center")).to_be_visible()
    expect(page.locator("#view-trends .families-open")).to_be_visible()
    assert page.evaluate(FITS_JS)
    assert page.evaluate(TALL_ENOUGH_JS, 44) == []
    seven = page.locator('#trends-days [data-days="7"]').bounding_box()
    thirty = page.locator('#trends-days [data-days="30"]').bounding_box()
    assert seven and thirty
    assert (seven["x"] > thirty["x"]) == (lang == "he")


# Every day label under the x axis of each chart: [chart, text, left, right, card left,
# card right, transform]. Plotly writes a tilted label's rotation into its transform.
XTICKS_JS = """() => [...document.querySelectorAll(".trend-card")].flatMap((card) => {
  const c = card.getBoundingClientRect();
  return [...card.querySelectorAll(".xtick text")].map((t) => {
    const r = t.getBoundingClientRect();
    return [card.dataset.chart, t.textContent, r.left, r.right, c.left, c.right,
            t.getAttribute("transform") || ""];
  });
})"""


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("role", ["consultant", "parent"])
def test_14_day_labels_have_a_gap_at_360px(
    app: App, qa_seed: dict[str, Any], role: str, lang: str
) -> None:
    """#220: 14 days label every 3rd day counted back from the newest (5 labels), so at
    360 px neighbouring dates keep at least 4 px apart in English and Hebrew, level and
    inside the card, under all four charts, for parents and consultants alike."""
    baby = qa_seed["babies"]["full"]
    if role == "consultant":
        page = _open_trends_as_consultant(app, baby, lang=lang)
    else:
        page = app.open(app.auth.people["qa.parent1@example.com"], lang=lang, baby_id=baby)
        # The QA family's log may ask a question at start (#30): not this test's subject.
        page.wait_for_load_state("networkidle")
        if page.locator("#prompt-dialog").is_visible():
            page.click("#prompt-later")
            expect(page.locator("#prompt-dialog")).to_be_hidden()
        page.click("#trends-btn")
        expect(page.locator(".trend-card")).to_have_count(4)
    page.click('#trends-days [data-days="14"]')
    expect(page.locator('#trends-days [data-days="14"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator('.trend-card[data-chart="sleep"] .xtick text')).to_have_count(5)
    ticks = page.evaluate(XTICKS_JS)
    charts = sorted({t[0] for t in ticks})
    assert len(charts) == 4, charts
    for chart in charts:
        boxes = sorted((t for t in ticks if t[0] == chart), key=lambda t: t[2])
        assert len(boxes) == 5, (chart, [b[1] for b in boxes])
        gaps = [b[2] - a[3] for a, b in pairwise(boxes)]
        assert min(gaps) >= 4, (lang, chart, [b[1] for b in boxes], gaps)
        for _, text, left, right, card_left, card_right, transform in boxes:
            assert card_left <= left and right <= card_right, (chart, text)
            assert "rotate" not in transform, (chart, text, transform)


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
