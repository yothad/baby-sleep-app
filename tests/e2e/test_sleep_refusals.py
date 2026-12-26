"""The Add / Edit sheet says why a sleep wasn't saved in the app's own words (#112).

It used to show the server's English as it came ("end_at cannot be in the future"), also
in Hebrew. Now the sheet checks the order itself before sending, and the server's refusals
(a phone clock that runs fast, an overlap) come with a code the app translates. Each case
runs in English and in Hebrew, at 360 px, and checks that nothing was saved.
"""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from baby_sleep.services.sleep import END_IN_FUTURE, OVERLAPS, START_IN_FUTURE, WAKE_BEFORE_START
from tests.e2e.harness import (
    STATIC,
    App,
    Family,
    assert_fits,
    days_ago_at,
    local_input,
    show_log_sleep,
)

LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text(encoding="utf-8"))
    for lang in ("en", "he")
}
LANGS = pytest.mark.parametrize("lang", ["en", "he"])
# The server's own texts (services/sleep.py) and the old field names: the sheet never shows them.
SERVER_ENGLISH = re.compile(
    "|".join(map(re.escape, (END_IN_FUTURE, START_IN_FUTURE, WAKE_BEFORE_START, OVERLAPS)))
    + r"|end_at|start_at"
)
# How fast the phone's clock runs in the "fast clock" cases (the issue's own steps).
FAST = timedelta(minutes=10)


def _text(lang: str, key: str) -> str:
    """The UI string ``key`` in ``lang`` (none of these have placeholders)."""
    return str(LOCALES[lang][key])


def _fill(page: Page, start: datetime, end: datetime) -> None:
    page.fill("#manual-form input[name=start_at]", local_input(start))
    page.fill("#manual-form input[name=end_at]", local_input(end))


def _save_expecting(page: Page, lang: str, key: str, *, sent: bool) -> None:
    """Tap Save; the sheet stays open with the message ``key`` in ``lang``. ``sent``: whether
    the request reaches the server (its refusal) or the sheet's own check stops it first."""
    requests: list[str] = []
    page.on("request", lambda r: requests.append(r.method) if "/sleep" in r.url else None)
    page.click("#manual-form button[type=submit]")
    expect(page.locator("#manual-error")).to_have_text(_text(lang, key))
    expect(page.locator("#manual-dialog")).to_be_visible()
    # Never the server's English (field names or its sentences) in the sheet.
    expect(page.locator("#manual-error")).not_to_have_text(SERVER_ENGLISH)
    assert bool({"POST", "PATCH"} & set(requests)) == sent, requests


def _open_edit(page: Page, sleep_id: str) -> None:
    """The log, then the sleep's sheet, then Edit."""
    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    show_log_sleep(page, sleep_id)  # its day may be older than the two shown first (#312)
    page.locator(f'.entry[data-id="{sleep_id}"]').click()
    page.click("#sleep-edit")
    expect(page.locator("#manual-dialog")).to_be_visible()


def _times(sleep: dict[str, str]) -> tuple[datetime, datetime]:
    """A saved sleep's start and end, as datetimes."""
    return tuple(  # type: ignore[return-value]
        datetime.fromisoformat(sleep[k].replace("Z", "+00:00")) for k in ("start_at", "end_at")
    )


def _phone_now(page: Page) -> datetime:
    """The page's own clock (Playwright's fake clock, set fast)."""
    return datetime.fromtimestamp(page.evaluate("Date.now()") / 1000, UTC)


# ---------- Add ----------


@LANGS
def test_add_with_a_fast_phone_clock_says_the_wake_up_is_in_the_future(app: App, lang: str) -> None:
    """The issue's steps: the phone's clock runs 10 minutes fast, so "woke up 1 minute ago"
    is 9 minutes ahead of the server. The server refuses it; the sheet says so in words."""
    family = app.new_family()
    page = app.open(family.parent, lang=lang, clock=True)
    page.clock.set_system_time(datetime.now(UTC) + FAST)
    page.click("#manual-btn")
    now = _phone_now(page)
    _fill(page, now - timedelta(minutes=30), now - timedelta(minutes=1))
    _save_expecting(page, lang, "bulk.err.endFuture", sent=True)
    assert family.api.sleeps(family.baby_id) == []


@LANGS
def test_add_with_the_wake_up_before_the_start_is_stopped_before_sending(
    app: App, lang: str
) -> None:
    family = app.new_family()
    page = app.open(family.parent, lang=lang)
    page.click("#manual-btn")
    now = datetime.now(UTC)
    _fill(page, now - timedelta(minutes=10), now - timedelta(minutes=30))
    _save_expecting(page, lang, "bulk.err.endBeforeStart", sent=False)
    assert family.api.sleeps(family.baby_id) == []


@LANGS
def test_add_that_overlaps_a_logged_sleep_says_so(app: App, lang: str) -> None:
    family = app.new_family()
    day = days_ago_at(3, 0)
    family.api.add_sleep(family.baby_id, day + timedelta(hours=9), day + timedelta(hours=10))
    page = app.open(family.parent, lang=lang)
    page.click("#manual-btn")
    _fill(page, day + timedelta(hours=9, minutes=30), day + timedelta(hours=11))
    _save_expecting(page, lang, "bulk.err.overlapsLog", sent=True)
    assert len(family.api.sleeps(family.baby_id)) == 1


# ---------- Edit ----------


def _logged_sleep(family: Family, start: datetime, end: datetime) -> str:
    return str(family.api.add_sleep(family.baby_id, start, end)["id"])


@LANGS
def test_edit_with_a_fast_phone_clock_says_the_wake_up_is_in_the_future(
    app: App, lang: str
) -> None:
    family = app.new_family()
    real_now = datetime.now(UTC).replace(microsecond=0)
    start, end = real_now - timedelta(minutes=90), real_now - timedelta(minutes=60)
    sid = _logged_sleep(family, start, end)
    page = app.open(family.parent, lang=lang, clock=True)
    page.clock.set_system_time(datetime.now(UTC) + FAST)
    _open_edit(page, sid)
    page.fill(
        "#manual-form input[name=end_at]", local_input(_phone_now(page) - timedelta(minutes=1))
    )
    _save_expecting(page, lang, "bulk.err.endFuture", sent=True)
    [saved] = family.api.sleeps(family.baby_id)
    assert _times(saved) == (start, end)  # unchanged


@LANGS
def test_edit_with_the_start_after_the_wake_up_is_stopped_before_sending(
    app: App, lang: str
) -> None:
    family = app.new_family()
    day = days_ago_at(3, 0)
    start, end = day + timedelta(hours=9), day + timedelta(hours=10)
    sid = _logged_sleep(family, start, end)
    page = app.open(family.parent, lang=lang)
    _open_edit(page, sid)
    page.fill("#manual-form input[name=start_at]", local_input(end + timedelta(minutes=20)))
    _save_expecting(page, lang, "bulk.err.endBeforeStart", sent=False)
    [saved] = family.api.sleeps(family.baby_id)
    assert _times(saved) == (start, end)  # unchanged


# ---------- The big button and comments (#253) ----------


@LANGS
def test_big_button_after_the_other_parents_sleep_says_so_in_the_apps_words(
    app: App, lang: str
) -> None:
    """#253: this phone still shows SLEEP when the other parent has already started a sleep.
    The tap is refused, and the toast says so in the app's language, not the server's
    "Baby is already sleeping"; the screen then shows the sleep running."""
    family = app.new_family()
    page = app.open(family.parent, lang=lang)
    expect(page.locator("#big-text")).to_have_text(_text(lang, "main.sleep"))
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=1))
    with page.expect_response(re.compile(r"/sleep/start$")) as answer:
        page.click("#big-btn")
    assert answer.value.status == 409
    expect(page.locator("#toast")).to_have_text(_text(lang, "main.tapAlreadyAsleep"))
    assert_fits(page, "#toast", f"the refusal toast ({lang})")
    expect(page.locator("#big-text")).to_have_text(_text(lang, "main.wakeUp"))
    assert len(family.api.sleeps(family.baby_id)) == 1


@LANGS
def test_comment_on_a_sleep_deleted_meanwhile_says_so_in_the_apps_words(
    app: App, lang: str
) -> None:
    """#253 (QA on #327): the sleep's sheet is open when the sleep is deleted elsewhere. The
    comment is refused (404) with the app's own words, not "Sleep entry not found"."""
    family = app.new_family()
    day = days_ago_at(3, 0)
    sid = _logged_sleep(family, day + timedelta(hours=9), day + timedelta(hours=10))
    page = app.open(family.parent, lang=lang)
    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    show_log_sleep(page, sid)
    page.locator(f'.entry[data-id="{sid}"]').click()
    expect(page.locator("#sleep-comment-form")).to_be_visible()
    # Deleted in another tab or by the other parent.
    family.api.client.delete(f"/api/babies/{family.baby_id}/sleep/{sid}").raise_for_status()
    page.fill("#sleep-comment-form textarea", "Was she fed?")
    with page.expect_response(re.compile(r"/comments$")) as answer:
        page.click("#sleep-comment-form button[type=submit]")
    assert answer.value.status == 404
    expect(page.locator("#sleep-error")).to_have_text(_text(lang, "comments.sleepGone"))
    assert_fits(page, "#sleep-error", f"the refused comment ({lang})")


# ---------- A sleep the other parent deleted meanwhile (#412) ----------

# The server's 404 text for a sleep that isn't there (routers/sleep.py, _get_owned).
SLEEP_NOT_FOUND = "Sleep entry not found"
SHEETS = ("#manual-dialog", "#delete-dialog", "#when-dialog", "#sleep-dialog")


def _delete_elsewhere(family: Family, sleep_id: str) -> None:
    """The other parent (or another tab) deletes the sleep while this phone shows it."""
    family.api.client.delete(f"/api/babies/{family.baby_id}/sleep/{sleep_id}").raise_for_status()


def _expect_gone(page: Page, lang: str, key: str, answer: object, sleep_id: str) -> None:
    """The request answered 404; every sheet closed; the toast says ``key`` in ``lang``, inside
    the 360 px screen; the server's English shows nowhere; the sleep left the screen."""
    assert answer.status == 404  # type: ignore[attr-defined]
    for sheet in SHEETS:
        expect(page.locator(sheet)).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(_text(lang, key))
    assert_fits(page, "#toast", f"the deleted-sleep toast ({lang})")
    expect(page.locator("body")).not_to_contain_text(SLEEP_NOT_FOUND)
    expect(page.locator(f'.entry[data-id="{sleep_id}"]')).to_have_count(0)


def _open_row(page: Page, sleep_id: str) -> None:
    """The log, then the sheet of ``sleep_id``."""
    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    show_log_sleep(page, sleep_id)
    page.locator(f'.entry[data-id="{sleep_id}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()


@LANGS
def test_edit_save_of_a_sleep_deleted_meanwhile_closes_and_says_so(app: App, lang: str) -> None:
    """The issue's steps: A has Edit open, B deletes the sleep, A taps Save."""
    family = app.new_family()
    day = days_ago_at(3, 0)
    sid = _logged_sleep(family, day + timedelta(hours=9), day + timedelta(hours=10))
    page = app.open(family.parent, lang=lang)
    _open_edit(page, sid)
    _delete_elsewhere(family, sid)
    page.fill("#manual-form textarea[name=notes]", "after the walk")
    with page.expect_response(re.compile(rf"/sleep/{sid}$")) as answer:
        page.click("#manual-form button[type=submit]")
    _expect_gone(page, lang, "comments.sleepGone", answer.value, sid)
    expect(page.locator("#view-log")).to_be_visible()  # the log, reloaded
    assert family.api.sleeps(family.baby_id) == []


@LANGS
def test_delete_of_a_sleep_deleted_meanwhile_closes_and_says_so(app: App, lang: str) -> None:
    """Edit → Delete → confirm, after B deleted it: both sheets close, "no longer in the log"
    (not "Deleted": this phone deleted nothing, but nothing is left unsaved either)."""
    family = app.new_family()
    day = days_ago_at(3, 0)
    sid = _logged_sleep(family, day + timedelta(hours=9), day + timedelta(hours=10))
    page = app.open(family.parent, lang=lang)
    _open_edit(page, sid)
    page.click("#manual-delete")
    expect(page.locator("#delete-confirm")).to_be_enabled()
    _delete_elsewhere(family, sid)
    with page.expect_response(re.compile(rf"/sleep/{sid}$")) as answer:
        page.click("#delete-confirm")
    _expect_gone(page, lang, "unread.sleepGone", answer.value, sid)
    expect(page.locator("#view-log")).to_be_visible()


@LANGS
def test_fix_start_time_of_a_sleep_deleted_meanwhile_closes_and_says_so(
    app: App, lang: str
) -> None:
    """A running sleep: A opens Fix start time on Today, B deletes the sleep, A picks
    "5 min ago". Today then shows the baby awake, with the SLEEP button."""
    family = app.new_family()
    sid = str(family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=30))["id"])
    page = app.open(family.parent, lang=lang)
    expect(page.locator("#big-text")).to_have_text(_text(lang, "main.wakeUp"))
    page.click("#fix-start-btn")
    expect(page.locator("#when-dialog")).to_be_visible()
    _delete_elsewhere(family, sid)
    with page.expect_response(re.compile(rf"/sleep/{sid}$")) as answer:
        page.locator('#when-options button[data-min="5"]').click()
    _expect_gone(page, lang, "comments.sleepGone", answer.value, sid)
    expect(page.locator("#big-text")).to_have_text(_text(lang, "main.sleep"))


@LANGS
def test_reopen_of_a_sleep_deleted_meanwhile_closes_and_says_so(app: App, lang: str) -> None:
    """A has the sleep's sheet with "Still asleep: reopen", B deletes the sleep, A taps it."""
    family = app.new_family()
    now = datetime.now(UTC).replace(microsecond=0)
    sid = _logged_sleep(family, now - timedelta(minutes=30), now - timedelta(minutes=5))
    page = app.open(family.parent, lang=lang)
    _open_row(page, sid)
    expect(page.locator("#sleep-reopen")).to_be_visible()
    _delete_elsewhere(family, sid)
    with page.expect_response(re.compile(rf"/sleep/{sid}/reopen$")) as answer:
        page.click("#sleep-reopen")
    _expect_gone(page, lang, "comments.sleepGone", answer.value, sid)
    expect(page.locator("#view-log")).to_be_visible()
