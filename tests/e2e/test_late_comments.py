"""A comments answer that arrives late never lands in another sheet (#441).

The sleep sheet's ``#sleep-comments`` and the Notes sheet's ``#notes-thread`` are reused for
every sleep and every baby. On a slow connection a thread's answer can arrive after its sheet
was closed, or after another sleep's or another baby's thread was opened in it. Such an
answer (comments or an error) must be dropped: nothing drawn, nothing marked read. The same
goes for the reload after Send or Delete. The usual case (open a thread: it shows and is
marked read) is in ``test_unread_comments.py`` and ``test_sheets.py``.

Each test holds one request back with ``HeldRequests``. Synthetic families only, set up
through the API.
"""

from typing import Any

import pytest
from playwright.sync_api import Page, Request, expect

from tests.e2e.harness import (
    App,
    Family,
    HeldRequests,
    days_ago_at,
    en,
    new_person,
    show_log_sleep,
)


def _two_naps(app: App) -> tuple[Family, str, str]:
    """A family with two naps yesterday; only the first has a comment. Returns the family and
    the two naps' ids."""
    fam = app.new_family()
    a = fam.api.add_sleep(fam.baby_id, days_ago_at(1, 13), days_ago_at(1, 14))
    b = fam.api.add_sleep(fam.baby_id, days_ago_at(1, 16), days_ago_at(1, 17))
    path = f"/api/babies/{fam.baby_id}/comments"
    fam.api.post(path, json={"body": "only on the first nap", "sleep_session_id": a["id"]})
    fam.skip_log_questions()
    return fam, str(a["id"]), str(b["id"])


def _open_sleep(page: Page, sleep_id: str) -> None:
    """Tap the sleep's row on the log (its sheet opens and asks for its comments)."""
    show_log_sleep(page, sleep_id)
    page.locator(f'#log-list .entry[data-id="{sleep_id}"]').click()
    expect(page.locator("#sleep-dialog")).to_be_visible()


def _close_sheet(page: Page, dialog: str) -> None:
    page.keyboard.press("Escape")
    expect(page.locator(dialog)).to_be_hidden()


def _unread(app: App, fam: Family) -> int:
    """The parent's unread comments for the family's baby, as the server counts them."""
    count: int = app.api(fam.parent).get(f"/api/babies/{fam.baby_id}/comments/unread")["count"]
    return count


def test_late_comments_of_another_sleep_are_not_shown(app: App) -> None:
    """QA's steps: sleep A (slow), close, open sleep B; A's answer must not replace B's."""
    fam, a, b = _two_naps(app)
    page = app.open(fam.parent)
    page.click("#log-btn")
    held = HeldRequests(page, f"**/comments?*sleep_session_id={a}*")
    _open_sleep(page, a)
    held.wait_held()  # the request was sent, and is held
    _close_sheet(page, "#sleep-dialog")
    _open_sleep(page, b)
    expect(page.locator("#sleep-comments")).to_contain_text(en("comments.empty"))
    held.release()
    held.wait_handled()  # A's late answer reached the page and was handled
    expect(page.locator("#sleep-comments")).not_to_contain_text("only on the first nap")
    expect(page.locator("#sleep-comments")).to_contain_text(en("comments.empty"))


def test_a_late_error_is_not_written_into_another_sleeps_sheet(app: App) -> None:
    fam, a, b = _two_naps(app)
    page = app.open(fam.parent)
    page.click("#log-btn")
    held = HeldRequests(page, f"**/comments?*sleep_session_id={a}*")
    _open_sleep(page, a)
    held.wait_held()  # the request was sent, and is held
    _close_sheet(page, "#sleep-dialog")
    _open_sleep(page, b)
    expect(page.locator("#sleep-comments")).to_contain_text(en("comments.empty"))
    held.fail(404)  # answered "Not found"
    held.wait_handled()
    expect(page.locator("#sleep-comments")).not_to_contain_text("Not found")
    expect(page.locator("#sleep-comments")).to_contain_text(en("comments.empty"))


def _alpha_and_beta(app: App) -> tuple[Family, Family]:
    """One parent with two babies, Alpha and Beta, each with one general note by that baby's
    second parent (so it is unread for the first parent)."""
    alpha = app.new_family("Synthetic Alpha")
    beta_row: dict[str, Any] = alpha.api.post(
        "/api/babies", json={"name": "Synthetic Beta", "timezone": "Asia/Jerusalem"}
    )
    beta = Family(alpha.parent, str(beta_row["id"]), "Synthetic Beta", alpha.api)
    for fam, body in ((alpha, "Alpha's note: medicine at 18:00"), (beta, "Beta's note")):
        other = app.join(fam, app.auth.add(new_person("parent")), "parent")
        other.post(f"/api/babies/{fam.baby_id}/comments", json={"body": body})
    return alpha, beta


def _notes_count(page: Page) -> Any:
    return page.locator("#today-notes .notes-count")


def test_late_notes_of_another_baby_are_not_shown_nor_marked_read(app: App) -> None:
    """The issue's steps: Alpha's Notes (slow), close, switch to Beta, Notes. Alpha's answer
    arrives last: Beta's sheet keeps Beta's note, and no "seen" is sent for it."""
    alpha, beta = _alpha_and_beta(app)
    page = app.open(alpha.parent, baby_id=alpha.baby_id)
    expect(page.locator("#today-baby")).to_have_text("Synthetic Alpha")
    expect(_notes_count(page)).to_have_text("1")
    held = HeldRequests(page, f"**/babies/{alpha.baby_id}/comments?*general=true*")
    page.click("#today-notes")
    held.wait_held()  # the request was sent, and is held
    _close_sheet(page, "#notes-dialog")

    page.click("#tab-more")
    page.locator(f'#baby-list [data-id="{beta.baby_id}"]').click()
    expect(page.locator("#today-baby")).to_have_text("Synthetic Beta")
    page.click("#tab-more")
    with page.expect_response(lambda r: r.url.endswith("/comments/seen")):
        page.click("#more-notes")  # Beta's own answer is shown and marked read
    expect(page.locator("#notes-thread")).to_contain_text("Beta's note")

    seen: list[str] = []
    page.on("request", lambda r: seen.append(r.url) if r.url.endswith("/comments/seen") else None)
    held.release()
    held.wait_handled()  # A's late answer reached the page and was handled
    expect(page.locator("#notes-thread")).to_contain_text("Beta's note")
    expect(page.locator("#notes-thread")).not_to_contain_text("Alpha's note")
    assert seen == []
    assert _unread(app, alpha) == 1  # Alpha's note was never on screen


def test_a_sheet_closed_before_its_answer_marks_nothing_read(app: App) -> None:
    alpha, _ = _alpha_and_beta(app)
    page = app.open(alpha.parent, baby_id=alpha.baby_id)
    expect(_notes_count(page)).to_have_text("1")
    held = HeldRequests(page, f"**/babies/{alpha.baby_id}/comments?*general=true*")
    page.click("#today-notes")
    held.wait_held()  # the request was sent, and is held
    _close_sheet(page, "#notes-dialog")
    seen: list[Request] = []
    page.on("request", lambda r: seen.append(r) if r.url.endswith("/comments/seen") else None)
    held.release()
    held.wait_handled()  # A's late answer reached the page and was handled
    assert seen == []
    assert _unread(app, alpha) == 1
    expect(_notes_count(page)).to_have_text("1")


@pytest.mark.parametrize("action", ["send", "delete"])
def test_the_reload_after_send_or_delete_stays_in_its_own_sheet(app: App, action: str) -> None:
    """Send or Delete on sleep A, held; close, open sleep B; then A's request goes through.
    A's reload must not take over B's sheet."""
    fam, a, b = _two_naps(app)
    # A's thread keeps a comment after the Delete, so a wrong reload would show something.
    path = f"/api/babies/{fam.baby_id}/comments"
    fam.api.post(path, json={"body": "also on the first nap", "sleep_session_id": a})
    page = app.open(fam.parent)
    page.click("#log-btn")
    _open_sleep(page, a)
    expect(page.locator("#sleep-comments")).to_contain_text("also on the first nap")
    if action == "send":
        held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
        page.fill("#sleep-comment-form [name=body]", "a second one on the first nap")
        page.click("#sleep-comment-form button[type=submit]")
    else:
        held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments/*")
        page.locator("#sleep-comments .del").first.click()
    held.wait_held()  # the request was sent, and is held
    _close_sheet(page, "#sleep-dialog")
    _open_sleep(page, b)
    expect(page.locator("#sleep-comments")).to_contain_text(en("comments.empty"))
    held.release()
    held.wait_handled()  # A's late answer reached the page and was handled
    expect(page.locator("#sleep-comments")).to_contain_text(en("comments.empty"))
    expect(page.locator("#sleep-comments")).not_to_contain_text("first nap")
