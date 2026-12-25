"""The tab bar in the browser (#309, slice 2 of PRD 0002 "Quiet night").

A parent moves between Today, Log, Trends, Ask and More with one tab bar at the bottom (More
is its own screen since #310, tests/e2e/test_more.py). A consultant looking at a family lands
on a read-only Today, gets Today, Log, Trends and More (no Ask), and a "Families" link back
to their list. Checked at 320 and 360 px, in English and Hebrew. Synthetic families only.
"""

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, days_ago_at, en, he

AWAKE = en("main.awake")  # "Awake", from GET /sleep/status
TABS = {
    "main": "#tab-today",
    "log": "#log-btn",
    "trends": "#trends-btn",
    "chat": "#chat-btn",
    "more": "#tab-more",
}

# Each visible tab's box and whether its label fits without "…".
TAB_BOXES_JS = """() => [...document.querySelectorAll("#tabbar button")]
  .filter((b) => b.checkVisibility())
  .map((b) => { const r = b.getBoundingClientRect();
    return { id: b.id, left: r.left, right: r.right, top: r.top, bottom: r.bottom,
             height: r.height, cut: b.scrollWidth > b.clientWidth + 0.5 }; })"""


def _current(page: Page) -> list[str]:
    """The ids of the tabs marked as the current page."""
    ids: list[str] = page.locator('#tabbar [aria-current="page"]').evaluate_all(
        "els => els.map(e => e.id)"
    )
    return ids


def _check_tabs_fit(page: Page, where: str) -> None:
    """Every tab inside the screen, at least 44 px tall, its label whole; nothing wider than
    the phone."""
    width = page.evaluate("innerWidth")
    boxes = page.evaluate(TAB_BOXES_JS)
    assert boxes, where
    for b in boxes:
        assert b["left"] >= -0.5 and b["right"] <= width + 0.5, (where, b)
        assert b["height"] >= 44 - 0.01, (where, b)
        assert not b["cut"], (where, b)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), where


def _check_nothing_hidden_under_the_tabs(page: Page, view: str) -> None:
    """Scrolled to the end, the screen's last element ends above the tab bar."""
    page.wait_for_load_state("networkidle")  # Trends draws its charts after loading them
    page.wait_for_timeout(300)
    page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
    last_bottom = page.evaluate(
        """(v) => Math.max(...[...document.querySelectorAll(`#view-${v} > *`)]
             .filter((e) => e.checkVisibility()).map((e) => e.getBoundingClientRect().bottom))""",
        view,
    )
    bar_top = page.evaluate('document.getElementById("tabbar").getBoundingClientRect().top')
    assert last_bottom <= bar_top + 0.5, (view, last_bottom, bar_top)


def test_parent_moves_between_the_tabs(app: App) -> None:
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(5, 19, 30), days_ago_at(4, 6))
    page = app.open(family.parent)
    bar = page.locator("#tabbar")
    expect(bar).to_be_visible()
    assert _current(page) == ["tab-today"]
    expect(page.locator("#tabbar button:visible")).to_have_text(
        [en("tabs.today"), en("tabs.log"), en("tabs.trends"), en("tabs.ask"), en("tabs.more")]
    )

    for view, tab in [("log", "#log-btn"), ("trends", "#trends-btn"), ("chat", "#chat-btn")]:
        page.click(tab)
        expect(page.locator(f"#view-{view}")).to_be_visible()
        expect(bar).to_be_visible()
        assert _current(page) == [tab[1:]], view
    page.click("#tab-today")
    expect(page.locator("#view-main")).to_be_visible()
    assert _current(page) == ["tab-today"]
    # Add stays on Today.
    page.click("#manual-btn")
    expect(page.locator("#manual-dialog")).to_be_visible()
    page.click("#manual-cancel")

    # More opens the More screen (#310).
    page.click("#tab-more")
    expect(page.locator("#view-more")).to_be_visible()
    expect(page.locator("#account-dialog")).to_be_hidden()
    assert _current(page) == ["tab-more"]

    # Screens that aren't tabs have no tab bar: the weekly summary, add several.
    page.click("#weekly-btn")
    expect(page.locator("#view-summary")).to_be_visible()
    expect(bar).to_be_hidden()
    page.click("#weekly-back")
    expect(page.locator("#view-more")).to_be_visible()
    expect(bar).to_be_visible()
    # The consultant's way back isn't there for a parent.
    expect(page.locator(".families-open:visible")).to_have_count(0)


def test_parent_switching_baby_on_more_lands_on_today(app: App) -> None:
    """The baby pickers on Today and the Log became More's baby list (#310): a switch opens
    the other baby's Today, and the Log then shows that baby too."""
    family = app.new_family("First Baby")
    second = family.api.post(
        "/api/babies", json={"name": "Second Baby", "timezone": "Asia/Jerusalem"}
    )
    page = app.open(family.parent, baby_id=family.baby_id)
    page.click("#log-btn")
    expect(page.locator("#log-baby")).to_have_text("First Baby")
    page.click("#tab-more")
    page.locator(f'#baby-list [data-id="{second["id"]}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#tabbar")).to_be_visible()
    assert _current(page) == ["tab-today"]
    page.click("#log-btn")
    expect(page.locator("#log-baby")).to_have_text("Second Baby")


def test_chat_send_box_sits_above_the_tabs(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent)
    page.click("#chat-btn")
    expect(page.locator("#chat-form textarea")).to_be_visible()
    footer = page.locator(".chat-footer").bounding_box()
    bar = page.locator("#tabbar").bounding_box()
    assert footer and bar and footer["y"] + footer["height"] <= bar["y"] + 0.5, (footer, bar)


def test_consultant_lands_on_a_read_only_today_without_ask(app: App) -> None:
    family = app.new_family("Read Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(5, 19, 30), days_ago_at(4, 6))
    consultant = app.add_consultant(family)
    page = app.open(consultant)
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)

    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    expect(page.locator("#view-main")).to_be_visible()
    # The state from GET /sleep/status, and nothing that writes.
    expect(page.locator("#status-label")).to_contain_text(AWAKE)
    for parent_only in (
        "#big-btn",
        "#earlier-btn",
        "#manual-btn",
        "#fix-start-btn",
        "#invite-card",
        "#tags-card",
    ):
        expect(page.locator(parent_only)).to_be_hidden()
    expect(page.locator("#chat-btn")).to_be_hidden()
    expect(page.locator("#tabbar button:visible")).to_have_text(
        [en("tabs.today"), en("tabs.log"), en("tabs.trends"), en("tabs.more")]
    )
    assert _current(page) == ["tab-today"]

    # The last-night card is on Trends (#311), not on the log.
    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    page.click("#trends-btn")
    expect(page.locator("#view-trends")).to_be_visible()
    expect(page.locator("#dash-main")).to_be_visible()
    page.click("#tab-today")
    expect(page.locator("#status-label")).to_contain_text(AWAKE)
    page.evaluate('() => document.dispatchEvent(new Event("visibilitychange"))')
    page.wait_for_load_state("networkidle")
    assert posts == [], posts

    # Back to "My families" from a tab screen.
    back = page.locator("#view-main .families-open")
    expect(back).to_have_text(en("nav.families"))
    back.click()
    expect(page.locator("#view-clients")).to_be_visible()
    expect(page.locator("#tabbar")).to_be_hidden()


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_the_tabs_fit_a_small_phone(app: App, lang: str, width: int) -> None:
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(5, 19, 30), days_ago_at(4, 6))
    page = app.open(family.parent, width=width, lang=lang)
    expect(page.locator("#earlier-btn")).not_to_have_class("pending")
    if lang == "he":
        expect(page.locator("#tab-today")).to_have_text(he("tabs.today"))
    for view, tab in TABS.items():
        page.click(tab)
        expect(page.locator(f"#view-{view}")).to_be_visible()
        _check_tabs_fit(page, f"{view} {lang} {width}")
        if view != "chat":  # the chat's send box is checked on its own
            _check_nothing_hidden_under_the_tabs(page, view)

    # The consultant's four tabs and the "Families" link fit too.
    consultant = app.add_consultant(family)
    cons = app.open(consultant, width=width, lang=lang)
    cons.locator(f'.client[data-id="{family.baby_id}"]').click()
    for view in ("main", "log", "trends", "more"):
        cons.click(TABS[view])
        expect(cons.locator(f"#view-{view}")).to_be_visible()
        # The way back to "My families": the top bar's link, or More's row (#310).
        back = "#more-families" if view == "more" else f"#view-{view} .families-open"
        expect(cons.locator(back)).to_be_visible()
        _check_tabs_fit(cons, f"consultant {view} {lang} {width}")
