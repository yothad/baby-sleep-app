"""The "Fell asleep / Woke up earlier…" sheet and "Edit start time" (#17, PR #51).

Ported from the scenarios listed on issue #42 (numbers in the docstrings are the checks
there). Times are relative to now, with a minute of leeway: the sheet works in whole
minutes, and a test may cross a minute boundary.
"""

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import Page, expect

from tests.e2e.harness import Api, App, Family, Person, en, isolated, local_input, new_person

LEEWAY = timedelta(seconds=75)


def _when(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def _status(family: Family) -> dict[str, Any]:
    status: dict[str, Any] = family.api.get(f"/api/babies/{family.baby_id}/sleep/status")
    return status


def _open_sheet(page: Page) -> None:
    link = page.locator("#earlier-btn:not(.pending)")
    expect(link).to_be_visible()
    link.click()
    expect(page.locator("#when-dialog")).to_be_visible()


def _option(page: Page, minutes: int) -> Any:
    return page.locator(f'#when-options button[data-min="{minutes}"]')


def _join(app: App, family: Family, person: Person, role: str, until: str | None = None) -> Api:
    """Invite ``person`` to the family's baby as ``role`` and accept it through the API;
    returns their ``Api``. A second parent is a new account invited by the first, as in the
    app (``App.new_family()`` would make a family of their own)."""
    body: dict[str, Any] = {"email": person.email, "role": role}
    if until is not None:
        body["access_until"] = until
    invite = family.api.post(f"/api/babies/{family.baby_id}/invitations", json=body)
    [token] = parse_qs(urlparse(invite["link"]).query)["invite"]
    api = app.api(person)
    api.get("/api/me")  # the first call creates the account
    api.post(f"/api/invitations/{token}/accept")
    return api


def _second_parent(app: App, family: Family) -> Api:
    """The other parent of the family's baby, as an ``Api``."""
    return _join(app, family, app.auth.add(new_person("parent2")), "parent")


def test_fell_asleep_15_minutes_ago(app: App) -> None:
    """Checks 1-3: the link is under the big button, the sheet asks the right question, and
    "15 min ago" starts a sleep 15 minutes back."""
    family = app.new_family()
    page = app.open(family.parent)
    _open_sheet(page)
    expect(page.locator("#when-title")).to_have_text(
        en("when.startTitle", baby=isolated("Test Baby"))
    )
    _option(page, 15).click()
    expect(page.locator("#when-dialog")).to_be_hidden()
    expect(page.locator("#big-btn")).to_have_class("big-btn sleeping")

    status = _status(family)
    assert status["is_sleeping"]
    assert (
        abs(_when(status["current"]["start_at"]) - (datetime.now(UTC) - timedelta(minutes=15)))
        < LEEWAY
    )


def test_edit_start_of_a_running_sleep(app: App) -> None:
    """Checks 4-6 and 9: a running sleep offers "Edit start time" (not Edit), with no "Now",
    and a picked time moves the start while the sleep keeps running."""
    family = app.new_family()
    sleep = family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=15))
    page = app.open(family.parent)
    page.click("#log-btn")
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    expect(page.locator("#sleep-edit-start")).to_be_visible()
    expect(page.locator("#sleep-edit")).to_be_hidden()
    page.click("#sleep-edit-start")
    expect(page.locator("#when-dialog")).to_be_visible()
    expect(_option(page, 0)).to_have_count(0)

    target = datetime.now(UTC) - timedelta(minutes=25)
    page.fill("#when-form input[name=at]", local_input(target))
    page.click("#when-form button[type=submit]")
    expect(page.locator("#when-dialog")).to_be_hidden()

    status = _status(family)
    assert status["is_sleeping"]
    assert status["current"]["end_at"] is None
    assert abs(_when(status["current"]["start_at"]) - target) < LEEWAY


def test_edit_start_of_a_sleep_that_ended_meanwhile(app: App) -> None:
    """#159: the sheet to edit a running sleep's start is open when the other phone ends the
    sleep. A start after that end is refused: the sheet closes with a plain message instead
    of the server's own words, and the log shows the sleep ended."""
    family = app.new_family()
    sleep = family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=15))
    page = app.open(family.parent)
    page.click("#log-btn")
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    page.click("#sleep-edit-start")
    expect(page.locator("#when-dialog")).to_be_visible()
    ended = datetime.now(UTC) - timedelta(minutes=10)
    family.api.post(f"/api/babies/{family.baby_id}/sleep/stop", json={"at": ended.isoformat()})

    page.fill("#when-form input[name=at]", local_input(datetime.now(UTC) - timedelta(minutes=5)))
    page.click("#when-form button[type=submit]")
    expect(page.locator("#when-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("when.endedMeanwhile"))
    assert not _status(family)["is_sleeping"]
    expect(page.locator(f'.entry[data-id="{sleep["id"]}"]')).not_to_contain_text(
        en("log.stillAsleep")
    )


def test_woke_up_earlier_bounds(app: App) -> None:
    """Checks 10-12: asleep, the sheet asks when the baby woke up; a time before the start
    is disabled; "10 min ago" logs the wake-up 10 minutes back."""
    family = app.new_family()
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=20))
    page = app.open(family.parent)
    _open_sheet(page)
    expect(page.locator("#when-title")).to_have_text(
        en("when.stopTitle", baby=isolated("Test Baby"))
    )
    expect(_option(page, 30)).to_be_disabled()
    _option(page, 10).click()
    expect(page.locator("#when-dialog")).to_be_hidden()

    [saved] = family.api.sleeps(family.baby_id)
    assert abs(_when(saved["end_at"]) - (datetime.now(UTC) - timedelta(minutes=10))) < LEEWAY


def test_fall_asleep_not_before_the_last_wake_up(app: App) -> None:
    """Checks 13-16: options before the last wake-up are disabled, a picked time before it
    is explained, and Cancel starts nothing."""
    family = app.new_family()
    now = datetime.now(UTC)
    family.api.add_sleep(family.baby_id, now - timedelta(minutes=70), now - timedelta(minutes=10))
    page = app.open(family.parent)
    _open_sheet(page)
    expect(_option(page, 15)).to_be_disabled()
    expect(_option(page, 5)).to_be_enabled()
    page.fill("#when-form input[name=at]", local_input(now - timedelta(minutes=20)))
    page.click("#when-form button[type=submit]")
    expect(page.locator("#when-error")).to_contain_text("before the last wake-up")
    page.click("#when-cancel")
    expect(page.locator("#when-dialog")).to_be_hidden()
    assert not _status(family)["is_sleeping"]


def test_picker_takes_only_minutes_before_now(app: App) -> None:
    """Yotam's addition (5 Dec) and check 22: the current minute and a future time are both
    "Pick a time before now.", an empty picker is "Pick a time.", the picker's max is one
    minute ago, and nothing is saved."""
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    # Freeze the page's clock: "now" stays this instant, so the current minute can't turn
    # into the previous one between filling the picker and pressing Save.
    frozen = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=2)
    page.clock.pause_at(frozen)
    _open_sheet(page)
    picker = page.locator("#when-form input[name=at]")
    assert picker.get_attribute("max") == local_input(frozen - timedelta(minutes=1))
    for when in (frozen, frozen + timedelta(minutes=20)):
        picker.fill(local_input(when))
        page.click("#when-form button[type=submit]")
        expect(page.locator("#when-error")).to_have_text(en("when.err.pickPast"))
    picker.fill("")
    page.click("#when-form button[type=submit]")
    expect(page.locator("#when-error")).to_have_text(en("when.err.pickTime"))
    assert family.api.sleeps(family.baby_id) == []


def test_hebrew_screen_is_right_to_left(app: App) -> None:
    """Check 17: with Hebrew chosen, the main screen is right-to-left and the sheet opens."""
    family = app.new_family()
    page = app.open(family.parent, lang="he")
    expect(page.locator("html")).to_have_attribute("dir", "rtl")
    _open_sheet(page)


def test_consultant_cannot_change_a_running_sleep(app: App) -> None:
    """Check 21: a consultant never gets the main screen's "Earlier…" link, and a running
    sleep's sheet shows neither Edit nor Edit start time."""
    family = app.new_family()
    sleep = family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=15))
    consultant = app.auth.add(new_person("consultant", "consultant"))
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    _join(app, family, consultant, "consultant", until)

    page = app.open(consultant)
    page.locator(f'.client[data-id="{family.baby_id}"]').click()
    expect(page.locator("#view-log")).to_be_visible()
    expect(page.locator("#earlier-btn")).to_be_hidden()
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    expect(page.locator("#sleep-edit")).to_be_hidden()
    expect(page.locator("#sleep-edit-start")).to_be_hidden()


def test_same_minute_as_the_wake_up_snaps_to_it(app: App) -> None:
    """Check 23 and #192: picking the last wake-up's own minute starts the sleep exactly at
    the wake-up (the picker has no seconds), also when that wake-up was "Woke up earlier…
    → Now", saved with the server's own clock (it once kept microseconds the page can't
    hold, so the start came 0.3 ms before the wake-up and was refused as an overlap)."""
    family = app.new_family()
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=30))
    page = app.open(family.parent, clock=True)
    _open_sheet(page)
    expect(page.locator("#when-title")).to_have_text(
        en("when.stopTitle", baby=isolated("Test Baby"))
    )
    _option(page, 0).click()  # "Now": the server's clock
    expect(page.locator("#when-dialog")).to_be_hidden()
    expect(page.locator("#big-btn")).not_to_have_class("big-btn sleeping")
    woke = _when(_status(family)["last_woke_at"])

    # A minute later on the phone, so the wake-up's own minute can be picked (the current
    # minute can't: "Pick a time before now"). The time sent is the wake-up itself, which
    # the server's clock has already passed.
    page.clock.set_system_time(woke + timedelta(minutes=1))
    _open_sheet(page)
    expect(page.locator("#when-title")).to_have_text(
        en("when.startTitle", baby=isolated("Test Baby"))
    )
    page.fill("#when-form input[name=at]", local_input(woke))
    page.click("#when-form button[type=submit]")
    expect(page.locator("#when-dialog")).to_be_hidden()
    status = _status(family)
    assert status["is_sleeping"]
    assert _when(status["current"]["start_at"]) == woke


def test_short_screen_has_no_sideways_scroll(app: App) -> None:
    """Check 24: at 360 x 568 nothing sticks out sideways, and the main screen scrolls by
    about 15 px at most."""
    family = app.new_family()
    page = app.open(family.parent, height=568)
    expect(page.locator("#earlier-btn:not(.pending)")).to_be_visible()
    sizes = page.evaluate(
        """() => ({ wide: document.documentElement.scrollWidth - window.innerWidth,
                   tall: document.documentElement.scrollHeight - window.innerHeight })"""
    )
    assert sizes["wide"] <= 0, sizes
    assert sizes["tall"] <= 15, sizes


def test_stale_screen_other_parent_stopped(app: App) -> None:
    """Check 18: the screen still says "asleep" after the other parent stopped the sleep.
    Opening the sheet reloads the status: it asks when the baby fell asleep (not woke up),
    and the big button and the link behind it are redrawn for an awake baby."""
    family = app.new_family()
    other = _second_parent(app, family)
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=40))
    page = app.open(family.parent)
    big = page.locator("#big-btn")
    expect(big).to_have_class("big-btn sleeping")
    expect(page.locator("#earlier-btn")).to_have_text(en("main.earlierWake"))

    other.post(f"/api/babies/{family.baby_id}/sleep/stop")
    # The screen hasn't heard of it yet (nothing reloads the status on its own here).
    expect(big).to_have_class("big-btn sleeping")
    _open_sheet(page)
    expect(page.locator("#when-title")).to_have_text(
        en("when.startTitle", baby=isolated("Test Baby"))
    )
    # The baby woke up just now, so only "Now" can be the fall-asleep time.
    expect(_option(page, 0)).to_be_enabled()
    expect(_option(page, 5)).to_be_disabled()
    # Behind the sheet, the main screen was redrawn from the fresh status.
    expect(big).to_have_class("big-btn")
    expect(page.locator("#big-text")).to_have_text(en("main.sleep"))
    expect(page.locator("#earlier-btn")).to_have_text(en("main.earlierSleep"))
    page.click("#when-cancel")
    expect(page.locator("#when-dialog")).to_be_hidden()
    assert not _status(family)["is_sleeping"]


def test_stale_sheet_other_parent_started(app: App) -> None:
    """Check 19: the fall-asleep sheet is open when the other parent starts a sleep. "Now"
    is refused by the server: the sheet stays open and shows "Baby is already sleeping" in
    red, and the other parent's sleep is the only one."""
    family = app.new_family()
    other = _second_parent(app, family)
    page = app.open(family.parent)
    _open_sheet(page)
    expect(page.locator("#when-title")).to_have_text(
        en("when.startTitle", baby=isolated("Test Baby"))
    )

    theirs = other.post(f"/api/babies/{family.baby_id}/sleep/start")
    with page.expect_response(re.compile(r"/sleep/start$")) as answer:
        _option(page, 0).click()
    assert answer.value.status == 409
    error = page.locator("#when-error")
    expect(error).to_have_text("Baby is already sleeping")
    expect(page.locator("#when-dialog")).to_be_visible()
    red, green, blue = map(
        int, re.findall(r"\d+", error.evaluate("e => getComputedStyle(e).color"))[:3]
    )
    assert red > 200 and red > green + 60 and red > blue + 60, (red, green, blue)

    [only] = family.api.sleeps(family.baby_id)
    assert only["id"] == theirs["id"]
    assert only["end_at"] is None


def test_fast_phone_clock_cannot_log_a_future_wake_up(app: App) -> None:
    """Check 20 (#11): the phone's clock runs 20 minutes fast, so "Woke up earlier… → 5 min
    ago" is 15 minutes in the server's future. The server refuses it, the sheet says why,
    and the sleep keeps running."""
    family = app.new_family()
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=10))
    page = app.open(family.parent, clock=True)
    page.clock.set_system_time(datetime.now(UTC) + timedelta(minutes=20))
    _open_sheet(page)
    expect(page.locator("#when-title")).to_have_text(
        en("when.stopTitle", baby=isolated("Test Baby"))
    )
    # By the phone's own clock, 5 minutes ago is fine (after the start): only the server
    # can catch it.
    expect(_option(page, 5)).to_be_enabled()
    with page.expect_response(re.compile(r"/sleep/stop$")) as answer:
        _option(page, 5).click()
    assert answer.value.status in (409, 422)
    expect(page.locator("#when-error")).to_have_text("Wake-up time cannot be in the future")
    expect(page.locator("#when-dialog")).to_be_visible()

    status = _status(family)
    assert status["is_sleeping"]
    assert status["current"]["end_at"] is None
