"""A start or stop refused in the "Woke up / Fell asleep earlier" sheet reloads Today (#491).

Two parents log for one baby. Parent A opens the sheet, parent B taps the big button on the
other phone, and A's pick is refused ("the baby isn't asleep" / "already asleep"). The sheet
stays open with that message (#253), and Today behind it now shows what the server has, so
the screen never says the opposite of the message. Before #491 Today kept the old button
until a second, refused tap.
"""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import STATIC, TZ, App, Family, ToastRecorder, new_person

# The class itself, whatever other classes the button has and in whatever order.
SLEEPING = re.compile(r"\bsleeping\b")


def _text(lang: str) -> dict[str, str]:
    """The app's strings in ``lang``, as the page shows them."""
    text: dict[str, str] = json.loads(
        (STATIC / "locales" / f"{lang}.json").read_text(encoding="utf-8")
    )
    return text


def _refused_pick(
    app: App,
    family: Family,
    lang: str,
    *,
    asleep: bool,
    before_pick: Callable[[Page], None] | None = None,
) -> tuple[Page, ToastRecorder]:
    """Open the sheet as parent A, let parent B tap the big button, pick "5 min ago" (refused)
    and return A's page with the sheet still open, once the quiet reload that follows the
    refusal has its answer (or has failed). ``asleep``: a sleep is running at the start (so
    the sheet is "Woke up earlier" and B stops the sleep); else the mirror. ``before_pick``
    runs on A's page right before the pick (e.g. to cut the reload off). Also returns a
    ``ToastRecorder`` started right before the pick, for "no toast came on top of the
    refusal" (#544)."""
    other = app.join(family, app.auth.add(new_person("parentb")), "parent")
    if asleep:
        family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=30))
    family.skip_log_questions()
    page = app.open(family.parent, lang=lang)
    link = page.locator("#earlier-btn:not(.pending)")
    expect(link).to_be_visible()
    link.click()
    expect(page.locator("#when-dialog")).to_be_visible()
    if asleep:
        other.post(f"/api/babies/{family.baby_id}/sleep/stop", json={})
    else:
        # 40 minutes back, so its start time differs from anything A's pick would have saved.
        at = (datetime.now(UTC) - timedelta(minutes=40)).isoformat()
        other.post(f"/api/babies/{family.baby_id}/sleep/start", json={"at": at})
    if before_pick is not None:
        before_pick(page)
    toasts = ToastRecorder(page)
    with page.expect_request(lambda r: "/sleep/status" in r.url) as reload:
        with page.expect_response(
            lambda r: "/sleep/st" in r.url and r.request.method == "POST"
        ) as r:
            page.click('#when-options button[data-min="5"]')
        assert r.value.status == 409
    # The reload's answer in full (None: no answer, the request failed), so what the page does
    # with it is what a "no toast" check sees; never a fixed wait.
    answer = reload.value.response()
    if answer is not None:
        answer.body()
    return page, toasts


@pytest.mark.parametrize("lang", ["en", "he"])
def test_cancel_after_a_refused_woke_up_earlier_shows_the_server_state(app: App, lang: str) -> None:
    """QA's test on #491: the sleep was ended on the other phone; after the refusal and
    Cancel, Today shows "Start sleep" and awake. The refusal text is the same as before and no
    toast comes on top of it."""
    text = _text(lang)
    family = app.new_family()
    page, toasts = _refused_pick(app, family, lang, asleep=True)
    expect(page.locator("#when-error")).to_have_text(text["main.tapNotAsleep"])
    # Already right behind the open sheet, and the sheet's message still there after the reload.
    expect(page.locator("#big-text")).to_have_text(text["main.sleep"])
    expect(page.locator("#status-label")).to_have_text(text["main.awake"])
    expect(page.locator("#when-dialog")).to_be_visible()
    expect(page.locator("#when-error")).to_have_text(text["main.tapNotAsleep"])
    toasts.assert_none()
    page.click("#when-cancel")
    expect(page.locator("#big-text")).to_have_text(text["main.sleep"])
    expect(page.locator("#big-btn")).not_to_have_class(SLEEPING)
    # Nothing saved twice: still the one sleep, ended by the other parent.
    [only] = family.api.sleeps(family.baby_id)
    assert only["end_at"] is not None


@pytest.mark.parametrize("lang", ["en", "he"])
def test_cancel_after_a_refused_fell_asleep_earlier_shows_the_server_state(
    app: App, lang: str
) -> None:
    """The mirror: the other parent started a sleep while A's "Fell asleep earlier" was open.
    After the refusal, Today shows "Wake up", asleep, since the other parent's start time."""
    text = _text(lang)
    family = app.new_family()
    page, toasts = _refused_pick(app, family, lang, asleep=False)
    expect(page.locator("#when-error")).to_have_text(text["main.tapAlreadyAsleep"])
    expect(page.locator("#big-text")).to_have_text(text["main.wakeUp"])
    toasts.assert_none()
    page.click("#when-cancel")
    expect(page.locator("#big-text")).to_have_text(text["main.wakeUp"])
    expect(page.locator("#status-label")).to_have_text(text["main.asleep"])
    [only] = family.api.sleeps(family.baby_id)
    assert only["end_at"] is None
    start = datetime.fromisoformat(only["start_at"].replace("Z", "+00:00"))
    expect(page.locator("#status-since")).to_contain_text(start.astimezone(TZ).strftime("%H:%M"))


def test_escape_after_a_refusal_keeps_the_reloaded_state(app: App) -> None:
    """Closing the sheet with Esc instead of Cancel: the same screen behind it."""
    text = _text("en")
    family = app.new_family()
    page, _ = _refused_pick(app, family, "en", asleep=True)
    expect(page.locator("#big-text")).to_have_text(text["main.sleep"])
    page.keyboard.press("Escape")
    expect(page.locator("#when-dialog")).to_be_hidden()
    expect(page.locator("#big-text")).to_have_text(text["main.sleep"])


def test_a_failed_reload_after_a_refusal_shows_nothing_new(app: App) -> None:
    """#491's Done when: if the reload itself fails (no connection), the sheet keeps the
    refusal and no toast comes on top of it (the reload is quiet)."""
    text = _text("en")
    family = app.new_family()
    statuses: list[str] = []

    def cut_status(page: Page) -> None:
        def abort(route: Route) -> None:
            statuses.append(route.request.url)
            route.abort()

        page.route("**/sleep/status*", abort)

    # Returns once the reload has failed (the route aborted it).
    page, toasts = _refused_pick(app, family, "en", asleep=True, before_pick=cut_status)
    assert statuses, "the refusal started a reload"
    expect(page.locator("#when-dialog")).to_be_visible()
    expect(page.locator("#when-error")).to_have_text(text["main.tapNotAsleep"])
    toasts.assert_none()


def test_a_lost_connection_on_the_save_reloads_nothing(app: App) -> None:
    """No answer from the server is not a refusal: the save may still have landed, so the
    sheet shows its connection message and Today is not reloaded (as before #491)."""
    family = app.new_family()
    family.skip_log_questions()
    page = app.open(family.parent)
    link = page.locator("#earlier-btn:not(.pending)")
    expect(link).to_be_visible()
    link.click()
    page.route("**/sleep/start", lambda route: route.abort())
    reloads: list[str] = []
    page.on("request", lambda req: reloads.append(req.url) if "/sleep/status" in req.url else None)
    page.click('#when-options button[data-min="5"]')
    expect(page.locator("#when-error")).not_to_be_empty()
    page.wait_for_timeout(1000)  # long enough for a reload to have started
    assert reloads == []
    expect(page.locator("#when-dialog")).to_be_visible()
