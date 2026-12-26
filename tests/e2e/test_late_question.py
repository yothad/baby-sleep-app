"""A question about the log that arrives after a SLEEP tap is dropped (#194).

The main screen asks the server for a question about the log when it opens (#30). On a slow
connection the answer can arrive after the parent has already tapped SLEEP. The server worked
the question out before the tap ("awake 8 hours, did you forget to log a sleep?"), so it no
longer applies, and answering it would end in a misleading "Already answered on another
phone". The app drops such an answer. The rule in node, with every kind of change (a tap kept
offline, an undo, an added sleep): ``tests/js/tap_time_retry.test.cjs`` and
``tests/js/log_prompts.test.cjs``. Here: the real screen, end to end.
"""

from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import APIResponse, Page, Route, expect

from tests.e2e.harness import App


def _hold_question(page: Page) -> list[tuple[Route, APIResponse]]:
    """Let ``GET …/sleep/prompt`` reach the server, but hold its answer until the test passes
    it on (``route.fulfill``): a slow connection, as in the issue's steps."""
    held: list[tuple[Route, APIResponse]] = []

    def hold(route: Route) -> None:
        held.append((route, route.fetch()))

    page.route("**/api/babies/*/sleep/prompt", hold)
    return held


@pytest.mark.parametrize("lang", ["en", "he"])
def test_a_question_answered_after_a_sleep_tap_does_not_open(app: App, lang: str) -> None:
    family = app.new_family()
    # The only sleep ended 8 hours ago, nothing running: the server asks "Did you forget to
    # log a sleep?" (no birth date: after 7h 30m awake, services/prompts.py).
    woke = datetime.now(UTC) - timedelta(hours=8)
    family.api.add_sleep(family.baby_id, woke - timedelta(hours=1), woke)
    assert family.api.get(f"/api/babies/{family.baby_id}/sleep/prompt")["prompt"]["kind"] == (
        "forgot_sleep"
    )

    page = app.open(family.parent, lang=lang)
    # The first load asks it at once (waited for, so its request can't reach the route below);
    # then reload, a fresh run of the app, with the answer held this time.
    expect(page.locator("#prompt-dialog")).to_be_visible()
    held = _hold_question(page)
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    for _ in range(200):  # the question's request reaches the route soon after the screen
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "the question was asked"

    # While the answer is still on its way, SLEEP.
    big = page.locator("#big-btn")
    big.click()
    expect(big).to_have_class("big-btn sleeping")
    assert family.api.get(f"/api/babies/{family.baby_id}/sleep/status")["is_sleeping"]

    # Now the (out of date) answer arrives: nothing opens over "Asleep since…".
    [(route, response)] = held
    route.fulfill(response=response)
    page.wait_for_timeout(1000)  # time for the app to read it (it would open within ms)
    expect(page.locator("#prompt-dialog")).to_be_hidden()
    expect(page.locator("dialog[open]")).to_have_count(0)
    expect(big).to_have_class("big-btn sleeping")
    assert app.page_errors == []
