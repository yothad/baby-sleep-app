"""Today with the phone's large text setting (#356).

A parent who turns the phone's text up (tired eyes, 3 a.m.) still gets a working Today: no
sideways scrolling, the big button and the links under it inside the screen, the day bars'
hour marks apart from each other, and whole tab labels. Large text is made two ways, as QA
found the bug:

- ``w240``: Chrome on Android with text scaling at 150% on a 360 px phone lays the page out
  at 360 / 1.5 = 240 CSS px;
- ``font150``: 360 px wide with ``html { font-size: 150% }``, what the rem-based text does
  with a larger default font size.

``normal320`` runs the same checks at the normal size on the narrowest phone, so the rules
hold at every size (the normal layout itself is pinned by test_today.py and test_tabs.py).

The day bars' rule (spec, 24 Dec): no two hour marks' boxes overlap (and the marks stay in
the screen). Checked awake, asleep (the button says Wake up) and for a consultant, in English
and Hebrew. Synthetic families only.
"""

import itertools
import re

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, days_ago_at
from tests.e2e.test_tabs import _check_tabs_fit

# name: (viewport width, viewport height, root font size or None)
MODES = {
    "w240": (240, 520, None),
    "font150": (360, 780, "150%"),
    "normal320": (320, 640, None),
}

# The hour marks above the bars: each one's left and right edge, in the order they're drawn.
TICK_BOXES_JS = """() => [...document.querySelectorAll("#bar-ticks span")].map((s) => {
  const r = s.getBoundingClientRect(); return [r.left, r.right]; })"""

# The visible labels next to (or above) the bars whose text is cut ("Yester…", "no na").
CUT_BAR_LABELS_JS = """() => [...document.querySelectorAll(".bar-name, .bar-note")]
  .filter((e) => e.checkVisibility() && e.scrollWidth > e.clientWidth + 0.5)
  .map((e) => e.textContent)"""


def _open(app: App, family: Family, mode: str, lang: str, who: str = "parent") -> Page:
    """Today for the family's parent (or a consultant of it) in large-text ``mode``."""
    width, height, root_font = MODES[mode]
    if who == "parent":
        page = app.open(family.parent, width=width, height=height, lang=lang)
    else:
        page = app.open(app.add_consultant(family), width=width, height=height, lang=lang)
        page.locator(f'.client[data-id="{family.baby_id}"]').click()
    if root_font:
        page.add_style_tag(content=f"html {{ font-size: {root_font} }}")
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#today-bars")).to_be_visible()
    page.wait_for_load_state("networkidle")
    return page


def _check_today_fits(page: Page, where: str) -> None:
    """No sideways scroll; the visible big button and links inside the screen; the hour marks
    apart and inside the screen; the bars' labels and the tab labels whole."""
    width = page.evaluate("document.documentElement.clientWidth")
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    ), where
    for sel in ("#big-btn", "#earlier-btn", "#manual-btn", "#fix-start-btn"):
        if not page.locator(sel).is_visible():
            continue
        box = page.locator(sel).bounding_box()
        assert box and box["x"] >= -0.5 and box["x"] + box["width"] <= width + 0.5, (where, sel)
    ticks = page.evaluate(TICK_BOXES_JS)
    assert len(ticks) == 5, (where, ticks)
    assert ticks[0][0] >= -0.5 and ticks[-1][1] <= width + 0.5, (where, ticks)
    for a, b in itertools.pairwise(ticks):
        assert a[1] <= b[0], (where, "hour marks overlap", ticks)
    assert page.evaluate(CUT_BAR_LABELS_JS) == [], where
    _check_tabs_fit(page, where)


def _family(app: App) -> Family:
    """A family with yesterday's naps and night on the bars, and no question over Today."""
    family = app.new_family("Large Text Baby")
    family.api.add_sleep(family.baby_id, days_ago_at(2, 19, 30), days_ago_at(1, 6))
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10, 15))
    family.api.add_sleep(family.baby_id, days_ago_at(1, 13), days_ago_at(1, 14, 40))
    family.skip_log_questions()
    return family


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("mode", list(MODES))
def test_parent_today_fits_with_large_text(app: App, mode: str, lang: str) -> None:
    """Awake ("Start sleep", "Fell asleep earlier", "Add a past sleep"), then asleep ("Wake
    up", "Woke up earlier", "Fix start time") with the running sleep on Today's bar."""
    page = _open(app, _family(app), mode, lang)
    expect(page.locator("#earlier-btn")).not_to_have_class(re.compile(r"\bpending\b"))
    _check_today_fits(page, f"awake {mode} {lang}")
    page.click("#big-btn")
    expect(page.locator("#big-btn")).to_have_class(re.compile(r"\bsleeping\b"))
    expect(page.locator("#fix-start-btn")).to_be_visible()
    expect(page.locator("#bar-today .bar-seg.running")).to_have_count(1)
    _check_today_fits(page, f"asleep {mode} {lang}")


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("mode", list(MODES))
def test_consultant_today_fits_with_large_text(app: App, mode: str, lang: str) -> None:
    """A consultant's Today: no big button, the day bars and the tabs only."""
    page = _open(app, _family(app), mode, lang, who="consultant")
    expect(page.locator("#big-btn")).to_be_hidden()
    _check_today_fits(page, f"consultant {mode} {lang}")
