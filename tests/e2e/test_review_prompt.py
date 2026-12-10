"""The "Was this right?" question about an automatic stop (#30), shown over the main screen.

#196: beside a sleep running now, a question about a stop two days ago must name that day,
or "We stopped Test Baby's nap at 13:00" reads as today's nap. Which stops get a day (the
sleep-day rules) is tested in ``test_prompts.py``; the wording in
``tests/js/log_prompts.test.cjs``. Here: the real screen, end to end.
"""

from datetime import UTC, datetime, timedelta

from playwright.sync_api import expect

from tests.e2e.harness import TZ, App, days_ago_at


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
