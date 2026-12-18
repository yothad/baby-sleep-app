"""Line icons in place of emoji, in the browser (#320, slice 13 of the "Quiet night" redesign).

Every control this slice changed, in English and Hebrew, on a 360 px and a 320 px phone:

* the install bar (the phone drawing, Install and its ✕), shown the way Chrome offers an
  install: a ``beforeinstallprompt`` event;
* Today's cards: the unread comments' head (the comment drawing and "Mark all as read"), the
  "taps not saved" card and the where/how card after WAKE UP, each with its drawn ✕;
* More's rows with their chevrons, Back on Add a baby and on Upload sleeps.

Each lies inside the screen and its card, nothing is cut or scrolls sideways, the ✕ buttons
are 44 x 44 px and Back is 44 px tall. Icons that point somewhere are turned round in Hebrew
(an SVG isn't turned by the text's direction, as the old angle-quote glyph was).
Synthetic family only.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, assert_fits, days_ago_at

MIN_TAP = 44

# Where an element lies against its card (the nearest of the boxes it was put in) and
# whether its own content is cut.
IN_CARD_JS = """(el) => {
  const r = el.getBoundingClientRect();
  const cards = ".install-bar, .nudge, .tags-card, .unread, .more-row, .topbar";
  const card = el.parentElement.closest(cards);
  const box = card.getBoundingClientRect();
  return {
    card: r.left >= box.left - 0.5 && r.right <= box.right + 0.5,
    cut: el.scrollWidth > el.clientWidth + 1,
  };
}"""

# Offer the install the way Chrome does: the hint was never dismissed, then the browser's
# ``beforeinstallprompt`` event (a stand-in; nothing is installed).
OFFER_INSTALL_JS = """() => {
  localStorage.removeItem("installHintDismissed");
  const e = new Event("beforeinstallprompt");
  e.prompt = () => {};
  e.userChoice = Promise.resolve({ outcome: "dismissed" });
  window.dispatchEvent(e);
}"""


def _fits(page: Page, selector: str, where: str) -> None:
    """``selector`` fits the screen, its screen's box and its card, with nothing cut."""
    assert_fits(page, selector, where)
    got = page.locator(selector).evaluate(IN_CARD_JS)
    assert got == {"card": True, "cut": False}, f"{where}: {selector} {got}"


def _finger_sized(page: Page, selector: str, square: bool) -> None:
    """At least 44 px tall (and wide, for a button that is only an icon)."""
    box = page.locator(selector).bounding_box()
    assert box is not None and box["height"] >= MIN_TAP - 0.01, (selector, box)
    if square:
        assert box["width"] >= MIN_TAP - 0.01, (selector, box)


def _one_line(page: Page, selector: str) -> None:
    """The text in ``selector`` takes one line (an icon never adds a line of its own): every
    piece of its text starts at the same height, give or take a few pixels."""
    tops = page.locator(selector).evaluate(
        """(el) => {
          const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
          const tops = [];
          for (let n = walk.nextNode(); n; n = walk.nextNode()) {
            if (!n.textContent.trim()) continue;
            const range = document.createRange();
            range.selectNodeContents(n);
            tops.push(...[...range.getClientRects()].map((r) => r.top));
          }
          return tops;
        }"""
    )
    assert tops and max(tops) - min(tops) < 4, (selector, tops)


def _today_with_every_card(app: App, lang: str, width: int) -> tuple[Family, Page]:
    """A running sleep, a consultant's comment and a tap that wasn't saved; the install bar
    offered. Returns the family and Today."""
    family = app.new_family("Noa")
    consultant = app.add_consultant(family)
    nap = family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    app.api(consultant).post(
        f"/api/babies/{family.baby_id}/comments",
        json={"body": "Was she fed?", "sleep_session_id": nap["id"]},
    )
    family.api.post(
        f"/api/babies/{family.baby_id}/sleep/start",
        json={"at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()},
    )
    me = family.api.get("/api/me")
    dropped = [
        {
            "userId": me["id"],
            "babyId": family.baby_id,
            "isSleeping": True,
            "at": (datetime.now(UTC) - timedelta(hours=3)).isoformat(),
            "kind": "otherSleep",
        }
    ]
    page = app.open(family.parent, width=width, lang=lang)
    page.evaluate(f"() => localStorage.setItem('droppedTaps', {json.dumps(json.dumps(dropped))})")
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    page.evaluate(OFFER_INSTALL_JS)
    return family, page


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_the_changed_controls_fit(app: App, lang: str, width: int) -> None:
    """Today's install bar and cards, More's rows, Add a baby's and Upload's Back."""
    _, page = _today_with_every_card(app, lang, width)
    expect(page.locator("#install-bar")).to_be_visible()
    expect(page.locator("#install-bar .install-icon")).to_be_visible()
    for sel in ("#install-text", "#install-btn", "#install-close"):
        _fits(page, sel, "install bar")
    _finger_sized(page, "#install-close", square=True)

    expect(page.locator("#unread-main .unread-head svg")).to_be_visible()
    for sel in ("#unread-main .unread-head strong", "#unread-main .unread-all"):
        _fits(page, sel, "unread comments")
    _one_line(page, "#unread-main .unread-head strong")

    expect(page.locator("#dropped-taps")).to_be_visible()
    _fits(page, "#dropped-dismiss", "taps not saved")
    _finger_sized(page, "#dropped-dismiss", square=True)

    page.click("#big-btn")  # WAKE UP: the where/how card
    expect(page.locator("#tags-card")).to_be_visible()
    _fits(page, "#tags-close", "where and how")
    _finger_sized(page, "#tags-close", square=True)

    page.click("#install-close")
    expect(page.locator("#install-bar")).to_be_hidden()

    page.click("#tab-more")
    expect(page.locator("#view-more")).to_be_visible()
    rows = page.locator("#view-more .more-row[id]:visible")  # the babies have no chevron
    assert rows.count() >= 6
    for i in range(rows.count()):
        row_id = rows.nth(i).get_attribute("id")
        _fits(page, f"#{row_id} .more-chev", "more")
        assert_fits(page, f"#{row_id}", "more")
        _one_line(page, f"#{row_id} .more-text")

    page.click("#more-add-baby")
    expect(page.locator("#add-baby-back")).to_be_visible()
    _fits(page, "#add-baby-back", "add a baby")
    _finger_sized(page, "#add-baby-back", square=False)
    page.click("#add-baby-back")

    page.click("#log-btn")
    page.set_input_files(
        "#import-file",
        {"name": "sleeps.csv", "mimeType": "text/csv", "buffer": b"start,end\n"},
    )
    expect(page.locator("#view-import")).to_be_visible()
    _fits(page, "#import-back", "upload sleeps")
    _finger_sized(page, "#import-back", square=False)


def test_the_unread_head_is_one_line_at_360_in_both_languages(app: App) -> None:
    """The comment drawing, the count and "Mark all as read" share one line at 360 px."""
    for lang in ("en", "he"):
        _, page = _today_with_every_card(app, lang, 360)
        head = page.locator("#unread-main .unread-head")
        expect(head.locator("svg")).to_be_visible()
        _one_line(page, "#unread-main .unread-head strong")
        a = head.locator("strong").bounding_box()
        b = head.locator(".unread-all").bounding_box()
        # Side by side: the two overlap vertically (not wrapped under each other).
        assert a is not None and b is not None
        assert a["y"] < b["y"] + b["height"] and b["y"] < a["y"] + a["height"], (lang, a, b)


# The transform of each visible icon that points somewhere.
DIRECTION_JS = """() => [...document.querySelectorAll(".icon-dir")]
  .filter((el) => el.checkVisibility())
  .map((el) => [el.closest("[id]").id, getComputedStyle(el).transform])"""


@pytest.mark.parametrize("lang", ["en", "he"])
def test_direction_icons_point_the_other_way_in_hebrew(app: App, lang: str) -> None:
    """On More, Add a baby and Upload sleeps, every chevron and Back arrow is turned round in
    Hebrew (``matrix(-1, ...)``) and as drawn in English (``none``)."""
    family = app.new_family()
    page = app.open(family.parent, lang=lang)
    seen: list[list[str]] = []

    def check() -> None:
        icons = page.evaluate(DIRECTION_JS)
        assert icons, "no direction icon on screen"
        for where, transform in icons:
            if lang == "he":
                assert transform.startswith("matrix(-1"), (where, transform)
            else:
                assert transform == "none", (where, transform)
        seen.extend(icons)

    page.click("#tab-more")
    expect(page.locator("#view-more")).to_be_visible()
    check()
    page.click("#more-add-baby")
    expect(page.locator("#add-baby-back")).to_be_visible()
    check()
    page.click("#add-baby-back")
    page.click("#log-btn")
    page.set_input_files(
        "#import-file",
        {"name": "sleeps.csv", "mimeType": "text/csv", "buffer": b"start,end\n"},
    )
    expect(page.locator("#import-back")).to_be_visible()
    check()
    names = {where for where, _ in seen}
    assert {"family-btn", "more-account", "add-baby-back", "import-back"} <= names
