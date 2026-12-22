"""Unread comments in the browser (#20), with two members of one family: a parent and the
consultant, each on their own 360 px phone.

* The consultant comments on a sleep and writes a general note: the parent's main screen
  shows "2 new comments" with the consultant's name; tapping the sleep's line opens that
  sleep over the log, and the badge drops to the note; tapping "in Notes" opens the notes
  and the badge is gone, also on the main screen.
* The parent's reply is new for the consultant (in the log header), never for the parent.
* "Mark all as read" clears it at once; the Hebrew screen shows the badge in Hebrew.
* A comment on a sleep two weeks back opens its sheet over the log at that sleep's week,
  with its day chosen (#312).
* A thread longer than the sheet shows (#232): Notes opens with the newest note at the
  bottom, "Older comments aren't shown" above the first, and nothing left unread; in
  English and Hebrew.

The sleep is 4 days back, so none of the main screen's questions (#30) opens over it.
"""

import json
from datetime import datetime, timedelta

import pytest
from playwright.sync_api import Page, expect

from tests.e2e.harness import STATIC, TZ, App, Family, Person, days_ago_at, en, show_log_day

_HE: dict[str, str] = json.loads((STATIC / "locales" / "he.json").read_text(encoding="utf-8"))


def _setup(app: App) -> tuple[Family, Person, str]:
    family = app.new_family("Noa")
    consultant = app.add_consultant(family)
    sleep = family.api.add_sleep(family.baby_id, days_ago_at(4, 13), days_ago_at(4, 14, 30))
    return family, consultant, str(sleep["id"])


def _comment(app: App, who: Person, family: Family, body: str, sleep_id: str | None) -> None:
    payload = {"body": body, **({"sleep_session_id": sleep_id} if sleep_id else {})}
    app.api(who).post(f"/api/babies/{family.baby_id}/comments", json=payload)


def _fits(page: Page) -> None:
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 360, width


def test_parent_sees_the_consultants_comments_until_opened(app: App) -> None:
    family, consultant, sleep_id = _setup(app)
    _comment(app, consultant, family, "Was she fed before this nap?", sleep_id)
    _comment(app, consultant, family, "Plan for this week: bedtime 19:00", None)

    page = app.open(family.parent)
    badge = page.locator("#unread-main")
    expect(badge).to_be_visible()
    expect(badge.locator(".unread-head strong")).to_have_text(en("unread.count", n=2))
    expect(badge.locator(".unread-item")).to_have_count(2)
    expect(badge.locator(".unread-item").first).to_contain_text(consultant.name)
    expect(badge.locator(".unread-item").first).to_contain_text(en("role.badge.consultant"))
    _fits(page)

    # The newest thread (the note) is listed first; tap the sleep's line.
    page.locator(f'#unread-main .unread-item[data-sleep="{sleep_id}"]').click()
    expect(page.locator("#view-log")).to_be_visible()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    expect(page.locator("#sleep-comments")).to_contain_text("Was she fed before this nap?")
    log_badge = page.locator("#unread-log")
    # Opening the thread marked it read: only the note is left.
    expect(log_badge.locator(".unread-head strong")).to_have_text(en("unread.count.one"))
    page.click("#sleep-close")
    expect(log_badge.locator(".unread-item")).to_contain_text(en("unread.inNotes"))
    _fits(page)

    log_badge.locator(".unread-item").click()
    expect(page.locator("#notes-dialog")).to_be_visible()
    expect(page.locator("#notes-thread")).to_contain_text("bedtime 19:00")
    expect(log_badge).to_be_hidden()
    page.click("#notes-close")
    page.click("#tab-today")
    expect(page.locator("#view-main")).to_be_visible()
    expect(page.locator("#unread-main")).to_be_hidden()


def test_the_consultant_sees_the_parents_reply_and_nobody_their_own(app: App) -> None:
    family, consultant, sleep_id = _setup(app)
    _comment(app, consultant, family, "Was she fed?", sleep_id)

    # The parent replies from the sleep's sheet.
    parent = app.open(family.parent)
    parent.click("#log-btn")
    show_log_day(parent, days_ago_at(4, 13))
    parent.locator("#log-list .entry").first.click()
    parent.fill("#sleep-comment-form textarea", "Yes, at 12:40")
    parent.click("#sleep-comment-form button[type=submit]")
    expect(parent.locator("#sleep-comments")).to_contain_text("Yes, at 12:40")
    parent.click("#sleep-close")
    expect(parent.locator("#unread-log")).to_be_hidden()  # never one's own comment

    cons = app.open(consultant)
    cons.locator(f'.client[data-id="{family.baby_id}"]').click()
    cons.click("#log-btn")  # a consultant lands on Today (#309)
    expect(cons.locator("#view-log")).to_be_visible()
    badge = cons.locator("#unread-log")
    expect(badge.locator(".unread-head strong")).to_have_text(en("unread.count.one"))
    expect(badge.locator(".unread-item")).to_contain_text(family.parent.name)
    expect(badge.locator(".unread-item")).not_to_contain_text(en("role.badge.consultant"))
    _fits(cons)

    badge.locator(".unread-all").click()
    expect(badge).to_be_hidden()


def test_the_badge_in_hebrew(app: App) -> None:
    family, consultant, sleep_id = _setup(app)
    _comment(app, consultant, family, "Was she fed?", sleep_id)
    page = app.open(family.parent, lang="he")
    badge = page.locator("#unread-main")
    expect(badge.locator(".unread-head strong")).to_have_text(_HE["unread.count.one"])
    expect(badge.locator(".unread-all")).to_have_text(_HE["unread.markAll"])
    expect(page.locator("html")).to_have_attribute("dir", "rtl")
    _fits(page)


def test_a_comment_two_weeks_back_opens_the_log_at_that_week(app: App) -> None:
    family = app.new_family("Noa")
    consultant = app.add_consultant(family)
    family.api.add_sleep(family.baby_id, days_ago_at(1, 9), days_ago_at(1, 10))
    old = family.api.add_sleep(family.baby_id, days_ago_at(16, 13), days_ago_at(16, 14))
    _comment(app, consultant, family, "How was this nap?", str(old["id"]))
    family.skip_log_questions()  # at any hour: no question (#30) over the page
    page = app.open(family.parent)
    page.locator(f'#unread-main .unread-item[data-sleep="{old["id"]}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()
    expect(page.locator("#sleep-comments")).to_contain_text("How was this nap?")
    # Under the sheet: the log at that week (ending 14 sleep days before today), its day chosen.
    today = (datetime.now(TZ) - timedelta(hours=7)).date()
    day = days_ago_at(16, 13).date().isoformat()
    expect(page.locator("#log-week .log-day").first).to_have_attribute(
        "data-day", (today - timedelta(days=14)).isoformat()
    )
    expect(page.locator(f'#log-week .log-day[data-day="{day}"]')).to_have_attribute(
        "aria-pressed", "true"
    )
    page.click("#sleep-close")
    expect(page.locator(f'#log-list .entry[data-id="{old["id"]}"]')).to_be_visible()
    expect(page.locator("#log-list section.day")).to_have_count(1)


@pytest.mark.parametrize("lang", ["en", "he"])
def test_a_long_thread_opens_at_its_newest_note(app: App, lang: str) -> None:
    family = app.new_family("Noa")
    consultant = app.add_consultant(family)
    writer = app.api(consultant)
    for i in range(201):  # one more than the sheet shows
        writer.post(f"/api/babies/{family.baby_id}/comments", json={"body": f"n{i}"})
    family.skip_log_questions()
    page = app.open(family.parent, lang=lang)
    expect(page.locator("#today-notes .notes-count")).to_have_text("201")
    page.click("#today-notes")
    thread = page.locator("#notes-thread")
    expect(thread.locator(".bubble")).to_have_count(200)
    older = _HE["comments.olderNotShown"] if lang == "he" else en("comments.olderNotShown")
    expect(thread.locator(".thread-cut")).to_have_text(older)
    expect(thread.locator(".bubble").first.locator("p")).to_have_text("n1")
    expect(thread.locator(".bubble").last.locator("p")).to_have_text("n200")
    # The sheet scrolled to the newest, and opening it read the whole thread.
    expect(thread.locator(".bubble").last).to_be_in_viewport()
    expect(page.locator("#today-notes .notes-count")).to_be_hidden()
    _fits(page)
