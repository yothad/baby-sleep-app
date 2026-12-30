"""The Log week's hour marks with the phone's large text (#556).

Above the week's seven day bars sit the hours 07, 13, 19, 01, 07. With large text the day's
name and total keep their width (in ``em``) and the bar gets what is left: about 50 to 60 px
at 360 px with a 200% root font, while each mark is about 20 to 27 px wide, so the marks ran
together ("073907"). The rule (spec, 30 Dec): when the bar is too narrow for the five marks
to stand apart, none are shown; otherwise all five, apart and inside the screen. Never some
of them. The marks are ``aria-hidden``, so a screen reader loses nothing.

Checked for a parent in English and Hebrew at 320 and 360 px with root fonts of 100%, 125%,
150% and 200%, again with a wider font (DejaVu Sans, as the CI runner falls back to, #553),
and once as a consultant. The normal layout of the week is pinned by test_log_week.py.
Synthetic families only.
"""

import itertools

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, days_ago_at

# name: (viewport width, root font size), and whether the marks must show (True), must be
# hidden (False) or may be either (None: 320 px with 150% is on the edge, about 75 to 83 px
# of bar for marks about 20 px wide; there the rule "all five apart, or none" is enough).
MODES: dict[str, tuple[int, str, bool | None]] = {
    "normal360": (360, "100%", True),
    "normal320": (320, "100%", True),
    "font125": (360, "125%", True),
    "font125w320": (320, "125%", True),
    "font150": (360, "150%", True),
    "font150w320": (320, "150%", None),
    "font200": (360, "200%", False),
    "font200w320": (320, "200%", False),
}

# The hour marks above the week's bars: whether each is visible, and its left and right edge.
TICKS_JS = """() => [...document.querySelectorAll("#log-ticks span")].map((s) => {
  const r = s.getBoundingClientRect(); return [s.checkVisibility(), r.left, r.right]; })"""


def _family(app: App) -> Family:
    """A family with a night and a nap on every day of this week."""
    family = app.new_family("Log Large Text Baby")
    for n in range(1, 8):
        family.api.add_sleep(family.baby_id, days_ago_at(n + 1, 19, 30), days_ago_at(n, 6, 15))
        family.api.add_sleep(family.baby_id, days_ago_at(n, 9), days_ago_at(n, 10, 30))
    family.skip_log_questions()  # at any hour: no question (#30) over the page
    return family


def _open_log(app: App, family: Family, mode: str, lang: str, who: str = "parent") -> Page:
    """The Log week for the family's parent (or a consultant of it) in ``mode``."""
    width, root_font, _ = MODES[mode]
    if who == "parent":
        page = app.open(family.parent, width=width, lang=lang)
    else:
        page = app.open(app.add_consultant(family), width=width, lang=lang)
        page.locator(f'.client[data-id="{family.baby_id}"]').click()
        expect(page.locator("#view-main")).to_be_visible()
    page.add_style_tag(content=f"html {{ font-size: {root_font} }}")
    page.click("#log-btn")
    expect(page.locator("#log-week .log-day")).to_have_count(7)
    expect(page.locator("#log-ticks span")).to_have_count(5)
    return page


def _check_ticks(page: Page, mode: str, where: str) -> None:
    """All five marks visible, apart and inside the screen, or none visible; which of the two
    as ``MODES`` says; and no sideways scroll."""
    width = page.evaluate("document.documentElement.clientWidth")
    assert page.evaluate(
        "document.documentElement.scrollWidth <= document.documentElement.clientWidth"
    ), (where, "sideways scroll")
    ticks = page.evaluate(TICKS_JS)
    shown = [t[0] for t in ticks]
    assert all(shown) or not any(shown), (where, "some marks hidden, not all", ticks)
    expected = MODES[mode][2]
    if expected is not None:
        assert all(shown) == expected, (where, "marks shown" if expected else "marks hidden")
    if all(shown):
        assert ticks[0][1] >= -0.5 and ticks[-1][2] <= width + 0.5, (where, ticks)
        for a, b in itertools.pairwise(ticks):
            assert a[2] <= b[1], (where, "hour marks overlap", ticks)


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("mode", list(MODES))
def test_log_hour_marks_apart_or_hidden(app: App, mode: str, lang: str) -> None:
    page = _open_log(app, _family(app), mode, lang)
    _check_ticks(page, mode, f"{mode} {lang}")


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("mode", list(MODES))
def test_log_hour_marks_with_a_wide_font(app: App, mode: str, lang: str) -> None:
    """The same with a wider font than this machine's (the CI runner falls back to one, #553)."""
    page = _open_log(app, _family(app), mode, lang)
    page.add_style_tag(content='body { font-family: "DejaVu Sans", sans-serif; }')
    _check_ticks(page, mode, f"wide font {mode} {lang}")


@pytest.mark.parametrize("mode", ["normal360", "font200"])
def test_consultant_log_hour_marks(app: App, mode: str) -> None:
    """A consultant's Log week: the same marks, the same rule."""
    page = _open_log(app, _family(app), mode, "en", who="consultant")
    _check_ticks(page, mode, f"consultant {mode}")
