"""Log out with taps still waiting on the phone (#261), in a real browser at 360 px.

A parent taps SLEEP and WAKE UP with the server unreachable (every ``/api`` request aborted,
as on a phone with no signal), so both taps wait on the phone. Log out (More → Account) then
asks first: "2 taps haven't synced yet and will be deleted from this phone". Cancel keeps
everything; **Log out anyway** deletes that parent's waiting taps and not-saved list, and
only theirs: the other parent's waiting tap on the same phone stays as it was and syncs when
they sign in. A forced sign-out keeps the taps (tests/js/session_refresh.test.cjs); the
question's logic is tested in node (tests/js/tap_time_retry.test.cjs).
"""

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import PASSWORD, App, Person, assert_fits, en, he, new_person

API = "**/api/**"
# A first tap is kept after its retry and last look: about 5 s (TAP_RETRY_MS + TAP_CHECK_WAIT_MS).
KEPT_MS = 15_000


def _stored(page: Page, key: str) -> list[dict[str, Any]]:
    """A list the phone keeps in localStorage (the queue, the not-saved list), or []."""
    raw = page.evaluate(f"localStorage.getItem('{key}') || '[]'")
    items: list[dict[str, Any]] = json.loads(raw)
    return items


def _open_log_out(page: Page) -> None:
    page.click("#tab-more")
    page.click("#more-account")
    page.click("#logout-btn")


def _sign_in(page: Page, person: Person) -> None:
    page.fill("#login-form input[name=email]", person.email)
    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")


@pytest.mark.parametrize("lang", ["en", "he"])
def test_log_out_offline_with_taps_waiting_asks_then_clears_only_that_parents_taps(
    app: App, lang: str
) -> None:
    text = en if lang == "en" else he
    family = app.new_family()
    dad = app.auth.add(new_person("dad"))
    dad_api = app.join(family, dad, "parent")
    page = app.open(family.parent, lang=lang)
    big = page.locator("#big-btn")
    expect(big).to_be_enabled()
    # Dad's SLEEP from an earlier session on this phone, still waiting, and a tap of his the
    # server refused (the not-saved list): neither may be touched by mom's Log out.
    dad_at = (datetime.now(UTC) - timedelta(hours=2)).isoformat(timespec="milliseconds")
    dad_id = dad_api.get("/api/me")["id"]
    page.evaluate(
        """([id, baby, at]) => {
          localStorage.setItem("tapQueue", JSON.stringify([{ id: "dad-1", userId: id, babyId: baby,
            isSleeping: false, at, atLimit: false, sleepId: null, queuedAt: at }]));
          localStorage.setItem("droppedTaps", JSON.stringify([{ userId: id, babyId: baby,
            isSleeping: true, at, kind: "refused" }]));
        }""",
        [dad_id, family.baby_id, dad_at],
    )
    dads = {k: page.evaluate(f"localStorage.getItem('{k}')") for k in ("tapQueue", "droppedTaps")}

    page.route(API, lambda route: route.abort())  # no signal from here on
    big.click()  # SLEEP: tried, retried, then kept on the phone
    expect(page.locator("#toast")).to_have_text(text("sync.queued"), timeout=KEPT_MS)
    big.click()  # WAKE UP: straight into the queue
    expect(page.locator("#sync-status")).to_have_text(text("sync.waiting", n=2))
    mom_id = family.api.get("/api/me")["id"]
    assert [i["userId"] for i in _stored(page, "tapQueue")] == [dad_id, mom_id, mom_id]

    # Log out asks first; Cancel keeps everything, still signed in.
    _open_log_out(page)
    sheet = page.locator("#logout-dialog")
    expect(sheet).to_be_visible()
    expect(page.locator("#logout-waiting")).to_have_text(text("logout.waiting", n=2))
    for sel in ("#logout-cancel", "#logout-anyway", "#logout-close"):
        assert_fits(page, sel, "the Log out question")
        box = page.locator(sel).bounding_box()
        assert box and box["height"] >= 44 and box["width"] >= 44, (sel, box)
    page.click("#logout-cancel")
    expect(sheet).to_be_hidden()
    expect(page.locator("#view-more")).to_be_visible()  # still signed in, where it was
    assert len(_stored(page, "tapQueue")) == 3

    # Esc closes it too, changing nothing.
    _open_log_out(page)
    expect(sheet).to_be_visible()
    page.keyboard.press("Escape")
    expect(sheet).to_be_hidden()
    assert len(_stored(page, "tapQueue")) == 3

    # Log out anyway, still offline: mom's taps go, dad's stay byte for byte; the log-in screen
    # without "Please log in again".
    _open_log_out(page)
    page.click("#logout-anyway")
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#login-error")).to_have_text("")
    assert {k: page.evaluate(f"localStorage.getItem('{k}')") for k in dads} == dads

    # Mom signs in again, online: nothing sent, no "waiting" or "not saved" notice.
    page.unroute(API)
    _sign_in(page, family.parent)
    expect(page.locator("#view-main")).to_be_visible()
    expect(big).to_be_enabled()
    expect(page.locator("#sync-status")).to_be_hidden()
    expect(page.locator("#dropped-taps")).to_be_hidden()
    assert family.api.sleeps(family.baby_id) == [], "mom's deleted taps were never sent"

    # Dad signs in on the same phone: his waiting SLEEP syncs with its own time.
    _open_log_out(page)  # nothing of mom's waiting: no question
    expect(page.locator("#view-auth")).to_be_visible()
    expect(sheet).to_be_hidden()
    _sign_in(page, dad)
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#dropped-taps")).to_be_visible()  # his not-saved tap, still listed
    expect(page.locator("#sync-status")).to_be_hidden(timeout=KEPT_MS)
    [sleep] = family.api.sleeps(family.baby_id)
    assert datetime.fromisoformat(sleep["start_at"]) == datetime.fromisoformat(dad_at)
    assert _stored(page, "tapQueue") == []


def test_a_consultant_logs_out_with_no_question(app: App) -> None:
    family = app.new_family()
    consultant = app.add_consultant(family)
    page = app.open(consultant)
    page.click("#view-clients .account-open")
    page.click("#logout-btn")
    expect(page.locator("#view-auth")).to_be_visible()
    expect(page.locator("#logout-dialog")).to_be_hidden()
