"""Logging sleep through the real screens (#42): the big button, Add, and Edit.

Each test makes its own family. Times the tests type are a few days back (``days_ago_at``),
so the result never depends on the time of day the suite runs at. What was saved is
checked through the API, exactly, rather than by reading formatted text off the screen.
"""

from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from tests.e2e.harness import App, days_ago_at, en, local_input


def _when(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def test_big_button_starts_a_sleep(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    expect(big).not_to_have_class("big-btn sleeping")

    before = datetime.now(UTC)
    big.click()
    expect(big).to_have_class("big-btn sleeping")
    expect(page.locator("#toast")).to_have_text(en("main.sleepStarted"))

    status = family.api.get(f"/api/babies/{family.baby_id}/sleep/status")
    assert status["is_sleeping"]
    started = _when(status["current"]["start_at"])
    # The phone sends the time of the tap (#16): between pressing and now.
    assert before - timedelta(seconds=2) <= started <= datetime.now(UTC)


def test_big_button_ends_a_running_sleep(app: App) -> None:
    family = app.new_family()
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=40))
    page = app.open(family.parent)
    big = page.locator("#big-btn")
    expect(big).to_have_class("big-btn sleeping")

    big.click()
    expect(big).not_to_have_class("big-btn sleeping")
    expect(page.locator("#toast")).to_contain_text(en("main.wokeLogged"))

    [sleep] = family.api.sleeps(family.baby_id)
    assert sleep["end_at"] is not None
    assert 39 <= sleep["duration_minutes"] <= 42


def test_double_tap_undo_removes_the_mistaken_sleep(app: App) -> None:
    """SLEEP then WAKE UP within a minute offers Undo, which saves nothing (#76)."""
    family = app.new_family()
    page = app.open(family.parent)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    big.click()
    expect(big).to_have_class("big-btn sleeping")
    big.click()
    undo = page.locator("#toast .toast-action")
    expect(undo).to_have_text(en("toast.undo"))
    undo.click()
    expect(page.locator("#toast")).to_have_text(en("main.undoneMistap"))
    assert family.api.sleeps(family.baby_id) == []


def test_add_a_sleep_by_hand(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent)
    start, end = days_ago_at(3, 13, 5), days_ago_at(3, 14, 20)

    page.click("#manual-btn")
    sheet = page.locator("#manual-dialog")
    expect(sheet).to_be_visible()
    expect(page.locator("#manual-title")).to_have_text(en("manual.addTitle"))
    page.fill("#manual-form input[name=start_at]", local_input(start))
    page.fill("#manual-form input[name=end_at]", local_input(end))
    page.fill("#manual-form textarea[name=notes]", "after the park")
    page.click("#manual-form button[type=submit]")
    expect(sheet).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.added"))

    [sleep] = family.api.sleeps(family.baby_id)
    assert _when(sleep["start_at"]) == start
    assert _when(sleep["end_at"]) == end
    assert sleep["notes"] == "after the park"
    assert sleep["source"] == "manual"


def test_add_refuses_a_wake_up_in_the_future(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent)
    page.click("#manual-btn")
    page.fill("#manual-form input[name=start_at]", local_input(datetime.now(UTC)))
    page.fill(
        "#manual-form input[name=end_at]", local_input(datetime.now(UTC) + timedelta(hours=2))
    )
    page.click("#manual-form button[type=submit]")
    expect(page.locator("#manual-error")).to_have_text(en("when.err.future"))
    expect(page.locator("#manual-dialog")).to_be_visible()
    assert family.api.sleeps(family.baby_id) == []


def test_edit_a_sleep_from_the_log(app: App) -> None:
    family = app.new_family()
    sleep = family.api.add_sleep(family.baby_id, days_ago_at(3, 9), days_ago_at(3, 10))
    page = app.open(family.parent)

    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    expect(page.locator("#sleep-edit-start")).to_be_hidden()  # only for a running sleep (#17)
    page.click("#sleep-edit")

    expect(page.locator("#manual-title")).to_have_text(en("manual.editTitle"))
    expect(page.locator("#manual-form input[name=start_at]")).to_have_value(
        local_input(days_ago_at(3, 9))
    )
    page.fill("#manual-form input[name=end_at]", local_input(days_ago_at(3, 10, 30)))
    page.click("#manual-form button[type=submit]")
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.updated"))

    [saved] = family.api.sleeps(family.baby_id)
    assert _when(saved["start_at"]) == days_ago_at(3, 9)  # untouched field: kept exactly
    assert _when(saved["end_at"]) == days_ago_at(3, 10, 30)
    assert saved["duration_minutes"] == 90
    # The log on screen shows the new length.
    expect(page.locator(f'.entry[data-id="{sleep["id"]}"] .dur')).to_contain_text(
        en("dur.hm", h=1, m=30)
    )
