"""The toast never blocks the buttons under it (#125, PR #150; ported from its review).

The unit tests pin the CSS (``pointer-events: none`` on ``.toast``, ``auto`` on its Undo).
This checks what a finger meets: with a toast showing, the topmost element at the centre
of Add, the big button and each tab (#309) is that button, never the toast, and the Undo button is
topmost at its own centre. At 320 and 360 px. Today the toast sits under the top bar, away
from those buttons, so the check also taps the toast's own text: what is under it (the
status line) must get the tap, which is what ``pointer-events: none`` guarantees wherever
the toast moves.

A toast hides itself after a few seconds, so the page's clock is paused while it shows
(Playwright's fake clock): the check never races the toast's timer.
"""

from datetime import datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, en

# Add, the big button and the five tabs (#309).
BUTTONS = (
    "#manual-btn",
    "#big-btn",
    "#tab-today",
    "#log-btn",
    "#trends-btn",
    "#chat-btn",
    "#tab-more",
)

# The element at the centre of `sel`'s box: `sel` itself (or inside it), or what covers it.
TOPMOST_JS = """(sel) => {
  const el = document.querySelector(sel);
  const r = el.getBoundingClientRect();
  const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
  return { mine: !!hit && el.contains(hit), toast: !!hit && !!hit.closest("#toast"),
           what: hit ? hit.outerHTML.slice(0, 80) : null };
}"""


def _freeze_with_toast_showing(page: Page, text: str) -> None:
    expect(page.locator("#toast")).to_contain_text(text)
    # Stop the page's timers where they are, so the toast stays for the checks.
    page.clock.pause_at(datetime.now() + timedelta(milliseconds=200))


def _assert_buttons_reachable(page: Page) -> None:
    text = page.evaluate(TOPMOST_JS, "#toast > span")
    assert not text["toast"], f"the toast's text takes taps: {text['what']}"
    for sel in BUTTONS:
        if not page.locator(sel).is_visible():
            continue
        hit = page.evaluate(TOPMOST_JS, sel)
        assert hit["mine"] and not hit["toast"], f"{sel} is covered by {hit['what']}"


@pytest.mark.parametrize("width", [320, 360])
def test_toast_and_undo_never_cover_the_buttons(app: App, width: int) -> None:
    family = app.new_family()
    page = app.open(family.parent, width=width, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()

    big.click()  # SLEEP: a plain toast
    _freeze_with_toast_showing(page, en("main.sleepStarted"))
    _assert_buttons_reachable(page)
    page.clock.resume()

    big.click()  # WAKE UP seconds later: the toast with Undo (#76)
    _freeze_with_toast_showing(page, en("main.wokeLogged"))
    _assert_buttons_reachable(page)
    undo = page.evaluate(TOPMOST_JS, "#toast .toast-action")
    assert undo["mine"], f"Undo is covered by {undo['what']}"
    expect(page.locator("#toast")).to_be_visible()  # still showing: the checks were real
