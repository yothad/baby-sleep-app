"""The offline queue (#26) in a real browser at 360 px, with the server unreachable.

"Unreachable" is every ``/api`` request aborted by the browser (``page.route``), as on a
phone with no signal: the page itself is already loaded. Taps made then are kept on the phone
(localStorage), the status line says how many wait, and they are sent when the app is back
online (here: the routes removed and the browser's ``online`` event) or reopened. What was
saved is checked through the API, to the millisecond, against the tap times the phone kept.
The queue's logic and the app's side are tested in node (``tests/test_offline_queue.py``).
"""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import (
    Api,
    App,
    Family,
    HeldRequests,
    Person,
    en,
    keep_tap_offline,
    new_person,
    run_clock_until,
)

API = "**/api/**"
# A first tap is kept after its retry and last look: about 5 s (TAP_RETRY_MS + TAP_CHECK_WAIT_MS)
# of the page's time. The tests open the page with the fake clock (clock=True) and run it
# through them (keep_tap_offline, #559) instead of waiting.


def _offline(page: Page) -> None:
    page.route(API, lambda route: route.abort())


def _back_online(page: Page, *patterns: str) -> None:
    for pattern in (API, *patterns):
        page.unroute(pattern)
    page.evaluate("window.dispatchEvent(new Event('online'))")


def _wait_for(page: Page, done: Callable[[], bool], timeout_ms: int = 10_000) -> None:
    """Let the page run until ``done()`` (a check on the test's side, e.g. held requests)."""
    for _ in range(timeout_ms // 100):
        if done():
            return
        page.wait_for_timeout(100)
    assert done(), "timed out"


def _waiting(page: Page) -> list[dict[str, Any]]:
    """The taps the phone keeps (tapqueue.js), oldest first."""
    raw = page.evaluate("localStorage.getItem('tapQueue') || '[]'")
    items: list[dict[str, Any]] = json.loads(raw)
    return items


def _when(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def test_sleep_then_wake_up_offline_then_back_online_logs_one_sleep(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    big, line = page.locator("#big-btn"), page.locator("#sync-status")
    expect(big).to_be_enabled()
    expect(line).to_be_hidden()
    _offline(page)

    big.click()  # tries, retries once, then keeps it (about 5 s)
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    expect(big).to_have_class("big-btn sleeping")
    expect(line).to_have_text(en("sync.waiting.one"))
    expect(big).to_be_enabled()

    big.click()  # WAKE UP: straight into the queue, behind the SLEEP
    expect(line).to_have_text(en("sync.waiting", n=2))
    expect(big).not_to_have_class("big-btn sleeping")
    sleep_tap, wake_tap = _waiting(page)
    assert (sleep_tap["isSleeping"], wake_tap["isSleeping"]) == (False, True)
    assert family.api.sleeps(family.baby_id) == [], "nothing reached the server"

    _back_online(page)
    expect(line).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("sync.done"))
    [sleep] = family.api.sleeps(family.baby_id)
    assert _when(sleep["start_at"]) == _when(sleep_tap["at"])
    assert _when(sleep["end_at"]) == _when(wake_tap["at"])
    assert _waiting(page) == []


def test_a_tap_that_landed_twice_unanswered_is_synced_without_a_duplicate(app: App) -> None:
    """The server saves the SLEEP each time, but the answers never arrive: the tap is kept,
    and its sync is recognised as the sleep already there."""
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    _offline(page)

    def saved_but_lost(route: Route) -> None:
        route.fetch()  # reaches the server, which saves it (or refuses the second)
        route.abort()  # the answer is lost

    page.route("**/sleep/start", saved_but_lost)
    big.click()
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    [tap] = _waiting(page)
    assert len(family.api.sleeps(family.baby_id)) == 1

    _back_online(page, "**/sleep/start")
    expect(page.locator("#sync-status")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("sync.done"))
    [sleep] = family.api.sleeps(family.baby_id)
    assert _when(sleep["start_at"]) == _when(tap["at"])
    assert sleep["end_at"] is None
    expect(big).to_have_class("big-btn sleeping")


def test_the_big_button_waits_for_the_status_when_the_app_opens(app: App) -> None:
    """#431: while the app opens, the big button can't be tapped until the baby's status has
    loaded, as after a baby switch (#89). It used to be enabled meanwhile, so the tests above
    could go offline before the status arrived: then it failed to load ("Couldn't load right
    now") and the tap was a "Try again" ("Couldn't connect"), never kept on the phone."""
    family = app.new_family()
    page = app.open(family.parent)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    status = HeldRequests(page, "**/sleep/status")
    page.reload()  # the app opens again, its status held back
    expect(page.locator("#view-main")).to_be_visible()
    expect(big).to_be_disabled()
    status.release()
    expect(big).to_be_enabled()
    expect(page.locator("#big-text")).to_have_text(en("main.sleep"))


def test_try_again_stays_tappable_while_the_status_is_retried(app: App) -> None:
    """#431 review: the button is held back only on the very first load. Once "Try again" is
    shown, it stays tappable while the status is loaded again (here the automatic retry 5 s
    later, held back as on a hung connection), and a tap sends a fresh request."""
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    held: list[Route] = []
    first = [True]

    def status(route: Route) -> None:
        """The first status fails at once (offline); every later one waits for the test."""
        if first[0]:
            first[0] = False
            route.abort()
        else:
            held.append(route)

    page.route("**/sleep/status", status)
    page.reload()
    expect(page.locator("#big-text")).to_have_text(en("main.retry"))
    # The automatic retry, STATUS_RETRY_MS after the failure: on the page's fake clock.
    run_clock_until(page, lambda: len(held) == 1)
    expect(big).to_be_enabled()
    expect(page.locator("#big-text")).to_have_text(en("main.retry"))
    big.click()
    _wait_for(page, lambda: len(held) == 2)  # the tap sent its own request
    for route in held:
        route.continue_()
    page.unroute("**/sleep/status")
    expect(big).to_be_enabled()
    expect(page.locator("#big-text")).to_have_text(en("main.sleep"))


def test_a_tap_kept_offline_is_sent_when_the_app_reopens(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    _offline(page)
    big.click()
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    [tap] = _waiting(page)

    page.reload()  # still offline: the "can't reach the server" screen (#62)
    expect(page.locator("#view-offline")).to_be_visible()
    assert _waiting(page) == [tap], "kept through the reload"

    _back_online(page)  # the offline screen retries, the app opens, the tap goes
    expect(page.locator("#view-main")).to_be_visible(timeout=15_000)
    expect(page.locator("#toast")).to_have_text(en("sync.done"))
    expect(big).to_have_class("big-btn sleeping")
    [sleep] = family.api.sleeps(family.baby_id)
    assert _when(sleep["start_at"]) == _when(tap["at"])
    assert _waiting(page) == []


def test_a_waiting_wake_up_never_ends_the_other_parents_newer_sleep(app: App) -> None:
    """Yotam on #231: (c) a WAKE UP kept offline names the sleep the parent saw, so after the
    other parent ended it and started another, the server refuses it instead of ending theirs;
    (a) the refused tap is then listed on the phone ("1 tap not saved: see the log") with its
    kind and time, until dismissed. Nothing about it is sent anywhere."""
    family = app.new_family()
    dad = app.join(family, app.auth.add(new_person("dad")), "parent")
    base = f"/api/babies/{family.baby_id}/sleep"
    seen = family.api.post(
        f"{base}/start", json={"at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()}
    )
    page = app.open(family.parent, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_have_class("big-btn sleeping")
    _offline(page)

    big.click()  # WAKE UP, kept after the retry
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    [wake] = _waiting(page)
    assert wake["isSleeping"] and wake["sleepId"] == seen["id"]
    # Meanwhile, on dad's phone: he ended that sleep and started a new one.
    dad.post(f"{base}/stop", json={"at": (datetime.now(UTC) - timedelta(minutes=30)).isoformat()})
    newer = dad.post(
        f"{base}/start", json={"at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat()}
    )

    _back_online(page)
    expect(page.locator("#toast")).to_have_text(en("sync.dropped.otherSleep"))
    notice = page.locator("#dropped-taps")
    expect(notice).to_be_visible()
    expect(page.locator("#dropped-title")).to_have_text(en("sync.notSaved.one"))
    expect(page.locator("#dropped-list li")).to_have_count(1)
    expect(page.locator("#dropped-list li")).to_contain_text(en("main.wakeUp"))
    expect(page.locator("#dropped-list li")).to_contain_text(en("sync.why.otherSleep"))
    expect(big).to_have_class("big-btn sleeping")  # dad's sleep, still running
    rows = family.api.sleeps(family.baby_id)
    assert [r["id"] for r in rows if r["end_at"] is None] == [newer["id"]]
    assert _waiting(page) == []

    page.reload()  # kept on the phone, until dismissed
    expect(notice).to_be_visible()
    page.locator("#dropped-dismiss").click()
    expect(notice).to_be_hidden()
    assert page.evaluate("localStorage.getItem('droppedTaps')") is None


def _leave(family: Family, person: Person, api: Api) -> None:
    """``person`` leaves the family's baby (their access ends) through the API."""
    members = family.api.get(f"/api/babies/{family.baby_id}/members")["members"]
    [mine] = [m for m in members if m["email"] == person.email]
    assert (
        api.client.delete(f"/api/babies/{family.baby_id}/members/{mine['id']}").status_code == 204
    )


def _shows_status_failed(page: Page) -> None:
    """The "status didn't load" screen (#96): no Asleep/Awake, no timer, the button "Try again"."""
    expect(page.locator("#status-label")).to_have_text(en("main.statusFailed"))
    expect(page.locator("#big-text")).to_have_text(en("main.retry"))
    expect(page.locator("#big-btn")).not_to_have_class("big-btn sleeping")
    expect(page.locator("#status-since")).to_be_hidden()
    assert page.locator("#status-timer").inner_text().strip() == ""


def test_a_sleep_refused_for_access_is_not_shown_as_running(app: App) -> None:
    """#263: a waiting SLEEP refused because the parent's access ended meanwhile is dropped,
    and the screen no longer says "Asleep since …" for it: the status can't load (404), so
    it says so, and still does after the automatic retry. The drop toast and card stay."""
    family = app.new_family()
    dad = app.auth.add(new_person("dad"))
    dad_api = app.join(family, dad, "parent")
    page = app.open(dad, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    _offline(page)
    big.click()
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    expect(big).to_have_class("big-btn sleeping")
    _leave(family, dad, dad_api)

    _back_online(page)
    expect(page.locator("#toast")).to_have_text(en("sync.dropped.access"))
    _shows_status_failed(page)
    expect(page.locator("#dropped-list li")).to_contain_text(en("sync.why.access"))
    # Past the automatic retry (STATUS_RETRY_MS in tuning.js, on the page's fake clock) and
    # its answer: still the same, and the drop toast wasn't replaced.
    retry = HeldRequests(page, "**/sleep/status")
    run_clock_until(page, lambda: len(retry.routes) == 1)
    retry.release()
    retry.wait_handled()
    expect(page.locator("#toast")).to_have_text(en("sync.dropped.access"))
    _shows_status_failed(page)
    assert family.api.sleeps(family.baby_id) == [], "nothing reached the server"
    assert _waiting(page) == []


def test_a_wake_up_refused_for_access_is_not_shown_as_awake(app: App) -> None:
    """#263: the same for a waiting WAKE UP: no "Awake since <tap time>" after it's dropped."""
    family = app.new_family()
    family.api.post(
        f"/api/babies/{family.baby_id}/sleep/start",
        json={"at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()},
    )
    dad = app.auth.add(new_person("dad"))
    dad_api = app.join(family, dad, "parent")
    page = app.open(dad, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_have_class("big-btn sleeping")
    _offline(page)
    big.click()  # WAKE UP, kept after the retry
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    expect(page.locator("#status-label")).to_have_text(en("main.awake"))
    _leave(family, dad, dad_api)

    _back_online(page)
    expect(page.locator("#toast")).to_have_text(en("sync.dropped.access"))
    _shows_status_failed(page)
    [sleep] = family.api.sleeps(family.baby_id)
    assert sleep["end_at"] is None, "the WAKE UP never reached the server"


def test_a_refused_tap_is_not_shown_when_the_status_fails_to_load(app: App) -> None:
    """#263: a WAKE UP refused for another reason (the other parent's newer sleep is open),
    with the status reload failing on the network: no "Awake since <tap time>" meanwhile;
    once the status loads (Try again), the server's status shows (the newer sleep)."""
    family = app.new_family()
    dad = app.join(family, app.auth.add(new_person("dad")), "parent")
    base = f"/api/babies/{family.baby_id}/sleep"
    family.api.post(
        f"{base}/start", json={"at": (datetime.now(UTC) - timedelta(hours=1)).isoformat()}
    )
    page = app.open(family.parent, clock=True)
    big = page.locator("#big-btn")
    expect(big).to_have_class("big-btn sleeping")
    _offline(page)
    big.click()  # WAKE UP, kept after the retry
    keep_tap_offline(page, en("sync.queued"))
    expect(page.locator("#toast")).to_have_text(en("sync.queued"))
    dad.post(f"{base}/stop", json={"at": (datetime.now(UTC) - timedelta(minutes=30)).isoformat()})
    dad.post(f"{base}/start", json={"at": (datetime.now(UTC) - timedelta(seconds=2)).isoformat()})

    status = "**/sleep/status"
    page.route(status, lambda route: route.abort())  # back online, but the status won't load
    _back_online(page)
    expect(page.locator("#toast")).to_have_text(en("sync.dropped.otherSleep"))
    _shows_status_failed(page)

    page.unroute(status)
    big.click()  # Try again
    expect(big).to_have_class("big-btn sleeping")  # dad's newer sleep, from the server
    expect(page.locator("#status-label")).to_have_text(en("main.asleep"))
