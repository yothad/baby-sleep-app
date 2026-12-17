"""The log's week in the browser (#312, slice 5 of PRD 0002 "Quiet night").

The log opens on this week: seven sleep days ending with today's, newest first, one bar each
from 07:00 to 07:00 (nights grey, naps violet) with the day's name and total; today is marked
("Today", bold, ``aria-current="date"``). Previous / next week step by seven days and are
disabled at the week of the oldest sleep and at this week. Each day is a button; a tap shows
only that day's sleeps below (by default the week's two newest days). An empty week and an
empty log say so. The bars' maths is tested in node (``tests/js/today_bars.test.cjs``) and the
week's requests against the API in ``tests/test_log_week.py``; here the screen is checked
against the API's own answers, for the QA seed family and for fresh synthetic families.
"""

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import TZ, Api, App, days_ago_at, en, he, show_log_day
from tests.e2e.test_quiet_night_day import _check as _check_finger_sized

QA_PARENT = "qa.parent1@example.com"
QA_CONSULTANT = "qa.consultant@example.com"

# Each day's bar as drawn: [data-day, name, total, pressed, current, height, left, right].
BARS_JS = """() => [...document.querySelectorAll("#log-week .log-day")].map((b) => {
  const r = b.getBoundingClientRect();
  return [b.dataset.day, b.querySelector(".lw-name").textContent.trim(),
          b.querySelector(".lw-total").textContent.trim(), b.getAttribute("aria-pressed"),
          b.getAttribute("aria-current"), r.height, r.left, r.right];
})"""


# The colour a CSS variable stands for on the page now (day or night look).
VAR_COLOUR_JS = """(name) => {
  const probe = document.createElement("span");
  probe.style.backgroundColor = `var(${name})`;
  document.body.append(probe);
  const colour = getComputedStyle(probe).backgroundColor;
  probe.remove();
  return colour;
}"""


def _fmt_dur(minutes: float) -> str:
    """The app's fmtDur in English: "5h 06m" or "12m"."""
    m = max(0, round(minutes))
    return f"{m // 60}h {m % 60:02d}m" if m >= 60 else f"{m}m"


def _today() -> date:
    """Today's sleep day now (07:00 cut on the baby's clock)."""
    return (datetime.now(TZ) - timedelta(hours=7)).date()


def _open_log(page: Page) -> None:
    # The QA family's log may raise a question at start (#30, "Did you forget…?"): not this
    # test's subject, so "Later" (as in test_today.py).
    page.wait_for_load_state("networkidle")
    if page.locator("#prompt-dialog").is_visible():
        page.click("#prompt-later")
        expect(page.locator("#prompt-dialog")).to_be_hidden()
    page.click("#log-btn")
    expect(page.locator("#log-week-box")).to_be_visible()
    expect(page.locator("#log-week .log-day")).to_have_count(7)


def _bars(page: Page) -> list[list[Any]]:
    bars: list[list[Any]] = page.evaluate(BARS_JS)
    return bars


def _check_week_against_stats(page: Page, api: Api, baby_id: str) -> None:
    """Seven days ending today, Today marked, and every complete day's total = /stats."""
    bars = _bars(page)
    today = _today()
    assert [b[0] for b in bars] == [(today - timedelta(days=i)).isoformat() for i in range(7)]
    assert bars[0][1] == en("today.today") and bars[0][4] == "date"
    assert all(b[4] is None for b in bars[1:])
    weight = page.locator('#log-week .log-day[aria-current="date"] .lw-name').evaluate(
        "e => +getComputedStyle(e).fontWeight"
    )
    assert weight >= 600, weight
    daily = api.get(f"/api/babies/{baby_id}/stats", params={"days": 30})["daily"]
    totals = {d["date"]: d["total_sleep_min"] for d in daily if d["total_sleep_min"] is not None}
    compared = [b for b in bars if b[0] in totals]
    assert len(compared) >= 4, (bars, sorted(totals))
    for b in compared:
        assert b[2] == _fmt_dur(totals[b[0]]), (b, totals[b[0]])


def test_seven_bars_today_marked_and_totals_match_the_stats(
    app: App, qa_seed: dict[str, Any]
) -> None:
    parent = app.auth.people[QA_PARENT]
    baby_id = qa_seed["babies"]["full"]
    page = app.open(parent)
    _open_log(page)
    expect(page.locator("#log-week-note")).to_have_text(en("log.thisWeek"))
    expect(page.locator("#log-next-week")).to_be_disabled()
    expect(page.locator("#log-prev-week")).to_be_enabled()  # 31 days logged
    _check_week_against_stats(page, app.api(parent), baby_id)
    # Nights and naps in the chart colours (grey and violet by day, red and amber at night).
    for kind, var in (("night", "--chart-night"), ("nap", "--chart-naps")):
        expect(page.locator(f"#log-week .bar-seg.{kind}").first).to_have_css(
            "background-color", page.evaluate(VAR_COLOUR_JS, var)
        )
    # By default the list shows the two newest days, and those two bars are pressed.
    bars = _bars(page)
    assert [b[3] for b in bars] == ["true", "true"] + ["false"] * 5
    shown = page.locator("#log-list section.day").evaluate_all("els => els.map(e => e.dataset.day)")
    assert shown == [bars[0][0], bars[1][0]]


def test_consultant_sees_the_same_week(app: App, qa_seed: dict[str, Any]) -> None:
    baby_id = qa_seed["babies"]["full"]
    parent_page = app.open(app.auth.people[QA_PARENT])
    _open_log(parent_page)
    page = app.open(app.auth.people[QA_CONSULTANT])
    page.locator(f'.client[data-id="{baby_id}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    _open_log(page)
    assert [b[:5] for b in _bars(page)] == [b[:5] for b in _bars(parent_page)]
    _check_week_against_stats(page, app.api(app.auth.people[QA_CONSULTANT]), baby_id)


def test_previous_and_next_week_and_their_ends(app: App) -> None:
    family = app.new_family("Week Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10))
    old = family.api.add_sleep(family.baby_id, days_ago_at(16, 13), days_ago_at(16, 14))
    page = app.open(family.parent)
    _open_log(page)
    this_range = page.locator("#log-week-range").text_content()
    expect(page.locator("#log-next-week")).to_be_disabled()
    expect(page.locator("#log-list .entry")).to_have_count(1)
    # A week back: empty, but older sleeps exist, so previous still works.
    page.click("#log-prev-week")
    first = (_today() - timedelta(days=7)).isoformat()
    expect(page.locator("#log-week .log-day").first).to_have_attribute("data-day", first)
    expect(page.locator("#log-list")).to_have_text(en("log.emptyWeek"))
    expect(page.locator("#log-week-note")).to_have_text("")
    expect(page.locator("#log-next-week")).to_be_enabled()
    expect(page.locator("#log-prev-week")).to_be_enabled()
    assert all(b[2] == "" for b in _bars(page)), "no sleeps, no totals"
    expect(page.locator("#log-week .bar-seg")).to_have_count(0)
    # Two weeks back: the oldest sleep's week, so previous is disabled.
    page.click("#log-prev-week")
    expect(page.locator("#log-week .log-day").first).to_have_attribute(
        "data-day", (_today() - timedelta(days=14)).isoformat()
    )
    expect(page.locator("#log-prev-week")).to_be_disabled()
    day = days_ago_at(16, 13).date().isoformat()
    page.locator(f'#log-week .log-day[data-day="{day}"]').click()
    expect(page.locator("#log-list .entry")).to_have_count(1)
    expect(page.locator(f'#log-list .entry[data-id="{old["id"]}"]')).to_be_visible()
    # Next twice: back on this week, next disabled.
    page.click("#log-next-week")
    expect(page.locator("#log-week .log-day").first).to_have_attribute("data-day", first)
    page.click("#log-next-week")
    expect(page.locator("#log-week-range")).to_have_text(this_range or "")
    expect(page.locator("#log-next-week")).to_be_disabled()
    expect(page.locator("#log-week-note")).to_have_text(en("log.thisWeek"))


def test_tap_a_day_shows_only_its_sleeps(app: App) -> None:
    family = app.new_family("Tap Baby")
    ids = {
        n: family.api.add_sleep(family.baby_id, days_ago_at(n, 10), days_ago_at(n, 11))["id"]
        for n in (2, 3, 4)
    }
    family.api.add_sleep(family.baby_id, days_ago_at(3, 14), days_ago_at(3, 15))
    page = app.open(family.parent)
    _open_log(page)
    day3 = days_ago_at(3, 10).date().isoformat()
    bar = page.locator(f'#log-week .log-day[data-day="{day3}"]')
    expect(bar).to_have_attribute("aria-pressed", "false")
    bar.click()
    expect(bar).to_have_attribute("aria-pressed", "true")
    expect(page.locator('#log-week .log-day[aria-pressed="true"]')).to_have_count(1)
    expect(page.locator("#log-list section.day")).to_have_count(1)
    expect(page.locator("#log-list section.day")).to_have_attribute("data-day", day3)
    expect(page.locator("#log-list .entry")).to_have_count(2)
    expect(page.locator(f'#log-list .entry[data-id="{ids[3]}"]')).to_be_visible()
    # The day's total: its two one-hour naps.
    expect(bar.locator(".lw-total")).to_have_text("2h 00m")
    # A day without sleeps says so.
    empty = (_today() - timedelta(days=6)).isoformat()
    page.locator(f'#log-week .log-day[data-day="{empty}"]').click()
    expect(page.locator("#log-list .day-empty")).to_have_text(en("log.dayEmpty"))
    # The chosen day stays after an edit (a reload of the week).
    show_log_day(page, days_ago_at(4, 10))
    page.locator(f'.entry[data-id="{ids[4]}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    page.click("#sleep-close")
    day4 = page.locator(f'#log-week .log-day[data-day="{days_ago_at(4, 10).date()}"]')
    expect(day4).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#log-list section.day")).to_have_count(1)


def test_an_empty_log_says_no_sleeps_yet(app: App) -> None:
    family = app.new_family("Empty Log Baby")
    page = app.open(family.parent)
    _open_log(page)
    expect(page.locator("#log-list")).to_have_text(en("log.empty"))
    expect(page.locator("#log-prev-week")).to_be_disabled()
    expect(page.locator("#log-next-week")).to_be_disabled()
    expect(page.locator("#log-week .bar-seg")).to_have_count(0)


def test_a_failed_week_shows_the_error_and_try_again(app: App) -> None:
    family = app.new_family("Failing Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10))
    family.skip_log_questions()  # at any hour: no question (#30) over the page
    page = app.open(family.parent)
    page.route("**/api/babies/*/sleep?*", lambda route: route.abort())
    page.click("#log-btn")
    expect(page.locator("#log-retry")).to_have_text(en("log.retry"))
    expect(page.locator("#log-week-box")).to_be_hidden()
    page.unroute("**/api/babies/*/sleep?*")
    page.click("#log-retry")
    expect(page.locator("#log-week .log-day")).to_have_count(7)
    expect(page.locator("#log-list .entry")).to_have_count(1)


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_the_week_fits_small_phones_in_both_languages(app: App, lang: str, width: int) -> None:
    family = app.new_family()
    for n in range(1, 8):
        family.api.add_sleep(family.baby_id, days_ago_at(n + 1, 19, 30), days_ago_at(n, 6, 15))
        family.api.add_sleep(family.baby_id, days_ago_at(n, 9), days_ago_at(n, 10, 30))
    family.skip_log_questions()  # at any hour: no question (#30) over the page
    page = app.open(family.parent, width=width, lang=lang)
    page.click("#log-btn")
    expect(page.locator("#log-week .log-day")).to_have_count(7)
    _check_finger_sized(page, f"log week {lang} {width}")
    t = en if lang == "en" else he
    bars = _bars(page)
    assert bars[0][1] == t("today.today")
    for b in bars:
        assert b[5] >= 44 - 0.01, b
        assert b[6] >= -0.5 and b[7] <= width + 0.5, b
    for el in ("#log-prev-week", "#log-next-week", "#log-week-range", ".log-legend"):
        box = page.locator(el).bounding_box()
        assert box and box["x"] >= -0.5 and box["x"] + box["width"] <= width + 0.5, (el, box)
    # In Hebrew the rows mirror (the name on the right) but time runs left to right.
    name = page.locator("#log-week .log-day .lw-name").first.bounding_box()
    track = page.locator("#log-week .log-day .bar-track").first.bounding_box()
    assert name and track
    assert (name["x"] > track["x"]) == (lang == "he")
    ticks = page.locator("#log-ticks span").evaluate_all(
        "els => els.map(e => e.getBoundingClientRect().x)"
    )
    assert ticks == sorted(ticks), ticks
