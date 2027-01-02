"""A comments answer that arrives late never lands in another sheet (#441).

The sleep sheet's ``#sleep-comments`` and the Notes sheet's ``#notes-thread`` are reused for
every sleep and every baby. On a slow connection a thread's answer can arrive after its sheet
was closed, or after another sleep's or another baby's thread was opened in it. Such an
answer (comments or an error) must be dropped: nothing drawn, nothing marked read. The same
goes for the reload after Send or Delete. The usual case (open a thread: it shows and is
marked read) is in ``test_unread_comments.py`` and ``test_sheets.py``.

A Send belongs to its own thread too (#525): when it comes back after its sheet was closed or
opened on another thread, it leaves that sheet's text, error line and Send button alone. A
late success shows nothing; a late failure says so in a toast (a deleted sleep in the
"sleep was deleted" words), and the unsent text is back in its box when that thread is opened
again.

Each test holds one request back with ``HeldRequests``. Synthetic families only, set up
through the API.
"""

from typing import Any

import pytest
from playwright.sync_api import Page, Request, expect

from tests.e2e.harness import (
    PASSWORD,
    App,
    Family,
    HeldRequests,
    ToastRecorder,
    assert_fits,
    days_ago_at,
    en,
    he,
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


# The sleep sheet's comment box, its Send button and its error line (#525).
BOX = "#sleep-comment-form [name=body]"
SEND = "#sleep-comment-form button[type=submit]"
ERROR = "#sleep-error"


def _open_log(app: App, fam: Family, who: str = "parent") -> Page:
    """The log, as the family's parent or as a consultant following the baby."""
    if who == "parent":
        page = app.open(fam.parent)
    else:
        page = app.open(app.add_consultant(fam))
        page.get_by_text(fam.baby_name).first.click()
    page.click("#log-btn")
    return page


def _send_on_a_then_open_b(page: Page, fam: Family, a: str, b: str) -> HeldRequests:
    """Send a comment on nap A (held), close its sheet, open nap B and start typing there.
    Returns the held Send."""
    _open_sleep(page, a)
    held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
    page.fill(BOX, "sent on nap A")
    page.click(SEND)
    held.wait_held()
    _close_sheet(page, "#sleep-dialog")
    _open_sleep(page, b)
    expect(page.locator(SEND)).to_be_enabled()  # A's Send is not B's
    page.fill(BOX, "typing on nap B")
    return held


def _b_is_untouched(page: Page) -> None:
    expect(page.locator(BOX)).to_have_value("typing on nap B")
    expect(page.locator(ERROR)).to_be_empty()
    expect(page.locator(SEND)).to_be_enabled()


def _bodies(app: App, fam: Family, sleep_id: str) -> list[str]:
    """The comments on a sleep, as the server has them."""
    rows = fam.api.get(f"/api/babies/{fam.baby_id}/comments?sleep_session_id={sleep_id}")
    return [str(r["body"]) for r in rows]


def test_a_late_sent_comment_leaves_the_other_sleeps_box_alone(app: App) -> None:
    """QA's steps (#525): A's Send succeeds late; B's typed text stays, and no toast."""
    fam, a, b = _two_naps(app)
    page = _open_log(app, fam)
    held = _send_on_a_then_open_b(page, fam, a, b)
    toasts = ToastRecorder(page)
    held.release()
    held.wait_handled()
    _b_is_untouched(page)
    toasts.assert_none()
    assert "sent on nap A" in _bodies(app, fam, a)


@pytest.mark.parametrize(
    ("who", "lang"), [("parent", "en"), ("parent", "he"), ("consultant", "en")]
)
def test_a_late_failed_comment_is_told_in_a_toast(app: App, who: str, lang: str) -> None:
    """A's Send fails late (no network): B's sheet is untouched, and a toast inside it says
    A's comment wasn't sent; it fits a 360 px screen."""
    fam, a, b = _two_naps(app)
    page = _open_log(app, fam, who)
    if lang == "he":
        page.evaluate("() => localStorage.setItem('lang', 'he')")
        page.reload()
        page.wait_for_selector("#view-loading", state="hidden")
        page.click("#log-btn")
    held = _send_on_a_then_open_b(page, fam, a, b)
    held.fail(None)
    held.wait_handled()
    _b_is_untouched(page)
    words = he("comments.notSent") if lang == "he" else en("comments.notSent")
    expect(page.locator("#sleep-dialog #toast")).to_have_text(words)
    assert_fits(page, "#toast", f"{who} {lang}")


def test_a_late_404_says_the_sleep_is_gone(app: App) -> None:
    fam, a, b = _two_naps(app)
    page = _open_log(app, fam)
    held = _send_on_a_then_open_b(page, fam, a, b)
    held.fail(404)
    held.wait_handled()
    _b_is_untouched(page)
    expect(page.locator("#sleep-dialog")).to_be_visible()  # B's sheet is not closed for A
    expect(page.locator("#toast")).to_have_text(en("comments.sleepGone"))


def test_a_failed_comment_after_its_sheet_closed_is_told(app: App) -> None:
    """No sheet open when A's Send fails: the toast shows on the log."""
    fam, a, _ = _two_naps(app)
    page = _open_log(app, fam)
    _open_sleep(page, a)
    held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
    page.fill(BOX, "sent on nap A")
    page.click(SEND)
    held.wait_held()
    _close_sheet(page, "#sleep-dialog")
    held.fail(None)
    held.wait_handled()
    expect(page.locator("#toast")).to_have_text(en("comments.notSent"))
    expect(page.locator(ERROR)).to_be_empty()


def test_the_unsent_text_is_back_when_its_sleep_is_opened_again(app: App) -> None:
    """After a late failure, nap A's box has the unsent text again (and nap B's doesn't); it is
    kept in the page only, never in the phone's storage."""
    fam, a, b = _two_naps(app)
    page = _open_log(app, fam)
    held = _send_on_a_then_open_b(page, fam, a, b)
    held.fail(None)
    held.wait_handled()
    stored = page.evaluate("() => JSON.stringify({ ...localStorage, ...sessionStorage })")
    assert "sent on nap A" not in stored
    _close_sheet(page, "#sleep-dialog")
    _open_sleep(page, a)
    expect(page.locator(BOX)).to_have_value("sent on nap A")
    expect(page.locator(SEND)).to_be_enabled()
    _close_sheet(page, "#sleep-dialog")
    _open_sleep(page, b)
    expect(page.locator(BOX)).to_have_value("")


def test_two_sends_in_flight_keep_their_own_send_button(app: App) -> None:
    """A's Send and then B's are both out; A's answer does not enable B's Send while B's
    request is still out. B's own answer then does, as usual."""
    fam, a, b = _two_naps(app)
    page = _open_log(app, fam)
    held = _send_on_a_then_open_b(page, fam, a, b)
    page.click(SEND)
    held.wait_held(2)
    expect(page.locator(SEND)).to_be_disabled()
    held.release_first()  # A's answer arrives first
    held.wait_handled(count=1)
    expect(page.locator(SEND)).to_be_disabled()
    held.release()
    held.wait_handled()
    expect(page.locator(SEND)).to_be_enabled()
    expect(page.locator(BOX)).to_have_value("")  # B's own Send went through, as usual
    expect(page.locator("#sleep-comments")).to_contain_text("typing on nap B")


def test_a_failed_comment_in_its_own_open_sheet_is_unchanged(app: App) -> None:
    """The sheet still open on A: the error line as before, the text kept, no toast."""
    fam, a, _ = _two_naps(app)
    page = _open_log(app, fam)
    _open_sleep(page, a)
    held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
    page.fill(BOX, "sent on nap A")
    page.click(SEND)
    held.wait_held()
    toasts = ToastRecorder(page)
    held.fail(None)
    held.wait_handled()
    expect(page.locator(ERROR)).not_to_be_empty()
    expect(page.locator(BOX)).to_have_value("sent on nap A")
    expect(page.locator(SEND)).to_be_enabled()
    toasts.assert_none()


def test_a_late_note_leaves_the_other_babys_notes_alone(app: App) -> None:
    """Notes of two babies: Alpha's note fails late while Beta's Notes is open."""
    alpha, beta = _alpha_and_beta(app)
    page = app.open(alpha.parent, baby_id=alpha.baby_id)
    expect(page.locator("#today-baby")).to_have_text("Synthetic Alpha")
    page.click("#today-notes")
    expect(page.locator("#notes-thread")).to_contain_text("Alpha's note")
    held = HeldRequests(page, f"**/babies/{alpha.baby_id}/comments")
    page.fill("#notes-form [name=body]", "a note for Alpha")
    page.click("#notes-form button[type=submit]")
    held.wait_held()
    _close_sheet(page, "#notes-dialog")
    page.click("#tab-more")
    page.locator(f'#baby-list [data-id="{beta.baby_id}"]').click()
    expect(page.locator("#today-baby")).to_have_text("Synthetic Beta")
    page.click("#today-notes")
    expect(page.locator("#notes-thread")).to_contain_text("Beta's note")
    expect(page.locator("#notes-form button[type=submit]")).to_be_enabled()
    page.fill("#notes-form [name=body]", "typing for Beta")
    held.fail(None)
    held.wait_handled()
    expect(page.locator("#notes-form [name=body]")).to_have_value("typing for Beta")
    expect(page.locator("#notes-error")).to_be_empty()
    expect(page.locator("#notes-form button[type=submit]")).to_be_enabled()
    expect(page.locator("#notes-dialog #toast")).to_have_text(en("comments.notSent"))


@pytest.mark.parametrize("fails", ["before log out", "after log out"])
def test_unsent_text_is_not_shown_to_the_next_person(app: App, fails: str) -> None:
    """QA's steps (#525): a shared phone. Parent 1's Send fails (before or after Log out); parent
    2 then logs in on the same page and opens the same nap: an empty box, and no toast about
    parent 1's comment, not even on the log-in screen."""
    fam, a, _ = _two_naps(app)
    other = app.auth.add(new_person("parent"))
    app.join(fam, other, "parent")
    page = _open_log(app, fam)
    _open_sleep(page, a)
    held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
    page.fill(BOX, "typed by parent one")
    page.click(SEND)
    held.wait_held()
    _close_sheet(page, "#sleep-dialog")
    if fails == "before log out":
        held.fail(None)
        held.wait_handled()
    page.click("#tab-more")
    page.click("#more-account")
    page.click("#logout-btn")
    expect(page.locator("#login-form")).to_be_visible()
    if fails == "after log out":
        toasts = ToastRecorder(page)
        held.fail(None)
        held.wait_handled()
        toasts.assert_none()  # not on the log-in screen
    page.fill("#login-form input[name=email]", other.email)
    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")
    page.click("#log-btn")
    _open_sleep(page, a)
    expect(page.locator(BOX)).to_have_value("")
    expect(page.locator(SEND)).to_be_enabled()


def test_a_late_success_keeps_new_text_typed_in_its_own_sheet(app: App) -> None:
    """QA's note on #525: nap A reopened while its Send is out, and new text typed there. The
    first Send then succeeds: the new text stays (it was not sent)."""
    fam, a, _ = _two_naps(app)
    page = _open_log(app, fam)
    _open_sleep(page, a)
    held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
    page.fill(BOX, "sent on nap A")
    page.click(SEND)
    held.wait_held()
    _close_sheet(page, "#sleep-dialog")
    _open_sleep(page, a)
    page.fill(BOX, "a second thought")
    held.release()
    held.wait_handled()
    expect(page.locator(BOX)).to_have_value("a second thought")
    expect(page.locator("#sleep-comments")).to_contain_text("sent on nap A")


def test_unsent_text_is_dropped_on_a_forced_sign_out(app: App) -> None:
    """Security review on #525: Supabase ends the session (not Log out) while a Send is out.
    The late failure shows no toast and keeps no text: the next parent on the same page opens
    the same nap and finds an empty box."""
    fam, a, _ = _two_naps(app)
    other = app.auth.add(new_person("parent"))
    app.join(fam, other, "parent")
    page = _open_log(app, fam)
    _open_sleep(page, a)
    held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
    page.fill(BOX, "typed by parent one")
    page.click(SEND)
    held.wait_held()
    _close_sheet(page, "#sleep-dialog")
    toasts = ToastRecorder(page)
    page.evaluate("window.__e2eForceSignOut()")  # Supabase refused the session
    expect(page.locator("#login-form")).to_be_visible()
    held.fail(None)
    held.wait_handled()
    toasts.assert_none()
    page.fill("#login-form input[name=email]", other.email)
    page.fill("#login-form input[name=password]", PASSWORD)
    page.click("#login-form button[type=submit]")
    page.click("#log-btn")
    _open_sleep(page, a)
    expect(page.locator(BOX)).to_have_value("")
    expect(page.locator(SEND)).to_be_enabled()


@pytest.mark.parametrize("sheet", ["still open", "reopened"])
def test_enter_during_a_slow_send_posts_once(app: App, sheet: str) -> None:
    """Review on #525: Enter submits the form even while Send is disabled. While a thread's
    Send is out (its sheet still open, or closed and reopened on the same nap), Enter sends
    nothing more: the comment is posted once."""
    fam, a, _ = _two_naps(app)
    page = _open_log(app, fam)
    _open_sleep(page, a)
    held = HeldRequests(page, f"**/babies/{fam.baby_id}/comments")
    page.fill(BOX, "sent on nap A")
    page.click(SEND)
    held.wait_held()
    if sheet == "reopened":
        _close_sheet(page, "#sleep-dialog")
        _open_sleep(page, a)
        page.fill(BOX, "sent on nap A")
    page.locator(BOX).press("Enter")
    # Nothing to wait for when nothing is sent: give a second request time to show up.
    page.wait_for_timeout(300)
    assert len(held.routes) == 1
    held.release()
    held.wait_handled()
    assert _bodies(app, fam, a).count("sent on nap A") == 1
