"""The Today screen in the browser (#311, slice 4 of PRD 0002 "Quiet night").

Today says the baby's state ("Awake" / "Asleep", a minute timer, "since {time}") above one wide
button, filled while awake and outlined while asleep, with two links under it. Above the
button, Today's and Yesterday's sleep days are two bars from 07:00 to 07:00, and yesterday's
numbers come from yesterday's GET /stats row (#92: never summed in the app). A consultant gets
the state and the bars, read-only. The "Last night" card is first on Trends for both.

The bars' maths is tested in node (``tests/js/today_bars.test.cjs``); here the screen is
checked against the API's own answers, for the QA seed family (``baby-sleep qa-seed``) and for
fresh synthetic families where a test changes the log.
"""

import re
from datetime import date, datetime, timedelta
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import (
    TZ,
    Api,
    App,
    Family,
    days_ago_at,
    en,
    fmt_dur,
    he,
    keep_tap_offline,
)
from tests.e2e.test_quiet_night_day import _check as _check_finger_sized

VIOLET = "rgb(169, 153, 238)"  # --accent by day: #a999ee
QA_PARENT = "qa.parent1@example.com"
QA_CONSULTANT = "qa.consultant@example.com"

# The x of each hour mark above the bars, read in one go.
TICKS_JS = """() => [...document.querySelectorAll("#bar-ticks span")].map(
  (s) => s.getBoundingClientRect().x)"""

# The timer's box: how many lines it takes (its height over its line height), whether its
# text fits its width, and its left and right edges.
TIMER_JS = """() => {
  const el = document.getElementById("status-timer"), r = el.getBoundingClientRect();
  const lh = parseFloat(getComputedStyle(el).lineHeight);
  return { lines: Math.round(r.height / lh), fits: el.scrollWidth <= el.clientWidth + 0.5,
           left: r.left, right: r.right };
}"""

# How many lines an element's text takes: the distinct tops of its text's boxes.
TEXT_LINES_JS = """(id) => {
  const r = document.createRange();
  r.selectNodeContents(document.getElementById(id));
  return new Set([...r.getClientRects()].map((b) => Math.round(b.top))).size;
}"""

# The bars' segments as drawn: [track, kind ("nap" / "night"), left %], in page order.
SEGMENTS_JS = """() => ["bar-today", "bar-yesterday"].flatMap((id) =>
  [...document.querySelectorAll(`#${id} .bar-seg`)].map((s) => [
    id, s.classList.contains("night") ? "night" : "nap", parseFloat(s.style.left)]))"""


def _sleep_days(now: datetime) -> tuple[date, date]:
    """Today's and yesterday's sleep days at ``now`` (07:00 cut on the baby's clock)."""
    today = (now.astimezone(TZ) - timedelta(hours=7)).date()
    return today, today - timedelta(days=1)


def _seven(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, 7, tzinfo=TZ)


def _expected_line(api: Api, baby_id: str, yesterday: date, track_empty: bool) -> str | None:
    """Yesterday's line from yesterday's GET /stats?days=7 row, worded as the app does."""
    daily = api.get(f"/api/babies/{baby_id}/stats", params={"days": 7})["daily"]
    row = next((d for d in daily if d["date"] == yesterday.isoformat()), None)
    if row is None:
        return en("today.noNaps") if track_empty else None
    n = row["naps_count"]
    naps_key = "today.naps.one" if n == 1 else "today.naps"
    parts = [en(naps_key, n=n, dur=fmt_dur(row["nap_min_total"])) if n else en("today.noNaps")]
    if row["night_sleep_min"] is not None:
        parts.append(en("today.night", dur=fmt_dur(row["night_sleep_min"])))
        w = row["night_wakings"]
        if w is not None:
            parts.append(en("today.wakings.one" if w == 1 else "today.wakings", n=w))
    return " · ".join(parts)


def _expected_segments(api: Api, baby_id: str, now: datetime) -> list[list[Any]]:
    """Where the seed's sleeps fall on the two tracks, from GET /sleep, as SEGMENTS_JS reads
    them: cut at each track's 07:00 ends, coloured by the row's own night flag."""
    today, yesterday = _sleep_days(now)
    rows = api.get(f"/api/babies/{baby_id}/sleep", params={"since": _seven(yesterday).isoformat()})
    out: list[list[Any]] = []
    for track, day in (("bar-today", today), ("bar-yesterday", yesterday)):
        start, end = _seven(day), _seven(day + timedelta(days=1))
        found = []
        for r in rows:
            s = max(datetime.fromisoformat(r["start_at"]), start)
            e = min(datetime.fromisoformat(r["end_at"]) if r["end_at"] else now, end)
            if e > s:
                left = round((s - start) / (end - start) * 100, 2)
                found.append([track, "night" if r["night"] else "nap", left])
        out += sorted(found, key=lambda x: x[2])
    return out


def _log_yesterday(family: Family) -> bool:
    """The night before yesterday, yesterday's two naps and, once this morning's 07:00 has
    passed, yesterday's night (so yesterday's GET /stats row exists: /stats ends its window
    with the last completed night). True when yesterday's line is expected."""
    family.api.add_sleep(family.baby_id, days_ago_at(2, 19, 30), days_ago_at(1, 6))
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10, 15))
    family.api.add_sleep(family.baby_id, days_ago_at(1, 13), days_ago_at(1, 14, 40))
    if datetime.now(TZ).hour < 7:
        return False
    family.api.add_sleep(family.baby_id, days_ago_at(1, 19, 30), days_ago_at(0, 6))
    return True


# Hebrew's weekdays written out, Monday first (date.weekday()), as he-IL's Intl prints them.
HE_WEEKDAYS = ["יום שני", "יום שלישי", "יום רביעי", "יום חמישי", "יום שישי", "יום שבת", "יום ראשון"]


def _full_day(day: date, lang: str) -> str:
    """The day as the "since" line names an earlier one (#222): "Monday 21/12/2026"."""
    weekday = HE_WEEKDAYS[day.weekday()] if lang == "he" else day.strftime("%A")
    return f"{weekday} {day:%d/%m/%Y}"


def _not_now(page: Page) -> None:
    """Answer "Not now" to a question about the log (#30), if one opened over Today."""
    page.wait_for_load_state("networkidle")
    if page.locator("#prompt-dialog").is_visible():
        page.click("#prompt-later")
        expect(page.locator("#prompt-dialog")).to_be_hidden()


def _close_cards(page: Page) -> None:
    """Dismiss the invite card if it is shown (it is a card, not part of Today's own layout)."""
    page.wait_for_load_state("networkidle")
    if page.locator("#invite-card").is_visible():
        page.click("#invite-card-close")
        expect(page.locator("#invite-card")).to_be_hidden()


def test_awake_parent_sees_awake_since_and_the_filled_button(app: App) -> None:
    family = app.new_family("Today Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    # At midday: from 19:00 night mode turns the button red (#305), and this checks the day look.
    page = app.open(family.parent, clock=True)
    page.clock.set_system_time(days_ago_at(0, 12))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")
    expect(page.locator("#status-label")).to_have_text(en("main.awake"))
    # Four days ago, so the day comes first (#222): "since Monday 21/12/2026 14:30".
    woke = days_ago_at(4, 14, 30).date()
    expect(page.locator("#status-since")).to_have_text(
        en("main.sinceDay", day=_full_day(woke, "en"), time="14:30")
    )
    # Hours and minutes, never seconds: "94h 12m" (a no-break space between them, #78).
    expect(page.locator("#status-timer")).to_have_text(re.compile(r"^\d+h\u00a0\d\dm$"))
    big = page.locator("#big-btn")
    expect(big).not_to_have_class(re.compile(r"\bsleeping\b"))
    expect(big).to_have_css("background-color", VIOLET)
    expect(page.locator("#big-text")).to_have_text(en("main.sleep"))
    expect(page.locator("#big-icon svg")).to_have_count(1)
    box = big.bounding_box()
    assert box and round(box["height"]) == 112, box
    expect(page.locator("#earlier-btn")).to_have_text(en("main.earlierSleep"))
    expect(page.locator("#manual-btn")).to_have_text(en("main.addManually"))
    expect(page.locator("#fix-start-btn")).to_be_hidden()


def test_asleep_the_button_is_outlined_and_fix_start_time_opens_the_start_sheet(app: App) -> None:
    family = app.new_family("Asleep Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    page = app.open(family.parent)
    page.click("#big-btn")
    big = page.locator("#big-btn")
    expect(big).to_have_class(re.compile(r"\bsleeping\b"))
    expect(page.locator("#big-text")).to_have_text(en("main.wakeUp"))
    expect(big).to_have_css("background-color", "rgba(0, 0, 0, 0)")
    expect(page.locator("#status-label")).to_have_text(en("main.asleep"))
    expect(page.locator("#status-timer")).to_have_text("0m")
    expect(page.locator("#earlier-btn")).to_have_text(en("main.earlierWake"))
    expect(page.locator("#manual-btn")).to_be_hidden()
    # The running sleep shows on Today's bar.
    expect(page.locator("#bar-today .bar-seg.running")).to_have_count(1)
    expect(page.locator("#bar-today .bar-now")).to_have_count(1)

    fix = page.locator("#fix-start-btn")
    expect(fix).to_have_text(en("main.fixStart"))
    fix.click()
    expect(page.locator("#when-dialog")).to_be_visible()
    expect(page.locator("#when-title")).to_contain_text(en("when.startTitle", baby="").strip()[:8])


def test_bars_and_yesterdays_line_match_the_api(app: App, qa_seed: dict[str, Any]) -> None:
    """The QA seed family: each of the API's sleeps where its clock time falls, and yesterday's
    line equal to yesterday's GET /stats?days=7 row."""
    parent = app.auth.people[QA_PARENT]
    api = app.api(parent)
    baby_id = qa_seed["babies"]["full"]
    page = app.open(parent)
    page.locator("#view-main").wait_for()
    expect(page.locator("#today-bars")).to_be_visible()
    page.wait_for_load_state("networkidle")
    now = datetime.now(TZ)
    _, yesterday = _sleep_days(now)

    drawn = page.evaluate(SEGMENTS_JS)
    expected = _expected_segments(api, baby_id, now)
    assert [s[:2] for s in drawn] == [s[:2] for s in expected], (drawn, expected)
    for d, e in zip(drawn, expected, strict=True):
        assert abs(d[2] - e[2]) < 0.1, (d, e)
    empty = not any(s[0] == "bar-yesterday" for s in expected)
    line = _expected_line(api, baby_id, yesterday, empty)
    if line is None:
        expect(page.locator("#yesterday-line")).to_be_hidden()
    else:
        expect(page.locator("#yesterday-line")).to_have_text(line)
    expect(page.locator("#bar-ticks span")).to_have_text(["07", "13", "19", "01", "07"])


def test_an_empty_log_says_no_sleep_yet_and_no_naps(app: App) -> None:
    family = app.new_family("Empty Baby")
    page = app.open(family.parent)
    expect(page.locator("#status-label")).to_have_text(en("main.noSleepYet"))
    expect(page.locator("#status-since")).to_be_hidden()
    expect(page.locator("#status-timer")).to_be_hidden()  # no duration to show
    expect(page.locator("#bar-today .bar-seg")).to_have_count(0)
    expect(page.locator("#bar-today-note")).to_have_text(en("today.noNaps"))
    expect(page.locator("#yesterday-line")).to_have_text(en("today.noNaps"))


def test_offline_the_bars_hide_and_a_tap_is_queued(app: App) -> None:
    family = app.new_family("Offline Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10))
    family.skip_log_questions()  # at any hour: no question (#30) over the page
    page = app.open(family.parent, clock=True)  # the tap's retry on the fake clock (#559)
    expect(page.locator("#today-bars")).to_be_visible()
    page.route("**/api/**", lambda route: route.abort())
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    expect(page.locator("#today-bars")).to_be_hidden()
    page.click("#big-btn")
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    expect(page.locator("#sync-status")).to_have_text(en("sync.waiting.one"))
    expect(page.locator("#big-text")).to_have_text(en("main.wakeUp"))
    expect(page.locator("#today-bars")).to_be_hidden()
    # Back online: the tap is sent and the bars come back with it.
    page.unroute("**/api/**")
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(page.locator("#sync-status")).to_be_hidden()
    expect(page.locator("#today-bars")).to_be_visible()
    expect(page.locator("#bar-today .bar-seg.running")).to_have_count(1)


def test_consultant_sees_state_and_bars_read_only(app: App, qa_seed: dict[str, Any]) -> None:
    page = app.open(app.auth.people[QA_CONSULTANT])
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#status-label")).not_to_have_text(en("common.loading"))
    expect(page.locator("#status-timer")).not_to_be_empty()
    expect(page.locator("#today-bars")).to_be_visible()
    expect(page.locator("#yesterday-line")).to_be_visible()
    for parent_only in ("#big-btn", "#earlier-btn", "#manual-btn", "#fix-start-btn"):
        expect(page.locator(parent_only)).to_be_hidden()


# The visible blocks of Trends in order, under the top bar. Since #315 the 7 / 14 / 30 tabs, the
# headline and the median / mean switch come first, then the card, before the charts.
FIRST_ON_TRENDS_JS = """() => [...document.querySelectorAll("#view-trends > *")]
  .filter((e) => e.tagName !== "HEADER" && e.checkVisibility()
    && !["trends-days", "trends-headline", "trends-center"].includes(e.id))[0]?.id"""


@pytest.mark.parametrize("who", [QA_PARENT, QA_CONSULTANT])
def test_the_last_night_card_is_first_on_trends(
    app: App, qa_seed: dict[str, Any], who: str
) -> None:
    page = app.open(app.auth.people[who])
    if who == QA_CONSULTANT:
        page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#dash-main")).to_be_hidden()
    _not_now(page)
    page.click("#trends-btn")
    expect(page.locator("#dash-main .dash-stat").first).to_be_visible()
    assert page.evaluate(FIRST_ON_TRENDS_JS) == "dash-main"
    expect(page.locator("#dash-log")).to_have_count(0)


@pytest.mark.parametrize("lang", ["en", "he"])
def test_a_wake_up_days_ago_names_its_day_and_fits_360_by_640(app: App, lang: str) -> None:
    """#222: the last wake-up was at 06:00 three days ago. The line under the timer names the
    day ("since Monday 21/12/2026 06:00"), so it doesn't read as this morning; it stays on one
    line inside the screen, and Today still fits 360 x 640 with no card shown."""
    family = app.new_family("Hint Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(4, 19, 30), days_ago_at(3, 6))
    page = app.open(family.parent, width=360, height=640, lang=lang)
    tr = he if lang == "he" else en
    expect(page.locator("#status-label")).to_have_text(tr("main.awake"))
    day = _full_day(days_ago_at(3, 6).date(), lang)
    expect(page.locator("#status-since")).to_have_text(tr("main.sinceDay", day=day, time="06:00"))
    _not_now(page)
    _close_cards(page)
    since = page.locator("#status-since").bounding_box()
    assert since and since["x"] >= -0.5 and since["x"] + since["width"] <= 360.5, since
    assert page.evaluate(TEXT_LINES_JS, "status-since") == 1
    scroll = page.evaluate("() => [document.documentElement.scrollHeight, innerHeight]")
    assert scroll[0] <= scroll[1], scroll


@pytest.mark.parametrize("lang", ["en", "he"])
def test_today_fits_360_by_640_without_scrolling(app: App, lang: str) -> None:
    family = app.new_family("Fit Baby")
    line = _log_yesterday(family)
    page = app.open(family.parent, width=360, height=640, lang=lang)
    expect(page.locator("#today-bars")).to_be_visible()
    if line:
        expect(page.locator("#yesterday-line")).to_be_visible()
    if lang == "he":
        expect(page.locator("#big-text")).to_have_text(he("main.sleep"))
    _not_now(page)
    _close_cards(page)
    scroll = page.evaluate("() => [document.documentElement.scrollHeight, innerHeight]")
    assert scroll[0] <= scroll[1], scroll
    # The button and both links are above the tab bar.
    bar_top = page.locator("#tabbar").bounding_box()
    links = page.locator("#manual-btn").bounding_box()
    assert bar_top and links and links["y"] + links["height"] <= bar_top["y"] + 0.5


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_today_is_finger_sized_and_fits_small_phones(app: App, lang: str, width: int) -> None:
    """Awake and asleep: every control at least 44 px tall, nothing wider than the phone, the
    timer and yesterday's line inside the screen."""
    family = app.new_family("Small Baby")
    line = _log_yesterday(family)
    page = app.open(family.parent, width=width, lang=lang)
    expect(page.locator("#earlier-btn")).not_to_have_class("pending")
    expect(page.locator("#today-bars")).to_be_visible()
    _not_now(page)
    shown = ["#status-timer", "#big-btn", "#bar-today"] + (["#yesterday-line"] if line else [])
    for state in ("awake", "asleep"):
        _check_finger_sized(page, f"today {state} {lang} {width}")
        for el in shown:
            box = page.locator(el).bounding_box()
            assert box and box["x"] >= -0.5 and box["x"] + box["width"] <= width + 0.5, (el, box)
        # The two links stay on one line each (a wrapping one moved the button, #108).
        for link in page.locator(".big-links button:visible").all():
            box = link.bounding_box()
            assert box and box["height"] < 50, (state, box)
        # Time runs left to right on the bars in Hebrew too, as on the Trends charts. Read in
        # one go: the bars redraw after a tap, and a mark read mid-redraw would be missing.
        ticks = page.evaluate(TICKS_JS)
        assert ticks == sorted(ticks) and len(ticks) == 5, ticks
        if state == "awake":
            page.click("#big-btn")
            expect(page.locator("#big-btn")).to_have_class(re.compile("sleeping"))
            expect(page.locator("#fix-start-btn")).to_be_visible()
            # The bars reload after the tap: wait until they show the new running sleep.
            expect(page.locator("#bar-today .bar-seg.running")).to_have_count(1)


@pytest.mark.parametrize("hours", [12, 120])
@pytest.mark.parametrize(("width", "height"), [(320, 780), (360, 568), (390, 844)])
def test_a_long_hebrew_timer_stays_on_one_line(
    app: App, width: int, height: int, hours: int
) -> None:
    """QA on #335: from 10 h, the Hebrew timer wrapped (the minutes' unit alone on a second
    line) at 320 to 390 px, and at 360x568 that pushed the links under the button below the
    tab bar. The timer is one line, inside the screen, with the button and both links above
    the tab bar."""
    family = app.new_family("Long Baby")
    woke = datetime.now(TZ) - timedelta(hours=hours, minutes=5)
    family.api.add_sleep(family.baby_id, woke - timedelta(hours=1), woke)
    page = app.open(family.parent, width=width, height=height, lang="he")
    expect(page.locator("#status-label")).to_have_text(he("main.awake"))
    expect(page.locator("#status-timer")).to_contain_text(str(hours))
    _not_now(page)
    _close_cards(page)
    timer = page.evaluate(TIMER_JS)
    assert timer["lines"] == 1 and timer["fits"], timer
    assert timer["left"] >= -0.5 and timer["right"] <= width + 0.5, timer
    bar_top = page.locator("#tabbar").bounding_box()
    for el in ("#big-btn", "#earlier-btn", "#manual-btn"):
        box = page.locator(el).bounding_box()
        assert bar_top and box and box["y"] + box["height"] <= bar_top["y"] + 0.5, (el, box)


@pytest.mark.parametrize("lang", ["en", "he"])
def test_the_big_button_keeps_its_size_margins_and_gap(app: App, lang: str) -> None:
    """At normal text size on a 360 px phone the big button is 312 x 112 px, 24 px from the
    screen's left edge (the view's 16 px and .big-wrap's 8 px), with a 6 px gap above the
    links under it. QA on #539: a CSS comment closed early and dropped the whole .big-wrap
    rule, so the button grew to 328 px and touched the links; #479 changed the button's
    height to a minimum, which must still be 112 px here."""
    family = app.new_family("Margins Baby")
    page = app.open(family.parent, lang=lang)
    button, link = page.locator("#big-btn"), page.locator("#earlier-btn")
    expect(button).to_be_visible()
    expect(link).to_be_visible()
    b, a = button.bounding_box(), link.bounding_box()
    assert b and a
    assert (b["x"], b["width"], b["height"]) == (24, 312, 112), b
    assert a["y"] - (b["y"] + b["height"]) == pytest.approx(6, abs=0.5), (a, b)


def test_the_bars_reload_when_the_sleep_day_turns_at_seven(app: App) -> None:
    """Review on #335: at 07:00 on the baby's clock the bars move on a day, and the new
    yesterday's numbers come from a fresh GET /stats. Here yesterday's night is logged while
    the screen is open at 06:59, so only a reload at 07:00 can show it and its line."""
    family = app.new_family("Turn Baby")
    today, yesterday = _sleep_days(datetime.now(TZ))
    nap = _seven(yesterday) + timedelta(hours=3)  # 10:00 on yesterday's sleep day
    family.api.add_sleep(family.baby_id, nap, nap + timedelta(hours=1, minutes=10))
    page = app.open(family.parent, clock=True)
    # Back to 06:59 at the start of today's sleep day, and the app loads from there.
    page.clock.set_system_time(_seven(today) - timedelta(minutes=1))
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    _not_now(page)
    expect(page.locator("#bar-today .bar-seg.nap")).to_have_count(1)  # yesterday's nap is "today"
    # Yesterday's night, 19:30 to 06:00, is logged (on another phone) while this one is open.
    night_start = _seven(yesterday) + timedelta(hours=12, minutes=30)
    family.api.add_sleep(family.baby_id, night_start, _seven(today) - timedelta(hours=1))
    page.wait_for_load_state("networkidle")
    expect(page.locator("#bar-yesterday .bar-seg.night")).to_have_count(0)
    # 07:00: the screen reloads, and yesterday's bar and line have the night.
    page.clock.set_system_time(_seven(today) + timedelta(seconds=30))
    expect(page.locator("#bar-yesterday .bar-seg.night")).to_have_count(1)
    expect(page.locator("#bar-today .bar-seg")).to_have_count(0)
    line = _expected_line(family.api, family.baby_id, yesterday, track_empty=False)
    assert line and en("today.night", dur=fmt_dur(630)) in line, line
    expect(page.locator("#yesterday-line")).to_have_text(line)
