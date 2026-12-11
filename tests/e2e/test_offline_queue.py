"""The offline queue (#26) in a real browser at 360 px, with the server unreachable.

"Unreachable" is every ``/api`` request aborted by the browser (``page.route``), as on a
phone with no signal: the page itself is already loaded. Taps made then are kept on the phone
(localStorage), the status line says how many wait, and they are sent when the app is back
online (here: the routes removed and the browser's ``online`` event) or reopened. What was
saved is checked through the API, to the millisecond, against the tap times the phone kept.
The queue's logic and the app's side are tested in node (``tests/test_offline_queue.py``).
"""

import json
from datetime import datetime
from typing import Any

from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, en

API = "**/api/**"
# A first tap is kept after its retry and last look: about 5 s (TAP_RETRY_MS + TAP_CHECK_WAIT_MS).
KEPT_MS = 15_000


def _offline(page: Page) -> None:
    page.route(API, lambda route: route.abort())


def _back_online(page: Page, *patterns: str) -> None:
    for pattern in (API, *patterns):
        page.unroute(pattern)
    page.evaluate("window.dispatchEvent(new Event('online'))")


def _waiting(page: Page) -> list[dict[str, Any]]:
    """The taps the phone keeps (tapqueue.js), oldest first."""
    raw = page.evaluate("localStorage.getItem('tapQueue') || '[]'")
    items: list[dict[str, Any]] = json.loads(raw)
    return items


def _when(iso: str) -> datetime:
    return datetime.fromisoformat(iso.replace("Z", "+00:00"))


def test_sleep_then_wake_up_offline_then_back_online_logs_one_sleep(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent)
    big, line = page.locator("#big-btn"), page.locator("#sync-status")
    expect(big).to_be_enabled()
    expect(line).to_be_hidden()
    _offline(page)

    big.click()  # tries, retries once, then keeps it (about 5 s)
    expect(page.locator("#toast")).to_have_text(en("sync.queued"), timeout=KEPT_MS)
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
    page = app.open(family.parent)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    _offline(page)

    def saved_but_lost(route: Route) -> None:
        route.fetch()  # reaches the server, which saves it (or refuses the second)
        route.abort()  # the answer is lost

    page.route("**/sleep/start", saved_but_lost)
    big.click()
    expect(page.locator("#toast")).to_have_text(en("sync.queued"), timeout=KEPT_MS)
    [tap] = _waiting(page)
    assert len(family.api.sleeps(family.baby_id)) == 1

    _back_online(page, "**/sleep/start")
    expect(page.locator("#sync-status")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text(en("sync.done"))
    [sleep] = family.api.sleeps(family.baby_id)
    assert _when(sleep["start_at"]) == _when(tap["at"])
    assert sleep["end_at"] is None
    expect(big).to_have_class("big-btn sleeping")


def test_a_tap_kept_offline_is_sent_when_the_app_reopens(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    _offline(page)
    big.click()
    expect(page.locator("#toast")).to_have_text(en("sync.queued"), timeout=KEPT_MS)
    [tap] = _waiting(page)

    page.reload()  # still offline: the "can't reach the server" screen (#62)
    expect(page.locator("#view-offline")).to_be_visible()
    assert _waiting(page) == [tap], "kept through the reload"

    _back_online(page)  # the offline screen retries, the app opens, the tap goes
    expect(page.locator("#view-main")).to_be_visible(timeout=KEPT_MS)
    expect(page.locator("#toast")).to_have_text(en("sync.done"))
    expect(big).to_have_class("big-btn sleeping")
    [sleep] = family.api.sleeps(family.baby_id)
    assert _when(sleep["start_at"]) == _when(tap["at"])
    assert _waiting(page) == []
