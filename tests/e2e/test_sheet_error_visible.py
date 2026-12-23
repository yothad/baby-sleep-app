"""A refused Save on the Add / Edit sheet shows its reason on screen (#411).

Every refusal goes into ``#manual-error``, a line under the note. The sheet is taller than a
phone and its Save row is sticky at the bottom (#314), so the line landed *under* the Save row
and the tap looked like it did nothing. Playwright's ``to_be_visible`` counts a covered element
as visible, so the older tests passed anyway; these ask the browser what is really on top at
the message's centre (``document.elementFromPoint``).

Covered: the sheet's own check (the wake-up before the start), a server refusal (an overlap,
409), and the "Is this right?" question before a sleep over 16 h (#236, #418); Add and Edit;
360 x 780 and 360 x 640; English and Hebrew.
"""

from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, assert_fits, days_ago_at, local_input, show_log_sleep

SAVE = "#manual-form button[type=submit]"
LANGS = pytest.mark.parametrize("lang", ["en", "he"])
HEIGHTS = pytest.mark.parametrize("height", [780, 640])

# True once the message is the topmost element at its own centre (not under the Save row, not
# scrolled out of the sheet), lies wholly above the Save row, and Save is still topmost at its
# own centre (on screen too). Polled: the sheet scrolls to the message smoothly.
ON_SCREEN_JS = """() => {
  const topmost = (el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return !!hit && el.contains(hit);
  };
  const err = document.getElementById("manual-error");
  const row = document.querySelector("#manual-form .sheet-actions");
  const save = document.querySelector("#manual-form button[type=submit]");
  return err.textContent !== "" && topmost(err) && topmost(save)
    && err.getBoundingClientRect().bottom <= row.getBoundingClientRect().top;
}"""


def _assert_message_on_screen(page: Page) -> None:
    """The refusal (or question) is readable without scrolling, and Save is still there."""
    expect(page.locator("#manual-error")).not_to_be_empty()
    page.wait_for_function(ON_SCREEN_JS, timeout=3000)


def _fill(page: Page, start: datetime, end: datetime) -> None:
    page.fill("#manual-form input[name=start_at]", local_input(start))
    page.fill("#manual-form input[name=end_at]", local_input(end))


def _open_edit(page: Page, sleep_id: str) -> None:
    """The log, then the sleep's sheet, then Edit."""
    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    show_log_sleep(page, sleep_id)
    page.locator(f'.entry[data-id="{sleep_id}"]').click()
    page.click("#sleep-edit")
    expect(page.locator("#manual-dialog")).to_be_visible()


def _family_with_sleep(app: App) -> tuple[Family, str, datetime]:
    """A family with one 1-hour sleep at 09:00 three days ago: its id and start."""
    family = app.new_family()
    start = days_ago_at(3, 9)
    sleep = family.api.add_sleep(family.baby_id, start, start + timedelta(hours=1))
    family.skip_log_questions()
    return family, str(sleep["id"]), start


@LANGS
@HEIGHTS
def test_add_wake_up_before_start_is_on_screen(app: App, lang: str, height: int) -> None:
    """QA's test from the issue: the sheet's own check, at both phone heights."""
    family = app.new_family()
    page = app.open(family.parent, lang=lang, height=height)
    page.click("#manual-btn")
    now = datetime.now(UTC)
    _fill(page, now - timedelta(hours=1), now - timedelta(hours=2))
    page.click(SAVE)
    _assert_message_on_screen(page)
    assert family.api.sleeps(family.baby_id) == []


@LANGS
@HEIGHTS
def test_add_overlap_refused_by_the_server_is_on_screen(app: App, lang: str, height: int) -> None:
    """A refusal from the server (409, overlaps a logged sleep) is brought into view too."""
    family, _, start = _family_with_sleep(app)
    page = app.open(family.parent, lang=lang, height=height)
    page.click("#manual-btn")
    _fill(page, start + timedelta(minutes=30), start + timedelta(hours=2))
    with page.expect_response(lambda r: r.url.endswith("/sleep") and r.status == 409):
        page.click(SAVE)
    _assert_message_on_screen(page)
    assert len(family.api.sleeps(family.baby_id)) == 1


@LANGS
@HEIGHTS
def test_edit_refusals_are_on_screen(app: App, lang: str, height: int) -> None:
    """Edit sleep (Delete in the row too): the wake-up before the start, then an overlap."""
    family, sid, start = _family_with_sleep(app)
    other = start + timedelta(hours=3)
    family.api.add_sleep(family.baby_id, other, other + timedelta(hours=1))
    page = app.open(family.parent, lang=lang, height=height)
    _open_edit(page, sid)
    page.fill("#manual-form input[name=start_at]", local_input(start + timedelta(hours=2)))
    page.click(SAVE)
    _assert_message_on_screen(page)

    # Back to the top, then a refusal from the server: shown the same way.
    page.evaluate('document.getElementById("manual-dialog").scrollTop = 0')
    page.fill("#manual-form input[name=start_at]", local_input(start))
    page.fill("#manual-form input[name=end_at]", local_input(other + timedelta(minutes=30)))
    with page.expect_response(lambda r: "/sleep/" in r.url and r.status == 409):
        page.click(SAVE)
    _assert_message_on_screen(page)
    assert len(family.api.sleeps(family.baby_id)) == 2


@LANGS
def test_long_sleep_question_is_on_screen_at_640_and_wraps(app: App, lang: str) -> None:
    """The "Is this right?" question (#236, #418) at the shorter height, on Edit, the longest
    line: it wraps inside the sheet at 360 px, and Save and Delete stay on screen."""
    family, sid, start = _family_with_sleep(app)
    page = app.open(family.parent, lang=lang, height=640)
    _open_edit(page, sid)
    page.fill("#manual-form input[name=end_at]", local_input(start + timedelta(hours=34)))
    page.click(SAVE)
    expect(page.locator("#manual-error")).to_have_class("error is-warning")
    _assert_message_on_screen(page)
    for target in ("#manual-error", SAVE, "#manual-delete"):
        assert_fits(page, target, f"{lang} 360 x 640")


def test_message_is_cleared_when_the_sheet_opens_again(app: App) -> None:
    """A refusal left on the sheet is gone the next time it opens."""
    family = app.new_family()
    page = app.open(family.parent, height=640)
    page.click("#manual-btn")
    now = datetime.now(UTC)
    _fill(page, now - timedelta(hours=1), now - timedelta(hours=2))
    page.click(SAVE)
    _assert_message_on_screen(page)
    page.click("#manual-cancel")
    expect(page.locator("#manual-dialog")).to_be_hidden()
    page.click("#manual-btn")
    expect(page.locator("#manual-error")).to_be_empty()
    expect(page.locator("#manual-error")).to_have_attribute("role", "alert")
