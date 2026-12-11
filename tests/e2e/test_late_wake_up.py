"""The late WAKE UP popup (#157) and its exact "At the automatic stop time" signal (#189).

The phone loaded the status while the sleep was still within its limit; the limit then
passes and the parent taps WAKE UP. The app asks "End it now, or at the automatic stop
time?". Only "At the automatic stop time" sends ``at_limit``, so only that end is saved as
an automatic stop and gets "Was this right?" (Yotam on PR #179). "End it now" is a time the
parent gave: a button stop, no question. When the other phone has already stopped the sleep,
"End it now" opens "This sleep was stopped automatically… When did the baby wake up?", with a
✕ that keeps the automatic end and a Save that offers the where/how chips (#159). The
server-side edges are in ``test_auto_stop.py``
and the app's requests in ``tests/js/tap_time_retry.test.cjs``; here: the real screens.
"""

import time
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import App, Family, new_person
from tests.e2e.test_earlier_sheet import _status, _when

# A baby with no birth date: its naps are stopped after 3 h 30 m (AUTO_STOP_NO_AGE).
NAP_LIMIT = timedelta(hours=3, minutes=30)
# The limit passes this long after the sleep is set up: time to open the page first.
AHEAD = timedelta(seconds=10)


def _midday_family(app: App) -> Family:
    """A new family whose baby lives in a fixed-offset zone where it is about 15:00 now, so a
    sleep started 3 h 30 m ago (about 11:30 there) is a nap whatever time the test runs."""
    offset = 15 - datetime.now(UTC).hour  # hours ahead of UTC
    offset = (offset + 12) % 24 - 12  # into -12..+11, all Etc/GMT zones
    # POSIX sign: "Etc/GMT-3" is three hours *ahead* of UTC.
    zone = "Etc/GMT" if offset == 0 else f"Etc/GMT{-offset:+d}"
    parent = app.auth.add(new_person("parent"))
    api = app.api(parent)
    api.get("/api/me")  # the first call creates the account
    baby = api.post("/api/babies", json={"name": "Test Baby", "timezone": zone})
    return Family(parent, baby["id"], "Test Baby", api)


@pytest.mark.parametrize(("choice", "reason"), [("limit", "auto_limit"), ("now", "button")])
def test_late_wake_up_popup(app: App, choice: str, reason: str) -> None:
    family = _midday_family(app)
    # Whole seconds: the app sends the limit to the millisecond.
    start = (datetime.now(UTC) - NAP_LIMIT + AHEAD).replace(microsecond=0)
    family.api.add_sleep(family.baby_id, start)
    limit = _when(_status(family)["auto_stop_at"])
    left = limit - datetime.now(UTC)
    assert timedelta(0) < left <= AHEAD, f"the nap's limit is {left} away"

    page = app.open(family.parent)
    expect(page.locator("#big-btn")).to_have_class("big-btn sleeping")
    # Nothing reads the status meanwhile (that would stop the sleep at its limit).
    time.sleep(max(0.0, (limit - datetime.now(UTC)).total_seconds()) + 0.5)
    page.click("#big-btn")
    expect(page.locator("#overdue-dialog")).to_be_visible()
    page.click(f"#overdue-{choice}")
    expect(page.locator("#overdue-dialog")).to_be_hidden()
    expect(page.locator("#big-btn")).not_to_have_class("big-btn sleeping")

    [sleep] = family.api.sleeps(family.baby_id)
    assert sleep["end_reason"] == reason
    if choice == "limit":
        assert _when(sleep["end_at"]) == limit
    else:
        assert _when(sleep["end_at"]) > limit

    # Next time the app opens: "Was this right?" only about the app's guess.
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    expect(page.locator("#big-btn")).to_be_visible()
    review = family.api.get(f"/api/babies/{family.baby_id}/sleep/prompt")["prompt"]
    if choice == "limit":
        expect(page.locator("#when-dialog")).to_be_visible()
        assert review is not None and review["kind"] == "review_auto_stop"
        assert review["gap_key"] == sleep["id"]
    else:
        expect(page.locator("#when-dialog")).to_be_hidden()
        assert review is None


def _overdue_on_screen(app: App) -> tuple[Family, Page]:
    """A nap whose limit passed while the page was open, without the page reading again."""
    family = _midday_family(app)
    start = (datetime.now(UTC) - NAP_LIMIT + AHEAD).replace(microsecond=0)
    family.api.add_sleep(family.baby_id, start)
    limit = _when(_status(family)["auto_stop_at"])
    page = app.open(family.parent)
    expect(page.locator("#big-btn")).to_have_class("big-btn sleeping")
    time.sleep(max(0.0, (limit - datetime.now(UTC)).total_seconds()) + 0.5)
    return family, page


@pytest.mark.parametrize("answer", ["close", "save"])
def test_late_wake_up_after_the_other_phone_stopped_it(app: App, answer: str) -> None:
    family, page = _overdue_on_screen(app)
    _status(family)  # the other parent's phone reads: the nap is stopped at its limit
    page.click("#big-btn")
    page.click("#overdue-now")
    expect(page.locator("#when-dialog")).to_be_visible()
    expect(page.locator("#when-title")).to_contain_text("stopped automatically")
    expect(page.locator("#when-close")).to_be_visible()
    if answer == "close":
        page.click("#when-close")
        expect(page.locator("#when-dialog")).to_be_hidden()
        [sleep] = family.api.sleeps(family.baby_id)
        assert sleep["end_reason"] == "auto_limit"
        expect(page.locator("#tags-card")).to_be_hidden()
    else:
        page.click("#when-form button[type=submit]")
        expect(page.locator("#when-dialog")).to_be_hidden()
        expect(page.locator("#tags-card")).to_be_visible()
        page.locator("#tags-chips .tag-chip").first.click()
        expect(page.locator("#tags-chips .tag-chip").first).to_have_attribute(
            "aria-pressed", "true"
        )
        # The chip's save is its own request: wait for it to land.
        for _ in range(50):
            [sleep] = family.api.sleeps(family.baby_id)
            if sleep["fell_asleep_where"] or sleep["fell_asleep_how"]:
                break
            time.sleep(0.1)
        assert sleep["end_reason"] == "manual"
        assert sleep["fell_asleep_where"] or sleep["fell_asleep_how"], "the chip was saved"
    # The "Earlier…" sheet itself has no ✕: Cancel only, as before.
    page.click("#earlier-btn")
    expect(page.locator("#when-dialog")).to_be_visible()
    expect(page.locator("#when-close")).to_be_hidden()
