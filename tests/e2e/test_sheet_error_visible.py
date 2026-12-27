"""A refused Save shows its reason on screen: the Add / Edit sheet (#411) and the "Earlier…"
sheet (#463).

Every refusal goes into ``#manual-error``, a line under the note. The sheet is taller than a
phone and its Save row is sticky at the bottom (#314), so the line landed *under* the Save row
and the tap looked like it did nothing. Playwright's ``to_be_visible`` counts a covered element
as visible, so the older tests passed anyway; these ask the browser what is really on top at
the message's centre (``document.elementFromPoint``).

Covered: the sheet's own check (the wake-up before the start), a server refusal (an overlap,
409), and the "Is this right?" question before a sleep over 16 h (#236, #418); Add and Edit;
360 x 780 and 360 x 640; English and Hebrew.

The "Earlier…" sheet (Fell asleep / Woke up earlier, #463) is short, so at normal phone heights
its line was always visible; on a short screen (360 x 480, split screen, or 740 x 360,
landscape) it lay under the Save row too. Covered there: the sheet's own check (before the last
wake-up) and a refusal from the server (409, the baby isn't asleep any more, #491's steps).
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
# own centre (on screen too). Polled: the sheet scrolls to the message smoothly. Its argument
# names the sheet: [the error line's id, the form's id].
ON_SCREEN_JS = """([errorId, formId]) => {
  const topmost = (el) => {
    const r = el.getBoundingClientRect();
    const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return !!hit && el.contains(hit);
  };
  const err = document.getElementById(errorId);
  const row = document.querySelector(`#${formId} .sheet-actions`);
  const save = document.querySelector(`#${formId} button[type=submit]`);
  return err.textContent !== "" && topmost(err) && topmost(save)
    && err.getBoundingClientRect().bottom <= row.getBoundingClientRect().top;
}"""


def _assert_message_on_screen(
    page: Page, error_id: str = "manual-error", form_id: str = "manual-form"
) -> None:
    """The refusal (or question) is readable without scrolling, and Save is still there.
    Defaults to the Add / Edit sheet; ``error_id`` and ``form_id`` name another sheet."""
    expect(page.locator(f"#{error_id}")).not_to_be_empty()
    page.wait_for_function(ON_SCREEN_JS, arg=[error_id, form_id], timeout=3000)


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


# ---------------- the "Earlier…" sheet on a short screen (#463) ----------------

# (width, height): split screen on a portrait phone, and a phone held sideways.
SHORT_SCREENS = pytest.mark.parametrize(
    "size", [(360, 480), (740, 360)], ids=["360x480", "740x360"]
)


def _open_earlier(app: App, family: Family, lang: str, size: tuple[int, int]) -> Page:
    """Today at ``size``, then the "Fell asleep / Woke up earlier" link: the sheet open."""
    family.skip_log_questions()
    width, height = size
    page = app.open(family.parent, lang=lang, width=width, height=height)
    link = page.locator("#earlier-btn:not(.pending)")
    expect(link).to_be_visible()
    link.click()
    expect(page.locator("#when-dialog")).to_be_visible()
    return page


@LANGS
@SHORT_SCREENS
def test_earlier_before_last_wake_up_is_on_screen(
    app: App, lang: str, size: tuple[int, int]
) -> None:
    """QA's test on #463: "Fell asleep earlier" at a time before the last wake-up. The sheet's
    own check refuses it, and the reason is readable above Save without scrolling."""
    family = app.new_family()
    now = datetime.now(UTC)
    family.api.add_sleep(family.baby_id, now - timedelta(hours=3), now - timedelta(hours=1))
    page = _open_earlier(app, family, lang, size)
    page.fill("#when-dialog input[name=at]", local_input(now - timedelta(hours=2)))
    page.click("#when-form button[type=submit]")
    _assert_message_on_screen(page, "when-error", "when-form")
    assert len(family.api.sleeps(family.baby_id)) == 1


@LANGS
@SHORT_SCREENS
def test_earlier_refused_by_the_server_is_on_screen(
    app: App, lang: str, size: tuple[int, int]
) -> None:
    """A refusal from the server (409: the sleep was ended on the other phone meanwhile, #491)
    is brought into view the same way."""
    family = app.new_family()
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=30))
    page = _open_earlier(app, family, lang, size)
    family.api.post(f"/api/babies/{family.baby_id}/sleep/stop", json={})
    page.fill("#when-dialog input[name=at]", local_input(datetime.now(UTC) - timedelta(minutes=5)))
    with page.expect_response(lambda r: r.url.endswith("/sleep/stop") and r.status == 409):
        page.click("#when-form button[type=submit]")
    _assert_message_on_screen(page, "when-error", "when-form")
