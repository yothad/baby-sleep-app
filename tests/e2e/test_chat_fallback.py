"""A "can't answer" reply from the chatbot is shown in the app's language, with Try again (#294).

When the assistant can't answer, the server still answers 200, with one of two canned English
texts and ``kind == "fallback"`` (``chat/pipeline.py``: the LLM call failed, or its numbers
didn't match the log twice). The API gives the screen only ``kind``, so the chat screen shows
its own words for any ``fallback`` answer, which fit both cases (Yotam, option A on #294), and
a Try again button on the newest question only. Try again sends the question as a new one (a
new request id): the failed turn is saved, so its own id would only bring the same reply back
(#71). Older "can't answer" turns stay in the history, in the same words, without a button.

The server is played by the test (``page.route``): no LLM. Synthetic family only.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, assert_fits

LOCALES = Path(__file__).parents[2] / "src" / "baby_sleep" / "static" / "locales"
# The server's canned texts (chat/pipeline.py FALLBACK_ERROR / FALLBACK_UNVERIFIED): the screen
# must never show them, in either language.
UNAVAILABLE = (
    "Sorry, I can't answer right now (the assistant is unavailable). Please try again in a "
    "few minutes."
)
UNVERIFIED = (
    "I couldn't give an answer that matches your baby's logged data, so I'd rather not "
    "guess. You can see the exact times in the log, or try asking in a different way."
)
QUESTION = "What time is bedtime usually?"
ANSWER = "Bedtime has been around 19:30 on most nights this week."
CHAT_PATH = re.compile(r".*/api/babies/[^/]+/chat$")


def _strings(lang: str) -> dict[str, str]:
    strings: dict[str, str] = json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))
    return strings


def _message(n: int, role: str, content: str, kind: str | None) -> dict[str, Any]:
    return {
        "id": f"00000000-0000-0000-0000-{n:012d}",
        "role": role,
        "content": content,
        "kind": kind,
        "created_at": "2026-12-25T08:00:00Z",
    }


class FakeChat:
    """The chat API for one page: ``GET`` returns the saved messages; each ``POST`` saves the
    question and the next reply of ``replies`` (a canned text and its kind), like the server
    does (a "can't answer" reply is saved too), and records the request body."""

    def __init__(self, history: list[dict[str, Any]], replies: list[tuple[str, str]]) -> None:
        self.saved = list(history)
        self.replies = list(replies)
        self.posts: list[dict[str, Any]] = []

    def handle(self, route: Route) -> None:
        if route.request.method == "GET":
            route.fulfill(status=200, content_type="application/json", body=json.dumps(self.saved))
            return
        body = route.request.post_data_json
        assert body is not None, "the app sent a POST with no JSON body"
        self.posts.append(body)
        content, kind = self.replies.pop(0)
        question = _message(len(self.saved) + 1, "user", body["message"], "answer")
        answer = _message(len(self.saved) + 2, "assistant", content, kind)
        self.saved += [question, answer]
        turn = {"question": question, "answer": answer}
        route.fulfill(status=200, content_type="application/json", body=json.dumps(turn))


def _open_chat(app: App, lang: str, fake: FakeChat) -> Page:
    family = app.new_family()
    page = app.open(family.parent, width=360, lang=lang)
    page.route(CHAT_PATH, fake.handle)
    page.click("#chat-btn")
    expect(page.locator("#chat-form button[type=submit]")).to_be_enabled()
    return page


@pytest.mark.parametrize("lang", ["en", "he"])
def test_a_cant_answer_reply_is_translated_and_try_again_asks_once_more(
    app: App, lang: str
) -> None:
    words = _strings(lang)
    fake = FakeChat([], [(UNAVAILABLE, "fallback"), (ANSWER, "answer")])
    page = _open_chat(app, lang, fake)

    page.fill("#chat-form textarea", QUESTION)
    page.click("#chat-form button[type=submit]")

    # The reply is the app's own words, in the app's language, never the server's English.
    reply = page.locator(".chat-msg.assistant").last
    expect(reply).to_have_text(words["chat.fallback"])
    expect(page.locator("#view-chat")).not_to_contain_text("assistant is unavailable")
    # Try again under the question, which keeps its text (nothing to retype); no "Not sent":
    # the question was sent and answered.
    question = page.locator(".chat-msg.user").last
    retry = question.locator(".chat-retry")
    expect(retry).to_have_text(words["chat.retry"])
    expect(question).not_to_contain_text(words["chat.notSent"])
    expect(page.locator(".chat-msg.failed")).to_have_count(0)
    assert_fits(page, retry, "Try again")
    assert_fits(page, reply, "can't answer reply")
    # The text box is left empty; the error line says nothing (it was not an error to send).
    expect(page.locator("#chat-form textarea")).to_have_value("")
    expect(page.locator("#chat-error")).to_have_text("")

    retry.click()

    expect(page.locator(".chat-msg.assistant")).to_have_count(2)
    expect(page.locator(".chat-msg.assistant").last).to_have_text(ANSWER)
    # Asked again as a new question: same text, a new request id (the old id would only bring
    # the saved "can't answer" back, #71).
    assert [p["message"] for p in fake.posts] == [QUESTION, QUESTION]
    ids = [p.get("request_id") for p in fake.posts]
    assert ids[0] and ids[1] and ids[0] != ids[1], ids
    # The old turn stays, in the app's words, and no question has a button any more.
    expect(page.locator(".chat-msg.assistant").first).to_have_text(words["chat.fallback"])
    expect(page.locator(".chat-retry")).to_have_count(0)
    expect(page.locator(".chat-msg.user")).to_have_count(2)
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    assert not app.page_errors, app.page_errors


@pytest.mark.parametrize("lang", ["en", "he"])
def test_saved_cant_answer_replies_are_translated_and_only_the_newest_has_try_again(
    app: App, lang: str
) -> None:
    words = _strings(lang)
    history = [
        _message(1, "user", "Why does she wake so early?", "answer"),
        _message(2, "assistant", UNVERIFIED, "fallback"),
        _message(3, "user", QUESTION, "answer"),
        _message(4, "assistant", UNAVAILABLE, "fallback"),
    ]
    fake = FakeChat(history, [(UNVERIFIED, "fallback")])
    page = _open_chat(app, lang, fake)

    # Both kinds of canned reply read the same, in the app's language.
    replies = page.locator(".chat-msg.assistant")
    expect(replies).to_have_text([words["chat.fallback"], words["chat.fallback"]])
    # Only the newest question offers Try again.
    expect(page.locator(".chat-retry")).to_have_count(1)
    expect(page.locator(".chat-msg.user").last.locator(".chat-retry")).to_be_visible()

    # A new question that can't be answered either: the button moves to it.
    page.fill("#chat-form textarea", "How long should naps be?")
    page.click("#chat-form button[type=submit]")
    expect(replies).to_have_count(3)
    expect(replies.last).to_have_text(words["chat.fallback"])
    expect(page.locator(".chat-retry")).to_have_count(1)
    expect(page.locator(".chat-msg.user").last.locator(".chat-retry")).to_be_visible()
    assert not app.page_errors, app.page_errors


def test_no_try_again_once_the_newest_question_was_answered(app: App) -> None:
    history = [
        _message(1, "user", QUESTION, "answer"),
        _message(2, "assistant", UNAVAILABLE, "fallback"),
        _message(3, "user", "And naps?", "answer"),
        _message(4, "assistant", ANSWER, "answer"),
    ]
    page = _open_chat(app, "en", FakeChat(history, []))
    expect(page.locator(".chat-msg.assistant")).to_have_count(2)
    expect(page.locator(".chat-msg.assistant").last).to_have_text(ANSWER)
    expect(page.locator(".chat-retry")).to_have_count(0)
    assert not app.page_errors, app.page_errors


def test_a_new_question_that_is_not_sent_takes_the_button(app: App) -> None:
    """After a "can't answer" reply, a new question that fails to send gets its own "Not sent ·
    Try again"; the older question's Try again goes, so only one button is on screen."""
    history = [
        _message(1, "user", QUESTION, "answer"),
        _message(2, "assistant", UNAVAILABLE, "fallback"),
    ]
    fake = FakeChat(history, [])
    page = _open_chat(app, "en", fake)
    expect(page.locator(".chat-retry")).to_have_count(1)

    def refuse(route: Route) -> None:
        if route.request.method == "GET":
            fake.handle(route)
        else:
            route.fulfill(status=422, content_type="application/json", body='{"detail": "no"}')

    page.unroute(CHAT_PATH)
    page.route(CHAT_PATH, refuse)
    page.fill("#chat-form textarea", "And naps?")
    page.click("#chat-form button[type=submit]")
    expect(page.locator(".chat-msg.failed")).to_have_count(1)
    expect(page.locator(".chat-retry")).to_have_count(1)
    expect(page.locator(".chat-msg.failed .chat-retry")).to_be_visible()
    assert not app.page_errors, app.page_errors


@pytest.mark.parametrize("lang", ["en", "he"])
def test_try_again_keeps_the_words_typed_in_the_box(app: App, lang: str) -> None:
    """Try again sends its own question and leaves a half-typed new one in the box (#482)."""
    history = [
        _message(1, "user", QUESTION, "answer"),
        _message(2, "assistant", UNAVAILABLE, "fallback"),
    ]
    fake = FakeChat(history, [(ANSWER, "answer")])
    page = _open_chat(app, lang, fake)
    typed = "ואם היא מתעוררת" if lang == "he" else "And if she wakes at"
    page.fill("#chat-form textarea", typed)

    page.locator(".chat-retry").click()

    expect(page.locator(".chat-msg.assistant").last).to_have_text(ANSWER)
    assert [p["message"] for p in fake.posts] == [QUESTION]
    expect(page.locator("#chat-form textarea")).to_have_value(typed)
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    assert not app.page_errors, app.page_errors
