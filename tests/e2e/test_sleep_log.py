"""Logging sleep through the real screens (#42): the big button, Add, and Edit.

Each test makes its own family. Times the tests type are a few days back (``days_ago_at``),
so the result never depends on the time of day the suite runs at. What was saved is
checked through the API, exactly, rather than by reading formatted text off the screen.
"""

from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from tests.e2e.harness import App, days_ago_at, en, local_input, new_person, show_log_day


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
    day = days_ago_at(3, 0)  # once: around midnight two calls could land on different days
    start, end = day + timedelta(hours=13, minutes=5), day + timedelta(hours=14, minutes=20)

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
    expect(page.locator("#manual-error")).to_have_text(en("bulk.err.endFuture"))
    expect(page.locator("#manual-dialog")).to_be_visible()
    assert family.api.sleeps(family.baby_id) == []


def test_edit_a_sleep_from_the_log(app: App) -> None:
    family = app.new_family()
    day = days_ago_at(3, 0)  # once: around midnight two calls could land on different days
    start, end, new_end = (
        day + timedelta(hours=9),
        day + timedelta(hours=10),
        day + timedelta(hours=10, minutes=30),
    )
    sleep = family.api.add_sleep(family.baby_id, start, end)
    page = app.open(family.parent)

    page.click("#log-btn")
    expect(page.locator("#view-log")).to_be_visible()
    show_log_day(page, start)  # three days back: tap its day (#312); it stays after the edit
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    expect(page.locator("#sleep-edit-start")).to_be_hidden()  # only for a running sleep (#17)
    page.click("#sleep-edit")

    expect(page.locator("#manual-title")).to_have_text(en("manual.editTitle"))
    expect(page.locator("#manual-form input[name=start_at]")).to_have_value(local_input(start))
    page.fill("#manual-form input[name=end_at]", local_input(new_end))
    page.click("#manual-form button[type=submit]")
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.updated"))

    [saved] = family.api.sleeps(family.baby_id)
    assert _when(saved["start_at"]) == start  # untouched field: kept exactly
    assert _when(saved["end_at"]) == new_end
    assert saved["duration_minutes"] == 90
    # The log on screen shows the new length.
    expect(page.locator(f'.entry[data-id="{sleep["id"]}"] .dur')).to_contain_text(
        en("dur.hm", h=1, m=30)
    )


def test_emptying_the_note_in_edit_clears_it(app: App) -> None:
    """Edit a sleep with a note, empty the Notes field, Save: the note is gone, in the log
    row and on the server (#271; the sheet sends ``null`` and the server used to keep it)."""
    family = app.new_family()
    day = days_ago_at(3, 0)
    start, end = day + timedelta(hours=9), day + timedelta(hours=10)
    body = {"start_at": start.isoformat(), "end_at": end.isoformat(), "notes": "fussy"}
    sleep = family.api.post(f"/api/babies/{family.baby_id}/sleep", json=body)
    page = app.open(family.parent)

    page.click("#log-btn")
    show_log_day(page, start)
    row = page.locator(f'.entry[data-id="{sleep["id"]}"]')
    expect(row.locator(".meta")).to_contain_text("fussy")
    row.click()
    page.click("#sleep-edit")
    notes = page.locator("#manual-form textarea[name=notes]")
    expect(notes).to_have_value("fussy")
    notes.fill("")
    page.click("#manual-form button[type=submit]")
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.updated"))

    [saved] = family.api.sleeps(family.baby_id)
    assert saved["notes"] is None
    assert (_when(saved["start_at"]), _when(saved["end_at"])) == (start, end)
    # The row has no note: no second line at all (no tags, not part of a night, not auto).
    expect(row).to_be_visible()
    expect(row.locator(".meta")).to_have_count(0)


def test_a_stale_edit_sheet_keeps_the_other_parents_note(app: App) -> None:
    """QA's round-1 finding on #271: parent A opens Edit on a sleep with no note, parent B
    then adds a note, A changes only the wake-up time and saves. A never touched Notes, so
    B's note stays (the sheet leaves ``notes`` out when the field shows its prefill)."""
    family = app.new_family()
    other = app.join(family, app.auth.add(new_person("parent")), "parent")
    day = days_ago_at(3, 0)
    start, end, new_end = (
        day + timedelta(hours=9),
        day + timedelta(hours=10),
        day + timedelta(hours=10, minutes=20),
    )
    sleep = family.api.add_sleep(family.baby_id, start, end)
    page = app.open(family.parent)

    page.click("#log-btn")
    show_log_day(page, start)
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    page.click("#sleep-edit")
    expect(page.locator("#manual-form textarea[name=notes]")).to_have_value("")

    # Parent B adds a note while A's sheet is open.
    r = other.client.patch(
        f"/api/babies/{family.baby_id}/sleep/{sleep['id']}", json={"notes": "B: had a fever"}
    )
    assert r.status_code == 200, r.text

    page.fill("#manual-form input[name=end_at]", local_input(new_end))
    page.click("#manual-form button[type=submit]")
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.updated"))

    [saved] = family.api.sleeps(family.baby_id)
    assert _when(saved["end_at"]) == new_end
    assert saved["notes"] == "B: had a fever"


def test_a_time_edit_keeps_a_note_with_windows_line_breaks(app: App) -> None:
    """A note stored with "\\r\\n" (sent by another client) shows in the textarea with "\\n".
    The sheet compares the two the same way, so a time-only edit still leaves ``notes`` out
    and the stored note is kept byte for byte (reviewer's note on #474)."""
    family = app.new_family()
    day = days_ago_at(3, 0)
    start, end, new_end = (
        day + timedelta(hours=9),
        day + timedelta(hours=10),
        day + timedelta(hours=10, minutes=20),
    )
    sleep = family.api.add_sleep(family.baby_id, start, end)
    note = "woke twice\r\nback to sleep fast"
    r = family.api.client.patch(
        f"/api/babies/{family.baby_id}/sleep/{sleep['id']}", json={"notes": note}
    )
    assert r.status_code == 200, r.text
    assert r.json()["notes"] == note  # the server keeps the "\r\n"
    page = app.open(family.parent)

    page.click("#log-btn")
    show_log_day(page, start)
    page.locator(f'.entry[data-id="{sleep["id"]}"]').click()
    page.click("#sleep-edit")
    expect(page.locator("#manual-form textarea[name=notes]")).to_have_value(
        "woke twice\nback to sleep fast"
    )

    page.fill("#manual-form input[name=end_at]", local_input(new_end))
    page.click("#manual-form button[type=submit]")
    expect(page.locator("#manual-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("manual.updated"))

    [saved] = family.api.sleeps(family.baby_id)
    assert _when(saved["end_at"]) == new_end
    assert saved["notes"] == note
