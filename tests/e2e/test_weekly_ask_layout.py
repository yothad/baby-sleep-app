"""The weekly summary and Ask at 320 and 360 px, English and Hebrew (#316, slice 9 of PRD 0002).

Nothing is wider than the phone, every cell of the table and every button lies on the
screen, and every control is at least 44 px tall. On Ask, the round Send button stays fully
on the screen and above the tab bar with a long question and a long answer on the page, and
after typing a 300-character question: the round buttons of this redesign overflowed at
320 px twice, which ``scrollWidth`` alone didn't show (a control can be cut off at the edge
of an ``overflow: hidden`` box). The chat's answers are played by the test (``page.route``):
no LLM. Synthetic family only.
"""

import json
import re
from typing import Any

import pytest
from playwright.sync_api import Page, Route, expect

from tests.e2e.harness import App, assert_fits

CONSULTANT = "qa.consultant@example.com"
MIN_TAP = 44
LONG_QUESTION = (
    "Why does she wake up so early every morning even though bedtime has stayed the same "
    "for two weeks and the room is dark? Supercalifragilisticexpialidociouslylongword"
)
LONG_ANSWER = (
    "Wake-up moved about 30 minutes later than last week, and night sleep is up 48 minutes. "
    "Bedtime stayed around 19:37, so the extra sleep is at the morning end.\n\n"
    "A later wake-up often shifts the first nap. If mornings feel off, try moving the first "
    "nap later by the same amount. https://example.com/a/very/long/link/without/any/spaces/at/all"
)

# Boxes of the visible elements matching a selector: [what, left, right, top, bottom, height].
BOXES_JS = """(sel) => [...document.querySelectorAll(sel)]
  .filter((el) => el.checkVisibility())
  .map((el) => {
    const b = el.getBoundingClientRect();
    const who = el.tagName + "#" + el.id + "." + el.className;
    return [who, b.left, b.right, b.top, b.bottom, b.height];
  })"""

# Values of the table split over lines: [row, the value's text, its lines]. A value is one
# part of a cell between " · " separators; each part is measured with a Range over its words.
BROKEN_VALUES_JS = """() => {
  const out = [];
  for (const td of document.querySelectorAll("#weekly-rows td")) {
    const text = td.textContent;
    const walker = document.createTreeWalker(td, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const node of nodes) {
      let at = 0;
      for (const part of node.data.split(" · ")) {
        const r = document.createRange();
        r.setStart(node, at);
        r.setEnd(node, at + part.length);
        at += part.length + 3;
        const tops = new Set([...r.getClientRects()].map((b) => Math.round(b.top)));
        if (part.trim() && tops.size > 1) {
          out.push([td.parentElement.dataset.row, part, tops.size, text]);
        }
      }
    }
  }
  return out;
}"""

# How many lines an element's text takes.
LINES_JS = """(sel) => {
  const el = document.querySelector(sel);
  const r = document.createRange();
  r.selectNodeContents(el);
  return new Set([...r.getClientRects()].map((b) => Math.round(b.top))).size;
}"""

# A share sheet, so "Share" shows too (headless Chromium has none) and is measured.
FAKE_SHARE = "navigator.share = () => Promise.resolve();"


def _boxes(page: Page, selector: str) -> list[list[Any]]:
    boxes: list[list[Any]] = page.evaluate(BOXES_JS, selector)
    return boxes


def _inside(page: Page, selector: str, width: int) -> None:
    """Every visible element of ``selector`` lies fully inside the ``width`` px screen and its
    screen's box, its text not cut (the shared ``assert_fits``, #318)."""
    assert page.viewport_size and page.viewport_size["width"] == width
    items = [el for el in page.locator(selector).all() if el.is_visible()]
    assert items, selector
    for el in items:
        assert_fits(page, el, selector)


def _no_sideways_scroll(page: Page, width: int) -> None:
    assert page.evaluate("document.documentElement.scrollWidth") <= width


# Messages whose text runs out of their own box (a long link or word): [class, content width,
# box width]. In Hebrew the overflow goes off the left edge, which scrollWidth doesn't count.
SPILLING_JS = """() => [...document.querySelectorAll(".chat-msg, .chat-text")]
  .filter((el) => el.scrollWidth > el.clientWidth + 1)
  .map((el) => [el.className, el.scrollWidth, el.clientWidth])"""


def _finger_sized(page: Page, view: str) -> None:
    """Every button and button-like link on the screen is at least 44 px tall. "Try again"
    inside a chat message's "Not sent" line is a link in a sentence (PRD 0002)."""
    controls = f"#{view} :is(button, a.btn-primary, a.btn-ghost), #tabbar button"
    short = [
        b for b in _boxes(page, controls) if b[5] < MIN_TAP - 0.01 and "chat-retry" not in b[0]
    ]
    assert short == [], short


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_weekly_summary_fits(app: App, qa_seed: dict[str, Any], width: int, lang: str) -> None:
    page = app.open(app.auth.people[CONSULTANT], width=width, lang=lang)
    page.add_init_script(FAKE_SHARE)
    page.reload()
    page.wait_for_selector("#view-loading", state="hidden")
    page.locator(f'.client[data-id="{qa_seed["babies"]["full"]}"]').click()
    page.click("#tab-more")
    page.click("#weekly-btn")
    expect(page.locator("#weekly")).to_be_visible()
    expect(page.locator("#weekly-rows tr")).to_have_count(7)
    expect(page.locator("#weekly-share")).to_be_visible()

    _no_sideways_scroll(page, width)
    _inside(page, "#weekly-rows th, #weekly-rows td", width)
    # Each value stays on one line ("3h 23m", never "3h" over "23m"; QA on #347, Hebrew at
    # 320 px); a value with two parts ("3 · 3h 23m") may wrap only at the "·".
    broken = page.evaluate(BROKEN_VALUES_JS)
    assert broken == [], broken
    spilling = page.evaluate(
        """() => [...document.querySelectorAll("#weekly-rows td")]
          .filter((td) => td.scrollWidth > td.clientWidth + 1).map((td) => td.textContent)"""
    )
    assert spilling == [], spilling
    # "Print or save as PDF" takes at most two lines.
    print_lines = page.evaluate(LINES_JS, "#weekly-print span")
    assert print_lines <= 2, print_lines
    _inside(page, "#weekly-actions a, #weekly-actions button", width)
    _inside(page, "#weekly-back", width)
    # The back arrow points to the start side: left in English, right in Hebrew (mirrored).
    transform = page.eval_on_selector("#weekly-back svg", "el => getComputedStyle(el).transform")
    want = "matrix(-1, 0, 0, 1, 0, 0)" if lang == "he" else "none"
    assert transform == want, transform
    _finger_sized(page, "view-summary")
    assert not app.page_errors, app.page_errors


def _play_chat(page: Page) -> None:
    """The chat's history: one long question and one long answer. A new question is refused
    (422), so it stays on the page marked "Not sent", with the error line in the footer."""
    history = [
        {"id": "1", "role": "user", "content": LONG_QUESTION, "kind": None},
        {"id": "2", "role": "assistant", "content": LONG_ANSWER, "kind": None},
    ]

    def handle(route: Route) -> None:
        if route.request.method == "GET":
            body = json.dumps(history)
            route.fulfill(status=200, content_type="application/json", body=body)
        else:
            body = json.dumps({"detail": "refused"})
            route.fulfill(status=422, content_type="application/json", body=body)

    page.route(re.compile(r".*/api/babies/[^/]+/chat$"), handle)


def _newest_above_the_send_box(page: Page) -> None:
    """The newest message ends above the sticky send box, not behind it (#70)."""
    page.wait_for_function(
        "() => Math.abs(innerHeight + scrollY - document.documentElement.scrollHeight) < 2"
    )
    last = page.locator(".chat-msg").last.bounding_box()
    footer = page.locator(".chat-footer").bounding_box()
    assert last and footer and last["y"] + last["height"] <= footer["y"] + 0.5, (last, footer)


def _send_row_fits(page: Page, width: int) -> None:
    """Send fully on the screen and above the tab bar; the text box keeps a usable width."""
    send = page.locator("#chat-form button[type=submit]").bounding_box()
    box = page.locator("#chat-form textarea").bounding_box()
    bar = page.locator("#tabbar").bounding_box()
    assert send and box and bar
    assert send["x"] >= -0.5 and send["x"] + send["width"] <= width + 0.5, send
    assert send["y"] + send["height"] <= bar["y"] + 0.5, (send, bar)
    assert send["height"] >= MIN_TAP and send["width"] >= MIN_TAP, send
    assert box["width"] >= 120, box
    assert box["x"] >= -0.5 and box["x"] + box["width"] <= width + 0.5, box


@pytest.mark.parametrize("lang", ["en", "he"])
@pytest.mark.parametrize("width", [320, 360])
def test_ask_fits_with_a_long_question(app: App, width: int, lang: str) -> None:
    family = app.new_family()
    page = app.open(family.parent, width=width, lang=lang)
    _play_chat(page)
    page.click("#chat-btn")
    expect(page.locator(".chat-msg.assistant")).to_have_count(1)
    expect(page.locator("#chat-form button[type=submit]")).to_be_enabled()

    _no_sideways_scroll(page, width)
    _inside(page, ".chat-msg", width)
    assert page.evaluate(SPILLING_JS) == []
    _newest_above_the_send_box(page)
    _send_row_fits(page, width)
    _finger_sized(page, "view-chat")

    # A 300-character question in the box: Send stays where it was, on the screen.
    page.fill("#chat-form textarea", ("Why does she wake so early? " * 12)[:300])
    _no_sideways_scroll(page, width)
    _send_row_fits(page, width)

    # Sent and refused: "Not sent · Try again" under it, the error line above the box.
    page.click("#chat-form button[type=submit]")
    expect(page.locator(".chat-msg.failed")).to_be_visible()
    expect(page.locator("#chat-error")).not_to_be_empty()
    _no_sideways_scroll(page, width)
    _inside(page, ".chat-msg, #chat-error", width)
    assert page.evaluate(SPILLING_JS) == []
    _newest_above_the_send_box(page)
    _send_row_fits(page, width)
    _finger_sized(page, "view-chat")
    assert not app.page_errors, app.page_errors


@pytest.mark.parametrize("lang", ["en", "he"])
def test_send_looks_disabled_while_the_history_loads(app: App, lang: str) -> None:
    """#164: while the chat's history loads Send is disabled and shown at opacity .6, like the
    big button; once it has loaded it looks as before."""
    family = app.new_family()
    page = app.open(family.parent, width=360, lang=lang)
    held: list[Route] = []

    def hold(route: Route) -> None:
        held.append(route)  # answered below, once the slow history has been looked at

    page.route(re.compile(r".*/api/babies/[^/]+/chat$"), hold)
    page.click("#chat-btn")
    send = page.locator("#chat-form button[type=submit]")
    expect(send).to_be_disabled()
    assert send.evaluate("(el) => getComputedStyle(el).opacity") == "0.6"
    held[0].fulfill(status=200, content_type="application/json", body="[]")
    expect(send).to_be_enabled()
    assert send.evaluate("(el) => getComputedStyle(el).opacity") == "1"
    assert not app.page_errors, app.page_errors
