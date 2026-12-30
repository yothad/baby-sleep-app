"""The "Was this right?" question about an automatic stop (#30), shown over the main screen.

#196: beside a sleep running now, a question about a stop two days ago must name that day,
or "We stopped Test Baby's nap at 13:00" reads as today's nap. Which stops get a day (the
sleep-day rules) is tested in ``test_prompts.py``; the wording in
``tests/js/log_prompts.test.cjs``. Here: the real screen, end to end.

#245: an answer about a stop older than the lookback (the sheet left open) closes the sheet
with its own toast, not "Already answered on another phone".

#527: "Still asleep" refused because the other parent tapped SLEEP meanwhile says so in the
app's words (``main.tapAlreadyAsleep``), in English and in Hebrew, not the server's English.

#537: any of the three answers about a sleep the other parent deleted meanwhile (404) closes
the sheet with the app's words (``comments.sleepGone``) and reloads Today, as on the other
sheets about one sleep (#412).
"""

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import pytest
from playwright.sync_api import Page, expect
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from baby_sleep.models import EndReason, SleepSession
from baby_sleep.tuning import REVIEW_AUTO_STOP_LOOKBACK_DAYS
from tests.e2e.harness import (
    TZ,
    Api,
    App,
    Family,
    assert_fits,
    assert_message_on_screen,
    days_ago_at,
    en,
    he,
    new_person,
)
from tests.live_server import LiveServer


def _day_label(d: datetime) -> str:
    """The app's day label in English ("Mon 7 Dec", fmtSleepDay in en-GB)."""
    local = d.astimezone(TZ)
    return f"{local:%a} {local.day} {local:%b}"


def test_review_of_an_earlier_day_names_the_day_beside_a_running_sleep(app: App) -> None:
    family = app.new_family()
    # A nap started two days ago and forgotten: starting today's sleep stops it automatically
    # at its limit first (#29), so the log has an unanswered automatic stop and a sleep running.
    family.api.add_sleep(family.baby_id, days_ago_at(2, 10))
    family.api.add_sleep(family.baby_id, datetime.now(UTC) - timedelta(minutes=40))
    stopped = next(s for s in family.api.sleeps(family.baby_id) if s["end_reason"] == "auto_limit")
    end = datetime.fromisoformat(stopped["end_at"].replace("Z", "+00:00"))
    assert end.astimezone(TZ).date() == days_ago_at(2, 10).date()

    page = app.open(family.parent)
    expect(page.locator("#when-dialog")).to_be_visible()
    title = page.locator("#when-title")
    expect(title).to_contain_text(f"nap on {_day_label(end)} at {end.astimezone(TZ):%H:%M}")
    expect(page.locator("#big-btn")).to_have_class("big-btn sleeping")

    # A wake-up before the start: the error names the start's day too.
    start = datetime.fromisoformat(stopped["start_at"].replace("Z", "+00:00"))
    early = (start - timedelta(minutes=30)).astimezone(TZ).strftime("%Y-%m-%dT%H:%M")
    page.fill("#when-form input[name=at]", early)
    page.click("#when-form button[type=submit]")
    expect(page.locator("#when-error")).to_contain_text(
        f"({_day_label(start)}, {start.astimezone(TZ):%H:%M})"
    )


def _move_back(server: LiveServer, sleep_id: str, days: int) -> None:
    """Move a sleep ``days`` earlier in the live server's database: as if the sheet had
    been left open that long (the server's clock can't be moved)."""
    engine = create_engine(server.database_url)
    try:
        with Session(engine) as db:
            row = db.get(SleepSession, uuid.UUID(sleep_id))
            assert row is not None and row.end_at is not None
            row.start_at -= timedelta(days=days)
            row.end_at -= timedelta(days=days)
            db.commit()
    finally:
        engine.dispose()


@pytest.mark.parametrize("lang", ["en", "he"])
def test_an_answer_too_long_after_the_stop_says_so(app: App, server: LiveServer, lang: str) -> None:
    family = app.new_family()
    family.api.add_sleep(family.baby_id, days_ago_at(2, 10))  # forgotten: stopped on opening
    page = app.open(family.parent, lang=lang)
    expect(page.locator("#when-dialog")).to_be_visible()
    stopped = next(s for s in family.api.sleeps(family.baby_id) if s["end_reason"] == "auto_limit")
    _move_back(server, stopped["id"], REVIEW_AUTO_STOP_LOOKBACK_DAYS)

    page.locator("#when-options button[data-answer=right]").click()
    expect(page.locator("#when-dialog")).to_be_hidden()
    toast = page.locator("#toast")
    expect(toast).to_have_text((he if lang == "he" else en)("prompt.tooOld"))
    assert_fits(page, "#toast", lang)
    assert (
        next(s for s in family.api.sleeps(family.baby_id) if s["id"] == stopped["id"])["end_reason"]
        == "auto_limit"
    )  # nothing saved


def _mark_stopped_by_the_app(server: LiveServer, sleep_id: str) -> None:
    """Make a finished sleep an unanswered automatic stop in the live server's database, so
    "Was this right?" asks about it and offers "Still asleep" (it ended minutes ago; the
    server's clock can't be moved to a real nap's limit)."""
    engine = create_engine(server.database_url)
    try:
        with Session(engine) as db:
            row = db.get(SleepSession, uuid.UUID(sleep_id))
            assert row is not None
            row.end_reason = EndReason.AUTO_LIMIT
            db.commit()
    finally:
        engine.dispose()


def _tap_still_asleep_after(
    app: App,
    server: LiveServer,
    family: Family,
    other_does: Callable[[Api], object],
    *,
    lang: str,
    height: int = 780,
    answer: str = "still_asleep",
    status: int = 409,
) -> Page:
    """Open "Was this right?" about a nap the app stopped 20 minutes ago, let the second
    parent act on their phone meanwhile (``other_does``), give ``answer`` ("still_asleep",
    "right", or "woke_at": Save with a wake-up time 10 minutes before the stop), check the
    server refused it with ``status`` and return the first parent's page."""
    other = app.join(family, app.auth.add(new_person("parentb")), "parent")
    now = datetime.now(UTC)
    nap = family.api.add_sleep(
        family.baby_id, now - timedelta(minutes=80), now - timedelta(minutes=20)
    )
    _mark_stopped_by_the_app(server, nap["id"])
    page = app.open(family.parent, lang=lang, height=height)
    expect(page.locator("#when-dialog")).to_be_visible()
    still = page.locator("#when-options button[data-answer=still_asleep]")
    expect(still).to_be_visible()
    other_does(other)
    with page.expect_response(lambda r: "/sleep/prompt/review" in r.url) as r:
        if answer == "woke_at":
            woke = (now - timedelta(minutes=30)).astimezone(TZ).strftime("%Y-%m-%dT%H:%M")
            page.fill("#when-form input[name=at]", woke)
            page.click("#when-form button[type=submit]")
        else:
            page.locator(f"#when-options button[data-answer={answer}]").click()
    assert r.value.status == status
    return page


@pytest.mark.parametrize(("lang", "height"), [("en", 780), ("he", 780), ("en", 480), ("he", 480)])
def test_still_asleep_refused_as_already_asleep_says_so_in_the_app_language(
    app: App, server: LiveServer, lang: str, height: int
) -> None:
    family = app.new_family()
    start = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()

    def other_taps_sleep(other: Api) -> object:
        return other.post(f"/api/babies/{family.baby_id}/sleep/start", json={"at": start})

    page = _tap_still_asleep_after(app, server, family, other_taps_sleep, lang=lang, height=height)
    expect(page.locator("#when-error")).to_have_text(
        (he if lang == "he" else en)("main.tapAlreadyAsleep")
    )
    expect(page.locator("#when-dialog")).to_be_visible()  # the sheet stays open
    assert_message_on_screen(page, "when-error", "when-form")  # above Save, also at 480 px high
    sleeps = family.api.sleeps(family.baby_id)
    assert len([s for s in sleeps if s["end_at"] is None]) == 1  # only the other parent's sleep
    assert [s["end_reason"] for s in sleeps if s["end_at"]] == ["auto_limit"]  # nap not reopened


def test_still_asleep_refused_for_another_reason_shows_what_it_did_before(
    app: App, server: LiveServer
) -> None:
    """A refusal the app has no words for keeps the server's text (out of scope in #527)."""
    family = app.new_family()
    now = datetime.now(UTC)

    def other_adds_a_later_sleep(other: Api) -> object:
        return other.add_sleep(
            family.baby_id, now - timedelta(minutes=10), now - timedelta(minutes=5)
        )

    page = _tap_still_asleep_after(app, server, family, other_adds_a_later_sleep, lang="he")
    expect(page.locator("#when-error")).to_have_text("Only the most recent sleep can be reopened")
    expect(page.locator("#when-dialog")).to_be_visible()


# The server's 404 text for a sleep that isn't there (routers/prompts.py, on PromptNotFound).
SLEEP_NOT_FOUND = "Sleep entry not found"


@pytest.mark.parametrize("answer", ["still_asleep", "right", "woke_at"])
@pytest.mark.parametrize("lang", ["en", "he"])
def test_an_answer_about_a_deleted_sleep_closes_the_sheet(
    app: App, server: LiveServer, lang: str, answer: str
) -> None:
    """#537: the other parent deletes the nap while "Was this right?" is open; any answer
    (404) closes the sheet, says so in the app's words inside 360 px, and Today reloads
    without the nap."""
    family = app.new_family()

    def other_deletes_the_nap(other: Api) -> object:
        nap = other.sleeps(family.baby_id)[0]
        return other.client.delete(
            f"/api/babies/{family.baby_id}/sleep/{nap['id']}"
        ).raise_for_status()

    page = _tap_still_asleep_after(
        app, server, family, other_deletes_the_nap, lang=lang, answer=answer, status=404
    )
    expect(page.locator("#when-dialog")).to_be_hidden()
    expect(page.locator("#toast")).to_have_text((he if lang == "he" else en)("comments.sleepGone"))
    assert_fits(page, "#toast", f"the deleted-sleep toast ({lang})")
    expect(page.locator("body")).not_to_contain_text(SLEEP_NOT_FOUND)
    # Today reloaded: the deleted nap left the bars (it was the family's only sleep).
    expect(page.locator("#today-bars .bar-seg")).to_have_count(0)
    assert family.api.sleeps(family.baby_id) == []
