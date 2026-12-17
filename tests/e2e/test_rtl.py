"""Hebrew and right-to-left (#44): typed text keeps its own direction on the Hebrew screens.

In Hebrew the page is ``dir="rtl"``. Text that people type (chat messages, notes, comments,
names) can be English, Hebrew or both. Without its own direction, an English message in a
right-to-left box shows its punctuation on the wrong side ("?How did she sleep last night"),
and a name such as "Noa (2nd)" inside a Hebrew sentence loses its closing bracket to the
other end of the line. The fixes:

* a block of typed text (chat bubble text, a comment, a text box) gets ``dir="auto"``: the
  browser picks its direction from its first letter;
* typed text inside a translated sentence (a baby's name in a title, a note in a log row) is
  wrapped by ``isolate()`` in i18n.js, so it can't mix with the sentence around it.

The chat answers come from an LLM the test server doesn't have, so the chat's history is
played by the test (``page.route``); only the screen is tested here.
"""

import json
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from playwright.sync_api import Locator, Page, Route, expect

from tests.e2e.harness import App, Person, days_ago_at, he, isolated, new_person, show_log_sleep

ENGLISH_QUESTION = "How did she sleep last night?"
HEBREW_QUESTION = "כמה שינה היא צריכה בגיל 7 חודשים?"
ENGLISH_NOTE = "Fussy before the nap, 20 min."
ENGLISH_COMMENT = "Try the white noise again tonight."
HEBREW_COMMENT = "ניסינו, עבד יופי :)"


def _direction(locator: Locator) -> str:
    """The direction the browser lays ``locator`` out in: "ltr" or "rtl" (``dir="auto"``
    resolved from the text)."""
    direction: str = locator.evaluate("el => getComputedStyle(el).direction")
    return direction


def _chat_history() -> list[dict[str, Any]]:
    """A synthetic conversation: an English and a Hebrew question, each with an answer."""
    rows = [
        ("user", ENGLISH_QUESTION),
        ("assistant", "Last night she slept 10 hours 5 minutes."),
        ("user", HEBREW_QUESTION),
        ("assistant", "At 7 months, most babies sleep 12-15 hours a day."),
    ]
    return [
        {"id": str(n), "role": role, "content": text, "kind": None}
        for n, (role, text) in enumerate(rows, 1)
    ]


def _play_chat(page: Page) -> None:
    """Answer the chat's calls: the history above, and a refusal (422) for a new question,
    so the question stays on screen marked "not sent"."""

    def handle(route: Route) -> None:
        if route.request.method == "GET":
            route.fulfill(
                status=200, content_type="application/json", body=json.dumps(_chat_history())
            )
        else:
            route.fulfill(
                status=422, content_type="application/json", body=json.dumps({"detail": "refused"})
            )

    page.route(re.compile(r".*/api/babies/[^/]+/chat$"), handle)


def test_chat_bubbles_keep_their_own_direction_in_hebrew(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent, lang="he")
    _play_chat(page)
    page.click("#chat-btn")

    english = page.locator(".chat-msg.user", has_text=ENGLISH_QUESTION).locator(".chat-text")
    hebrew = page.locator(".chat-msg.user", has_text=HEBREW_QUESTION).locator(".chat-text")
    answer = page.locator(".chat-msg.assistant").first.locator(".chat-text")
    expect(english).to_have_attribute("dir", "auto")
    assert _direction(english) == "ltr"  # "?" at the end of the English question
    assert _direction(answer) == "ltr"
    assert _direction(hebrew) == "rtl"
    # The bubble itself follows the page: its side of the screen and its rounded corner.
    assert _direction(page.locator(".chat-msg.user").first) == "rtl"

    # The text box: an English question is typed left to right.
    box = page.locator("#chat-form textarea")
    expect(box).to_have_attribute("dir", "auto")
    # Empty, it shows its Hebrew hint right to left, like the page.
    assert _direction(box) == "rtl"
    box.fill("Why does she wake so early?")
    assert _direction(box) == "ltr"

    # A question that wasn't sent: the English text stays left to right, the Hebrew
    # "not sent · try again" under it right to left.
    page.click("#chat-form button[type=submit]")
    failed = page.locator(".chat-msg.failed")
    expect(failed).to_be_visible()
    assert _direction(failed.locator(".chat-text")) == "ltr"
    assert _direction(failed.locator(".chat-failed")) == "rtl"


def test_notes_and_comments_keep_their_own_direction_in_hebrew(app: App) -> None:
    family = app.new_family()
    day = days_ago_at(3, 0)
    start, end = day.replace(hour=13), day.replace(hour=14, minute=30)
    body = {"start_at": start.isoformat(), "end_at": end.isoformat(), "notes": ENGLISH_NOTE}
    sleep = family.api.post(f"/api/babies/{family.baby_id}/sleep", json=body)
    for text in (ENGLISH_COMMENT, HEBREW_COMMENT):
        comment = {"body": text, "sleep_session_id": sleep["id"]}
        family.api.post(f"/api/babies/{family.baby_id}/comments", json=comment)
    family.api.post(f"/api/babies/{family.baby_id}/comments", json={"body": ENGLISH_COMMENT})

    page = app.open(family.parent, lang="he")
    page.click("#log-btn")
    show_log_sleep(page, sleep["id"])  # three days back: tap its day (#312)
    entry = page.locator(f'.entry[data-id="{sleep["id"]}"]')
    # In the row's Hebrew line ("added by hand · <note>") the note keeps its full stop at its end.
    expect(entry.locator(".meta")).to_contain_text(isolated(ENGLISH_NOTE))

    entry.click()
    expect(page.locator("#sleep-sub")).to_contain_text(isolated(ENGLISH_NOTE))
    thread = page.locator("#sleep-comments")
    english = thread.locator(".bubble p", has_text=ENGLISH_COMMENT)
    expect(english).to_have_attribute("dir", "auto")
    assert _direction(english) == "ltr"
    assert _direction(thread.locator(".bubble p", has_text=HEBREW_COMMENT)) == "rtl"
    reply = page.locator("#sleep-comment-form textarea")
    reply.fill("Thanks!")
    assert _direction(reply) == "ltr"
    page.click("#sleep-close")

    # The general notes between the parents and the consultant.
    page.click("#notes-btn")
    note = page.locator("#notes-thread .bubble p", has_text=ENGLISH_COMMENT)
    expect(note).to_have_attribute("dir", "auto")
    assert _direction(note) == "ltr"
    expect(page.locator("#notes-form textarea")).to_have_attribute("dir", "auto")


def test_note_box_of_a_sleep_follows_what_is_typed(app: App) -> None:
    family = app.new_family()
    page = app.open(family.parent, lang="he")
    page.click("#manual-btn")
    notes = page.locator("#manual-form textarea[name=notes]")
    expect(notes).to_have_attribute("dir", "auto")
    assert _direction(notes) == "rtl"  # empty: its hint ("optional") follows the page
    notes.fill("Woke up twice")
    assert _direction(notes) == "ltr"
    notes.fill("התעוררה פעמיים")
    assert _direction(notes) == "rtl"


# The characters of ``text`` inside ``el`` (one line of text), in the order they appear on
# screen from left to right: what a reader of a left-to-right name sees.
SHOWN_ORDER_JS = """([el, text]) => {
  const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let node;
  while ((node = walk.nextNode()) && !node.data.includes(text));
  const start = node.data.indexOf(text);
  return [...text].map((c, i) => {
    const r = document.createRange();
    r.setStart(node, start + i);
    r.setEnd(node, start + i + 1);
    return [r.getBoundingClientRect().left, c];
  }).sort((a, b) => a[0] - b[0]).map((x) => x[1]).join("");
}"""


def _shown_order(locator: Locator, text: str) -> str:
    """``text`` as it reads on screen inside ``locator``, left to right (one line only)."""
    shown: str = locator.evaluate(f"(el, text) => ({SHOWN_ORDER_JS})([el, text])", text)
    return shown


def test_a_babys_name_in_a_hebrew_sentence_stays_whole(app: App) -> None:
    """ "Noa ❤" at the end of "המשפחה של {baby}" showed as "❤ Noa" before isolate()."""
    name = "Noa ❤"
    family = app.new_family(name)
    page = app.open(family.parent, lang="he")
    page.click("#tab-more")
    page.click("#family-btn")
    title = page.locator("#family-title")
    expect(title).to_have_text(he("family.titleOf", baby=isolated(name)))
    assert _shown_order(title, name) == name


def test_a_digits_first_email_on_the_sign_up_screen_stays_whole(app: App) -> None:
    """Signing up again with an address that already has an account shows "if <email> is
    already registered, log in instead". Digits take the side of the Hebrew around them,
    so before isolate() "0501234567@example.com" read "example.com@0501234567"."""
    email = "0501234567@example.com"
    app.auth.add(Person(email, "Existing parent"))
    page = app.open(lang="he")
    page.click("#tab-signup")
    page.fill("#signup-form input[name=display_name]", "Noa's mum")
    page.fill("#signup-form input[name=email]", email)
    page.fill("#signup-form input[name=password]", "a-long-password-123")
    page.click("#signup-form button[type=submit]")

    text = page.locator("#check-email-text")
    expect(page.locator("#check-email-title")).to_have_text(he("email.existingTitle"))
    expect(text).to_contain_text(isolated(email))
    assert _shown_order(text.locator("strong"), email) == email


# The left and right edges of the text inside an element (not of its box, which is as wide
# as the card): where a reader sees the words.
TEXT_EDGES_JS = """el => {
  const r = document.createRange();
  r.selectNodeContents(el);
  const box = r.getBoundingClientRect();
  return [box.left, box.right];
}"""


def test_an_english_family_name_keeps_the_hebrew_lists_alignment(app: App) -> None:
    """In the consultant's "My families" in Hebrew, an English name sits on the right edge,
    like the "access until" line under it (with dir="auto" it moved to the left edge)."""
    name = "Mia!"
    family = app.new_family(name)
    consultant = app.auth.add(new_person("consultant", "consultant"))
    until = (datetime.now(UTC) + timedelta(days=30)).isoformat()
    app.join(family, consultant, "consultant", until)

    page = app.open(consultant, lang="he")
    row = page.locator(f'.client[data-id="{family.baby_id}"]')
    expect(row).to_be_visible()
    name_left, name_right = row.locator(".name").evaluate(TEXT_EDGES_JS)
    sub_left, sub_right = row.locator(".sub").evaluate(TEXT_EDGES_JS)
    assert abs(name_right - sub_right) < 2, (name_left, name_right, sub_left, sub_right)
    # The name itself still reads in its own order, "!" at its end.
    assert _shown_order(row.locator(".name"), name) == name
