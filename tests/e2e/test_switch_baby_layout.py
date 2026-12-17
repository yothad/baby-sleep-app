"""The big button doesn't jump twice when you switch baby (#108).

Switching baby empties the last-night card until the new baby's numbers arrive (#95), so
one baby's numbers never show under another baby's name. #107 did that with ``hidden``,
which took the card's space away too: on a 360 px phone the centred big button dropped
about 125 px while the new baby's status loaded, then went back up once the card was
drawn. Now the empty card keeps its height while it loads (like the "…earlier" link's
``.pending``), so the button moves at most once: to where it belongs for the new baby.

The new baby's status is held back by the test (``page.route``), so "while it loads" lasts
as long as the test needs. The invite card ("Invite your partner") used to be hidden the
same way while the baby's members loaded, a second dip; it now keeps its space too. The
button's top is sampled on every frame in the page, so a short dip can't slip between two
checks.

Since #311 the last-night card is on Trends and Today has two bars above the button instead;
the button sits at the bottom of the screen, so the bars appearing above it don't move it
either. The checks below wait for the bars where they waited for the card.

Synthetic family only: made-up baby names, sleeps logged through the API.
"""

from collections.abc import Callable
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, Family, days_ago_at, en

# Nights and naps 4 to 6 days back: inside the card's 7 days, but older than what the main
# screen's questions (#30) look at, so no sheet opens over the screen.
LOGGED_DAYS = (6, 5, 4)

# The big button's top, rounded to whole pixels in the page. Every measurement (before, each
# frame, after) uses this same JS rounding: Python's round() takes a .5 to the even number
# and JS's Math.round takes it up, so mixing them shows a 1 px "move" that isn't there.
BUTTON_TOP_JS = 'Math.round(document.getElementById("big-btn").getBoundingClientRect().top)'

# Record the big button's top on every frame into window.__bigTops, until
# window.__stopTops() is called. Only while Today is on screen: babies are switched on More
# (#310), where the button isn't shown.
SAMPLE_TOPS_JS = """() => {
  const tops = (window.__bigTops = []);
  let running = true;
  window.__stopTops = () => { running = false; return tops; };
  const frame = () => {
    if (!running) return;
    if (!document.getElementById("view-main").hidden) tops.push(BUTTON_TOP);
    requestAnimationFrame(frame);
  };
  frame();
}""".replace("BUTTON_TOP", BUTTON_TOP_JS)


def _button_top(page: Page) -> int:
    """The big button's top now, rounded the same way as the per-frame samples."""
    return int(page.evaluate(f"() => {BUTTON_TOP_JS}"))


def _log_days(family: Family, baby_id: str) -> None:
    """A few complete days (night 19:30-06:00, naps 09:00-10:00 and 13:00-14:30), so the
    baby's card has numbers."""
    for n in LOGGED_DAYS:
        family.api.add_sleep(baby_id, days_ago_at(n + 1, 19, 30), days_ago_at(n, 6))
        family.api.add_sleep(baby_id, days_ago_at(n, 9), days_ago_at(n, 10))
        family.api.add_sleep(baby_id, days_ago_at(n, 13), days_ago_at(n, 14, 30))


def _add_baby(family: Family, name: str, *, logged: bool) -> str:
    """A second (or third) baby for the same parent; returns its id."""
    baby: dict[str, Any] = family.api.post(
        "/api/babies", json={"name": name, "timezone": "Asia/Jerusalem"}
    )
    if logged:
        _log_days(family, baby["id"])
    return str(baby["id"])


def _hold(page: Page, url: str) -> Callable[[], None]:
    """Hold the requests to ``url`` until the returned function is called."""
    held: list[Route] = []

    def hold(route: Route) -> None:
        held.append(route)

    page.route(url, hold)

    def release() -> None:
        for route in held:
            route.continue_()
        page.unroute(url)

    return release


def _switch_and_sample(page: Page, baby_id: str) -> tuple[int, list[int], int]:
    """Switch to ``baby_id`` with its status held back for a while; returns the button's
    top before the switch, every frame's top until the new baby's screen is drawn, and the
    top at the end.

    The baby's members (for the invite card) are held until after its card has loaded: the
    order in which the invite card used to make the button move a second time (#108)."""
    before = _button_top(page)
    release_status = _hold(page, f"**/api/babies/{baby_id}/sleep/status")
    release_members = _hold(page, f"**/api/babies/{baby_id}/members")
    page.click("#tab-more")  # babies are switched on More (#310), which opens Today after
    page.evaluate(SAMPLE_TOPS_JS)
    page.locator(f'#baby-list [data-id="{baby_id}"]').click()
    # The status is still loading: long enough for many frames.
    expect(page.locator("#big-btn")).to_be_disabled()
    page.wait_for_timeout(600)
    release_status()
    expect(page.locator("#big-btn")).to_be_enabled()
    expect(page.locator("#today-bars")).to_be_visible()  # the bars have loaded (#311)
    page.wait_for_timeout(300)
    release_members()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)  # a few frames after the last change
    tops: list[int] = page.evaluate("() => window.__stopTops()")
    after = _button_top(page)
    return before, tops, after


def _moves(before: int, tops: list[int]) -> list[int]:
    """The positions the button took, in order, without repeats (``before`` first)."""
    path = [before]
    for top in tops:
        if top != path[-1]:
            path.append(top)
    return path


@pytest.mark.parametrize(("lang", "width"), [("en", 360), ("he", 360), ("en", 320), ("he", 320)])
def test_big_button_moves_at_most_once_on_a_switch(app: App, lang: str, width: int) -> None:
    family = app.new_family("Synthetic Ada")
    _log_days(family, family.baby_id)
    other = _add_baby(family, "Synthetic Ben", logged=True)

    page = app.open(family.parent, width=width, lang=lang)
    expect(page.locator("#today-bars")).to_be_visible()
    before, tops, after = _switch_and_sample(page, other)

    expect(page.locator("#yesterday-line")).to_be_visible()
    path = _moves(before, tops)
    # At most one move (before -> after); never a dip below both while the card loads.
    assert len(path) <= 2, f"the big button moved more than once: {path}"
    assert path[-1] == after
    assert max(tops) <= max(before, after), f"the big button dipped: {path}"


def test_switch_to_a_baby_with_no_card_puts_the_button_where_it_belongs(app: App) -> None:
    """A baby with nothing logged has no card: the held space goes once its (empty) stats
    arrive, so its button sits where a fresh load puts it, not lower or higher."""
    family = app.new_family("Synthetic Ada")
    _log_days(family, family.baby_id)
    empty = _add_baby(family, "Synthetic Cal", logged=False)

    page = app.open(family.parent)
    expect(page.locator("#today-bars")).to_be_visible()
    before, tops, after = _switch_and_sample(page, empty)

    expect(page.locator("#bar-today-note")).to_have_text(en("today.noNaps"))
    path = _moves(before, tops)
    assert len(path) <= 2, f"the big button moved more than once: {path}"
    # The same place as opening the app on that baby directly.
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    expect(page.locator("#big-btn")).to_be_enabled()
    expect(page.locator("#bar-today-note")).to_have_text(en("today.noNaps"))
    # Measure once everything has loaded, like ``after``: the invite card appears when the
    # baby's members arrive, and measuring before that would compare two different screens.
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(300)
    fresh = _button_top(page)
    assert after == fresh
