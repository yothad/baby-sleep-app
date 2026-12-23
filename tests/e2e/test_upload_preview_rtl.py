"""The upload preview in Hebrew (#234): a line the server couldn't read shows its cells as written,
left to right, start first.

A line whose times can't be used (a time before 2000, a month 13, an empty cell) is shown as its
raw cells, "start - end". Those cells are only digits, "-", ":", "+" and spaces: none of them has
a direction of its own, so what a ``<bdi>`` without ``dir`` does with them on a right-to-left
page is up to the browser (QA saw the cells swapped, "11:00 1999-06-01 - 1999-06-01 10:00"; the
Chromium these tests run already reads them left to right). The raw cells now get
``dir="ltr"``, so every browser lays them out the same way; the lines the server could read
("Tue 1 Dec · 20:00 - 06:30") keep the page's direction, as before.
"""

import pytest
from playwright.sync_api import Locator, Page, expect

from tests.e2e.harness import App, assert_fits

READABLE = ("2026-12-01 20:00", "2026-12-02 06:30")
TOO_EARLY = ("1999-06-01 10:00", "1999-06-01 11:00")  # refused since #233
YEAR_ONE = ("0001-01-01T00:30:00+02:00", "0001-01-01T01:30:00+02:00")  # long, with signs
BAD_MONTH_NO_END = ("2026-13-01 10:00", "")  # an empty cell shows "—"

CSV = "\n".join(
    [
        "Fell asleep,Woke up",
        *(f"{start},{end}" for start, end in (READABLE, TOO_EARLY, YEAR_ONE, BAD_MONTH_NO_END)),
    ]
).encode()


def _open_preview(app: App, lang: str) -> Page:
    """A parent's phone (360 px) showing the preview of the CSV above."""
    family = app.new_family()
    page = app.open(family.parent, lang=lang)
    page.click("#log-btn")
    page.set_input_files(
        "#import-file", {"name": "sleeps.csv", "mimeType": "text/csv", "buffer": CSV}
    )
    expect(page.locator(".import-row")).to_have_count(4)
    return page


def _direction(locator: Locator) -> str:
    """The direction the browser lays ``locator`` out in: "ltr" or "rtl"."""
    direction: str = locator.evaluate("el => getComputedStyle(el).direction")
    return direction


def _left_of(bdi: Locator, part: str) -> float:
    """Where ``part`` of the bdi's text starts on screen (px from the left): its first character,
    so the test sees the order a reader sees, not the order of the text."""
    left: float = bdi.evaluate(
        """(el, part) => {
            const node = el.firstChild, at = node.textContent.indexOf(part);
            const range = document.createRange();
            range.setStart(node, at);
            range.setEnd(node, at + 1);
            return range.getClientRects()[0].left;
        }""",
        part,
    )
    return left


@pytest.mark.parametrize("lang", ["he", "en"])
def test_raw_cells_read_left_to_right_start_first(app: App, lang: str) -> None:
    page = _open_preview(app, lang)
    problems = page.locator(".import-row.has-problem .import-when bdi")
    expect(problems).to_have_count(3)
    for i in range(3):
        # Said in the page, not left to the browser: with no letter in the text, engines differ
        # (this Chromium already picks ltr; the spec now lets dir=auto take the page's rtl).
        assert problems.nth(i).get_attribute("dir") == "ltr", (lang, i)
        assert _direction(problems.nth(i)) == "ltr", (lang, i)

    too_early = problems.nth(0)
    expect(too_early).to_have_text(f"{TOO_EARLY[0]} – {TOO_EARLY[1]}")
    # Start first, and inside a cell the date before the time (on one line at 360 px).
    assert _left_of(too_early, "1999") < _left_of(too_early, "10:00") < _left_of(too_early, "–")
    assert _left_of(too_early, "–") < _left_of(too_early, "11:00")

    # The empty end cell shows "—" on its side.
    expect(problems.nth(2)).to_have_text(f"{BAD_MONTH_NO_END[0]} – —")

    # The long year-1 times wrap inside the card: nothing sticks out sideways at 360 px.
    year_one = page.locator(".import-row.has-problem").nth(1)
    expect(year_one.locator(".import-when bdi")).to_have_text(f"{YEAR_ONE[0]} – {YEAR_ONE[1]}")
    assert_fits(page, year_one.locator(".import-when"), f"year-1 line ({lang})")


def test_a_readable_line_keeps_the_pages_direction_in_hebrew(app: App) -> None:
    """The lines the server could read are on the baby's clock in the app's words: unchanged."""
    page = _open_preview(app, "he")
    readable = page.locator(".import-row:not(.has-problem) .import-when bdi")
    expect(readable).to_have_count(1)
    assert readable.get_attribute("dir") is None
    assert _direction(readable) == "rtl"
