"""Today with the phone's large text setting (#356).

A parent who turns the phone's text up (tired eyes, 3 a.m.) still gets a working Today: no
sideways scrolling, the big button and the links under it inside the screen, the day bars'
hour marks apart from each other, and whole tab labels. Large text is made two ways, as QA
found the bug:

- ``w240``: Chrome on Android with text scaling at 150% on a 360 px phone lays the page out
  at 360 / 1.5 = 240 CSS px;
- ``font150``: 360 px wide with ``html { font-size: 150% }``, what the rem-based text does
  with a larger default font size.

- ``font200`` / ``font200w320``: a 200% root font on a 360 px and a 320 px phone (#479);
- ``w240font150``: both at once, 240 px wide with a 150% root font (#479; probably rare).

``normal320`` runs the same checks at the normal size on the narrowest phone, so the rules
hold at every size (the normal layout itself is pinned by test_today.py and test_tabs.py).

The status timer (#479) is checked with "12h 05m" (a long, two-digit-hours duration), fully
inside the screen and on one line; the big button's label inside the button; and the parent's
invite card's Invite and ✕ inside the screen, with ✕ closing the card.

The day bars' rule (spec, 24 Dec): no two hour marks' boxes overlap (and the marks stay in
the screen). Checked awake, asleep (the button says Wake up) and for a consultant, in English
and Hebrew. Synthetic families only.
"""

import itertools
import re

import pytest
from playwright.sync_api import FloatRect, Page, expect

from tests.e2e.harness import App, Family, days_ago_at, fmt_dur
from tests.e2e.test_tabs import _check_tabs_fit

# name: (viewport width, viewport height, root font size or None)
MODES = {
    "w240": (240, 520, None),
    "font150": (360, 780, "150%"),
    "normal320": (320, 640, None),
    "font200": (360, 780, "200%"),
    "font200w320": (320, 640, "200%"),
    "w240font150": (240, 520, "150%"),
}

# The hour marks above the bars: each one's left and right edge, in the order they're drawn.
TICK_BOXES_JS = """() => [...document.querySelectorAll("#bar-ticks span")].map((s) => {
  const r = s.getBoundingClientRect(); return [r.left, r.right]; })"""

# The visible labels next to (or above) the bars whose text is cut ("Yester…", "no na").
CUT_BAR_LABELS_JS = """() => [...document.querySelectorAll(".bar-name, .bar-note")]
  .filter((e) => e.checkVisibility() && e.scrollWidth > e.clientWidth + 0.5)
  .map((e) => e.textContent)"""


# The status timer showing ``text`` (set here and measured in the same step, so the app's
# once-a-minute tick can't change it in between): the text's own box (a Range: the element
# itself is as wide as its column, whatever its text) and its font size.
TIMER_BOX_JS = """(text) => {
  const el = document.getElementById("status-timer");
  el.textContent = text;
  const range = document.createRange(); range.selectNodeContents(el);
  const r = range.getBoundingClientRect();
  return {left: r.left, right: r.right, height: r.height,
          font: parseFloat(getComputedStyle(el).fontSize)};
}"""


# The words of the big button's label that are split over two lines (a word whose text
# boxes are on more than one line), e.g. "התח" / "לת".
SPLIT_LABEL_WORDS_JS = """() => {
  const node = document.getElementById("big-text").firstChild;
  const split = []; let at = 0;
  for (const word of node.textContent.split(" ")) {
    const range = document.createRange();
    range.setStart(node, at); range.setEnd(node, at + word.length);
    const tops = new Set([...range.getClientRects()].map((r) => Math.round(r.top)));
    if (tops.size > 1) split.push(word);
    at += word.length + 1;
  }
  return split;
}"""


def _inside(box: FloatRect | None, outer: FloatRect) -> bool:
    """Whether ``box`` (a Playwright bounding box) lies fully inside ``outer``, to half a pixel."""
    return bool(
        box
        and box["x"] >= outer["x"] - 0.5
        and box["y"] >= outer["y"] - 0.5
        and box["x"] + box["width"] <= outer["x"] + outer["width"] + 0.5
        and box["y"] + box["height"] <= outer["y"] + outer["height"] + 0.5
    )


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


def _check_parent_today_fits(page: Page, where: str, lang: str) -> None:
    """``_check_today_fits``, and what only a parent has: the timer with a long duration fully
    inside the screen on one line, the big button's label inside the button, and the invite
    card's Invite and ✕ inside the screen (#479)."""
    _check_today_fits(page, where)
    width = page.evaluate("document.documentElement.clientWidth")
    timer = page.evaluate(TIMER_BOX_JS, fmt_dur(12 * 60 + 5, lang))
    assert timer["left"] >= -0.5 and timer["right"] <= width + 0.5, (where, "timer", timer)
    assert timer["height"] < 1.6 * timer["font"], (where, "timer on one line", timer)
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    ), (where, "with the long timer")
    button = page.locator("#big-btn").bounding_box()
    assert button and _inside(page.locator("#big-text").bounding_box(), button), (where, "label")
    screen: FloatRect = {"x": 0, "y": -1e6, "width": width, "height": 2e6}  # sideways only
    for sel in ("#invite-card-btn", "#invite-card-close"):
        assert _inside(page.locator(sel).bounding_box(), screen), (where, sel)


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
    expect(page.locator("#invite-card")).to_be_visible()  # a parent alone: a free seat
    expect(page.locator("#invite-card")).not_to_have_class(re.compile(r"\bpending\b"))
    _check_parent_today_fits(page, f"awake {mode} {lang}", lang)
    if mode == "normal320":
        # At normal text size the invite card keeps its one row: Invite and ✕ side by side,
        # centred on the same line (with large text Invite moves under ✕, #479).
        invite = page.locator("#invite-card-btn").bounding_box()
        close = page.locator("#invite-card-close").bounding_box()
        assert invite and close
        middle = [box["y"] + box["height"] / 2 for box in (invite, close)]
        assert middle[0] == pytest.approx(middle[1], abs=1), (invite, close)
    # "Start sleep" / "התחלת שינה" breaks only between its words (QA on #539); a one-word
    # label wider than the button ("התעורר/ה") may break inside it.
    assert page.evaluate(SPLIT_LABEL_WORDS_JS) == [], f"awake {mode} {lang}"
    page.click("#big-btn")
    expect(page.locator("#big-btn")).to_have_class(re.compile(r"\bsleeping\b"))
    expect(page.locator("#fix-start-btn")).to_be_visible()
    expect(page.locator("#bar-today .bar-seg.running")).to_have_count(1)
    _check_parent_today_fits(page, f"asleep {mode} {lang}", lang)
    # The invite card's ✕ is reachable, and closes it.
    page.click("#invite-card-close")
    expect(page.locator("#invite-card")).to_be_hidden()


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("mode", list(MODES))
def test_consultant_today_fits_with_large_text(app: App, mode: str, lang: str) -> None:
    """A consultant's Today: no big button, the day bars and the tabs only."""
    page = _open(app, _family(app), mode, lang, who="consultant")
    expect(page.locator("#big-btn")).to_be_hidden()
    _check_today_fits(page, f"consultant {mode} {lang}")


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("mode", list(MODES))
def test_bar_names_whole_with_a_wide_font_and_long_notes(app: App, mode: str, lang: str) -> None:
    """The day bars' names stay whole with a wider font than this machine's: the CI runner
    falls back to one, and it cut "Yesterday" at 240 px with a 150% root font (#553). A long
    note on every bar is a guard for later notes (today the only note is "no naps"): it wraps
    instead of cutting the name."""
    page = _open(app, _family(app), mode, lang, who="consultant")
    page.add_style_tag(content='body { font-family: "DejaVu Sans", sans-serif; }')
    note = "4 naps 2h 45m" if lang == "en" else "4 תנומות 2 ש׳ 45 ד׳"
    # Set and measure in one step, so the app's once-a-minute tick can't reset a note between.
    cut = page.evaluate(
        "(note) => { document.querySelectorAll('.bar-note')"
        ".forEach((e) => { e.textContent = note; });"
        " return (" + CUT_BAR_LABELS_JS + ")(); }",
        note,
    )
    assert cut == [], f"{mode} {lang}"
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    ), f"{mode} {lang}"
