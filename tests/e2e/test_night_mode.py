"""Night mode in the browser: the app turns dim red and amber at night.

During the baby's night (19:00 to 07:00 in the baby's timezone) the page is
``data-theme="night"`` and every colour is a red or an amber (no blue, green or white:
the light that wakes people in a dark room).
Account has the choice Automatic / Always on / Off, kept on the phone.

The page's clock is set by the test (Playwright's fake clock). The app looks at the clock
once a minute and whenever it comes back to the front; the tests use the second, by sending
the page the same event. Synthetic family only.
"""

import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import TZ, App, days_ago_at, en, he, new_person, show_log_day

NIGHT_BG = "rgb(12, 10, 9)"  # --bg at night
DAY_BG = "rgb(11, 10, 15)"  # --bg by day

# Every colour an element on screen is drawn with (text, background, borders), for the
# elements that are visible; fully see-through ones are left out.
COLOURS_JS = """() => {
  const out = [];
  for (const el of document.querySelectorAll("body, body *")) {
    if (!el.checkVisibility()) continue;
    const cs = getComputedStyle(el);
    for (const prop of ["color", "backgroundColor", "borderTopColor", "borderBottomColor"]) {
      const m = /rgba?\\((\\d+), (\\d+), (\\d+)(?:, ([\\d.]+))?\\)/.exec(cs[prop]);
      if (!m || m[4] === "0") continue;
      const who = el.tagName + (el.id ? "#" + el.id : "") + "." + el.className;
      out.push([who, prop, +m[1], +m[2], +m[3]]);
    }
  }
  return out;
}"""

# Every colour the trends charts draw with (SVG fill and stroke), for the visible shapes.
CHART_COLOURS_JS = """() => {
  const out = [];
  for (const el of document.querySelectorAll("#trends-charts svg *")) {
    // A shape with no width and no height draws nothing (the legend's scrollbar, shown only
    // when it overflows). Grid and axis lines have one of the two and are checked.
    const box = el.getBoundingClientRect();
    if (!el.checkVisibility() || (box.width === 0 && box.height === 0)) continue;
    const cs = getComputedStyle(el);
    for (const prop of ["fill", "stroke"]) {
      const m = /rgba?\\((\\d+), (\\d+), (\\d+)(?:, ([\\d.]+))?\\)/.exec(cs[prop]);
      if (!m || m[4] === "0") continue;
      const chart = el.closest(".trend-card").dataset.chart;
      const who = el.tagName + "." + (el.getAttribute("class") || "") + " in " + chart;
      out.push([who + " " + prop, +m[1], +m[2], +m[3]]);
    }
  }
  return out;
}"""


# Every colour the line icons draw with (#320): the computed SVG fill and stroke of each visible
# shape in any inline SVG (currentColor gives the text's colour). The charts' own are in
# CHART_COLOURS_JS.
ICON_COLOURS_JS = """() => {
  const out = [];
  for (const el of document.querySelectorAll("svg *")) {
    if (!el.checkVisibility() || el.closest("#trends-charts")) continue;
    const cs = getComputedStyle(el);
    for (const prop of ["fill", "stroke"]) {
      const m = /rgba?\\((\\d+), (\\d+), (\\d+)(?:, ([\\d.]+))?\\)/.exec(cs[prop]);
      if (!m || m[4] === "0") continue;
      const svg = el.closest("svg");
      const who = (svg.closest("[id]")?.id || "") + " svg." + (svg.getAttribute("class") || "");
      out.push([who + " " + prop, +m[1], +m[2], +m[3]]);
    }
  }
  return out;
}"""


def _at(page: Page, hour: int, minute: int = 0, tz: ZoneInfo = TZ) -> None:
    """Set the clock to ``hour``:``minute`` today in ``tz`` (the baby's timezone; the
    phone's is TZ) and bring the app to the front."""
    now = datetime.now(tz).replace(hour=hour, minute=minute, second=0, microsecond=0)
    page.clock.set_system_time(now)
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')


def _is_night(page: Page) -> None:
    expect(page.locator("html")).to_have_attribute("data-theme", "night")
    expect(page.locator("body")).to_have_css("background-color", NIGHT_BG)


def _is_day(page: Page) -> None:
    expect(page.locator("html")).not_to_have_attribute("data-theme", "night")
    expect(page.locator("body")).to_have_css("background-color", DAY_BG)


def _open_account(page: Page) -> None:
    page.click("#tab-more")  # Account is on More (#310)
    page.click("#more-account")
    expect(page.locator("#account-dialog")).to_be_visible()


def test_the_look_follows_the_babys_night(app: App) -> None:
    """Day until 18:59, night from 19:00, day again at 07:00; the phone's own bar follows."""
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    bar = page.locator('meta[name="theme-color"]')
    _at(page, 18, 59)
    _is_day(page)
    _at(page, 19, 0)
    _is_night(page)
    expect(bar).to_have_attribute("content", "#0c0a09")
    _at(page, 6, 59)
    _is_night(page)
    _at(page, 7, 0)
    _is_day(page)
    expect(bar).to_have_attribute("content", "#0b0a0f")


def test_the_babys_timezone_decides_not_the_phones(app: App) -> None:
    """A baby in New York, a phone in Jerusalem: at 22:00 in New York (05:00 on the phone,
    the next morning) it is night; at 12:00 in New York (19:00 on the phone) it is day."""
    new_york = ZoneInfo("America/New_York")
    family = app.new_family()
    other = family.api.post("/api/babies", json={"name": "Far Baby", "timezone": str(new_york)})
    page = app.open(family.parent, clock=True)
    page.evaluate(f"() => localStorage.setItem('babyId', '{other['id']}')")
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    _at(page, 22, 0, new_york)
    _is_night(page)
    _at(page, 12, 0, new_york)
    _is_day(page)


def test_the_choice_in_account(app: App) -> None:
    """Always on at noon, Off at night, and the choice is still there after a reload."""
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    _at(page, 12)
    _open_account(page)
    choice = page.locator("#night-mode-select")
    expect(choice).to_have_value("auto")
    expect(choice.locator("option").first).to_have_text(
        en("nightMode.auto", start="19:00", end="07:00")
    )
    choice.select_option("on")
    _is_night(page)
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    _is_night(page)
    _open_account(page)
    expect(choice).to_have_value("on")
    _at(page, 22)
    choice.select_option("off")
    _is_day(page)
    choice.select_option("auto")
    _is_night(page)


def test_no_blue_green_or_white_at_night(app: App) -> None:
    """On the main screen (with an unread comment and the "not saved" card, #320), the add
    sheet, the log (with a night and a nap), a sleep's sheet with a comment (#314), More,
    Add a baby, the Account sheet and Trends with its charts drawn (#315), every colour drawn
    at night has red >= green >= blue: the text, the boxes and the line icons' strokes."""
    family = app.new_family()
    nap = family.api.add_sleep(family.baby_id, days_ago_at(4, 9), days_ago_at(4, 10))
    family.api.add_sleep(family.baby_id, days_ago_at(5, 19, 30), days_ago_at(4, 6))
    consultant = app.add_consultant(family)
    app.api(consultant).post(
        f"/api/babies/{family.baby_id}/comments",
        json={"body": "Was she fed?", "sleep_session_id": nap["id"]},
    )
    # A tap the server refused, kept on this phone: the "not saved" card with its drawn ✕.
    dropped = {
        "userId": family.api.get("/api/me")["id"],
        "babyId": family.baby_id,
        "isSleeping": True,
        "at": days_ago_at(1, 21).isoformat(),
        "kind": "otherSleep",
    }
    page = app.open(family.parent, clock=True)
    page.evaluate(f"() => localStorage.setItem('droppedTaps', {json.dumps(json.dumps([dropped]))})")
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    _at(page, 22)
    _is_night(page)

    def check(where: str) -> None:
        rows = page.evaluate(COLOURS_JS)
        assert len(rows) > 20, where
        bad = [r for r in rows if not r[2] >= r[3] >= r[4]]
        assert bad == [], f"{where}: not red or amber: {bad[:5]}"
        icons = page.evaluate(ICON_COLOURS_JS)
        assert icons, f"{where}: no line icon measured"
        bad = [r for r in icons if not r[1] >= r[2] >= r[3]]
        assert bad == [], f"{where}: icons not red or amber: {bad[:5]}"

    expect(page.locator("#unread-main .unread-head svg")).to_be_visible()
    expect(page.locator("#dropped-dismiss svg")).to_be_visible()
    check("main, with an unread comment and a tap not saved")
    page.click("#manual-btn")
    expect(page.locator("#manual-dialog")).to_be_visible()
    page.locator("#manual-tags .tag-chip").first.click()  # a pressed (violet) chip too
    check("add a sleep")
    page.click("#manual-cancel")
    page.get_by_role("button", name=en("tabs.log")).click()
    expect(page.locator("#view-log")).to_be_visible()
    show_log_day(page, days_ago_at(4, 9))  # the nap's day under the week's bars (#312)
    expect(page.locator("#view-log .entry").first).to_be_visible()
    # The week's bars (#312) are measured too: a night and a nap.
    expect(page.locator("#log-week .bar-seg.night")).not_to_have_count(0)
    expect(page.locator("#log-week .bar-seg.nap")).not_to_have_count(0)
    assert any("bar-seg" in r[0] for r in page.evaluate(COLOURS_JS))
    check("log")
    page.locator("#view-log .entry").first.click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    page.fill("#sleep-comment-form textarea", "Slept well.")
    page.click("#sleep-comment-form button[type=submit]")
    expect(page.locator("#sleep-comments .bubble .del")).to_be_visible()
    check("one sleep, with a comment")
    page.click("#sleep-close")
    page.click("#tab-more")
    expect(page.locator("#view-more")).to_be_visible()
    check("more")
    page.click("#more-add-baby")  # Back with its arrow (#320)
    expect(page.locator("#add-baby-back svg")).to_be_visible()
    check("add a baby")
    page.click("#add-baby-back")
    page.click("#more-account")
    expect(page.locator("#account-dialog")).to_be_visible()
    check("account")
    page.click("#account-close")
    # Trends (#315), with the charts drawn: the page's colours and the charts' own (SVG fills
    # and strokes, the night and nap bars with their gap included).
    page.click("#trends-btn")
    expect(page.locator(".trend-card .main-svg").first).to_be_visible()
    check("trends")
    drawn = page.evaluate(CHART_COLOURS_JS)
    assert len(drawn) > 10
    bad = [r for r in drawn if not r[1] >= r[2] >= r[3]]
    assert bad == [], f"trends charts: not red or amber: {bad[:5]}"


@pytest.mark.parametrize("width", [320, 360])
def test_the_choice_fits_in_hebrew(app: App, width: int) -> None:
    """The new line in Account doesn't make the sheet wider than a small phone, in Hebrew."""
    family = app.new_family()
    page = app.open(family.parent, width=width, lang="he")
    _open_account(page)
    choice = page.locator("#night-mode-select")
    expect(choice.locator("option").first).to_have_text(
        he("nightMode.auto", start="19:00", end="07:00")
    )
    assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
    box = choice.bounding_box()
    assert box is not None and box["x"] >= 0 and box["x"] + box["width"] <= width


def test_today_asleep_with_its_bars_is_red_and_amber_at_night(app: App) -> None:
    """Today while asleep (#311): the outlined button, its line icon, the darker page, the two
    bars with a nap, a night and the running sleep, and yesterday's line: red and amber only."""
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(2, 19, 30), days_ago_at(1, 6))
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10))
    family.api.post(f"/api/babies/{family.baby_id}/sleep/start")
    page = app.open(family.parent, clock=True)
    _at(page, 22)
    _is_night(page)
    expect(page.locator("#big-btn")).to_have_class(re.compile(r"\bsleeping\b"))
    expect(page.locator("#today-bars")).to_be_visible()
    expect(page.locator("#bar-yesterday .bar-seg")).not_to_have_count(0)
    rows = page.evaluate(COLOURS_JS)
    assert any("bar-seg" in r[0] for r in rows), "the bars are measured"
    bad = [r for r in rows if not r[2] >= r[3] >= r[4]]
    assert bad == [], f"Today asleep: not red or amber: {bad[:5]}"
    # The icon is drawn in the button's own colour (currentColor), so it is the same red.
    stroke = page.evaluate('() => getComputedStyle(document.querySelector("#big-icon svg")).stroke')
    m = re.match(r"rgb\((\d+), (\d+), (\d+)\)", stroke)
    assert m and int(m[1]) >= int(m[2]) >= int(m[3]), stroke


def test_weekly_summary_and_ask_are_red_and_amber_at_night(app: App) -> None:
    """The weekly summary (table, "vs last week", comments, the three actions) and Ask (a
    question, an answer and the fixed emergency reply, which keeps a look of its own) in the
    "Quiet night" look (#316): red and amber only at night."""
    family = app.new_family()
    for d in (6, 5, 4, 3):
        family.api.add_sleep(family.baby_id, days_ago_at(d, 19, 30), days_ago_at(d - 1, 6))
    family.skip_log_questions()  # at any hour: no question (#30) over the page
    history = [
        {"id": "1", "role": "user", "content": "How did she sleep?", "kind": None},
        {"id": "2", "role": "assistant", "content": "She slept 10h 30m.", "kind": None},
        {"id": "3", "role": "user", "content": "She is not breathing", "kind": None},
        {
            "id": "4",
            "role": "assistant",
            "content": "Call emergency services.",
            "kind": "emergency",
        },
    ]
    page = app.open(family.parent, clock=True)
    page.add_init_script("navigator.share = () => Promise.resolve();")
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    page.route(
        re.compile(r".*/api/babies/[^/]+/chat$"),
        lambda route: route.fulfill(
            status=200, content_type="application/json", body=json.dumps(history)
        ),
    )
    _at(page, 22)
    _is_night(page)

    def check(where: str) -> None:
        rows = page.evaluate(COLOURS_JS)
        assert len(rows) > 20, where
        bad = [r for r in rows if not r[2] >= r[3] >= r[4]]
        assert bad == [], f"{where}: not red or amber: {bad[:5]}"

    page.click("#tab-more")
    page.click("#weekly-btn")
    expect(page.locator("#weekly")).to_be_visible()
    expect(page.locator("#weekly-share")).to_be_visible()
    check("weekly summary")

    page.click("#weekly-back")
    page.click("#chat-btn")
    emergency = page.locator(".chat-msg.emergency")
    expect(emergency).to_be_visible()
    check("ask")
    # The emergency reply keeps its own look: a filled block, unlike a plain answer.
    plain = page.locator(".chat-msg.assistant:not(.emergency)").first
    assert emergency.evaluate("el => getComputedStyle(el).backgroundColor") != plain.evaluate(
        "el => getComputedStyle(el).backgroundColor"
    )


def test_the_people_sheets_are_red_and_amber_at_night(app: App) -> None:
    """The invite sheet with the consultant's card chosen, Family (a consultant with days left,
    a pending invitation) and Account (#318): red and amber only."""
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    _at(page, 22)
    _is_night(page)

    def check(where: str) -> None:
        rows = page.evaluate(COLOURS_JS)
        assert len(rows) > 20, where
        bad = [r for r in rows if not r[2] >= r[3] >= r[4]]
        assert bad == [], f"{where}: not red or amber: {bad[:5]}"

    page.click("#tab-more")
    page.click("#family-btn")
    page.click("#invite-open")
    page.locator("#invite-role label:has(input[value=consultant])").click()
    expect(page.locator("#invite-until-label")).to_be_visible()
    check("invite")
    page.click("#invite-close")
    page.click("#family-close")
    app.add_consultant(family)
    family.api.post(
        f"/api/babies/{family.baby_id}/invitations",
        json={"email": new_person("partner").email, "role": "parent"},
    )
    page.click("#family-btn")
    expect(page.locator("#pending-list [data-act=revoke]")).to_be_visible()
    check("family")
    page.click("#family-close")
    page.click("#more-account")
    expect(page.locator("#account-dialog")).to_be_visible()
    check("account")


def test_the_consultant_screens_are_red_and_amber_at_night(app: App) -> None:
    """My families (an active family with days left and an ended one, "access ended" in the
    warning colour) and Add a family (#319), at 22:00 on the phone's clock: no baby is chosen
    there, so the phone's clock decides (§13). Red and amber only."""
    consultant = app.auth.add(new_person("consultant", "consultant"))
    for name in ("Night Baby", "Ended Baby"):
        family = app.new_family(name)
        until = (datetime.now(TZ) + timedelta(days=30)).isoformat()
        app.join(family, consultant, "consultant", until)
        if name == "Ended Baby":
            members = family.api.get(f"/api/babies/{family.baby_id}/members")["members"]
            [me] = [m for m in members if m["email"] == consultant.email]
            family.api.client.patch(
                f"/api/babies/{family.baby_id}/members/{me['id']}", json={"end_now": True}
            ).raise_for_status()
    page = app.open(consultant, clock=True)
    _at(page, 22)
    _is_night(page)

    def check(where: str) -> None:
        rows = page.evaluate(COLOURS_JS)
        assert len(rows) > 10, where
        bad = [r for r in rows if not r[2] >= r[3] >= r[4]]
        assert bad == [], f"{where}: not red or amber: {bad[:5]}"

    expect(page.locator("#client-list .sub.ended")).to_be_visible()
    check("my families")
    page.click("#add-family-btn")
    expect(page.locator("#view-add-family")).to_be_visible()
    check("add a family")


def test_outline_buttons_have_a_visible_outline_day_and_night(app: App) -> None:
    """#324: Account's outline buttons ("Change password", "Log out") are drawn with
    --outline, not the faint --line of the dividers, by day and at night."""
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    _at(page, 12)
    _is_day(page)
    _open_account(page)
    logout = page.locator("#logout-btn")
    expect(logout).to_have_css("border-top-color", "rgb(108, 105, 120)")  # #6c6978
    page.click("#account-close")
    _at(page, 22)
    _is_night(page)
    _open_account(page)
    expect(logout).to_have_css("border-top-color", "rgb(142, 90, 72)")  # #8e5a48
