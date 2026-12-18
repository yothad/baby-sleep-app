"""The weekly summary and Ask screens in the "Quiet night" look (#316, slice 9 of PRD 0002).

Only the look changes: the ids the code and tests use stay, the buttons get line icons in
place of emoji, the chat's Send becomes the round violet arrow of the sleep sheet, and the
chat's own code (request ids, resend, polling) isn't touched. These tests pin the page
structure and the strings; the browser tests are ``tests/e2e/test_weekly_ask_layout.py``,
``tests/e2e/test_weekly_summary.py`` and ``tests/e2e/test_night_mode.py``.
"""

import json
import re
from pathlib import Path

from tests.test_small_screen_css import _declarations

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for lang in ("en", "he")
}
# Emoji and pictographs (the redesign uses thin line icons only).
EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f]")

# The ids the spec of #316 keeps (code and tests read them).
KEPT_IDS = [
    "view-summary",
    "weekly-back",
    "weekly-note",
    "weekly-retry",
    "weekly",
    "weekly-heading",
    "weekly-range",
    "weekly-rows",
    "weekly-how",
    "weekly-sparse",
    "weekly-changes",
    "weekly-comments",
    "weekly-footer",
    "weekly-actions",
    "weekly-email",
    "weekly-share",
    "weekly-print",
    "weekly-btn",
    "log-weekly",
    "view-chat",
    "chat-list",
    "chat-error",
    "chat-form",
    "chat-btn",
]


def _tag(element_id: str, end: str) -> str:
    """The HTML of the element with ``element_id``, from its opening tag to ``end``."""
    before, after = HTML.split(f'id="{element_id}"', 1)
    return before.rsplit("<", 1)[1] + after.split(end, 1)[0]


def _section(view: str) -> str:
    """The HTML of ``<section id="view">`` up to its closing tag."""
    return HTML.split(f'<section id="{view}"', 1)[1].split("</section>", 1)[0]


def test_the_ids_stay() -> None:
    for element_id in KEPT_IDS:
        assert HTML.count(f'id="{element_id}"') == 1, element_id
    chat = _section("view-chat")
    assert 'textarea name="message"' in chat and 'type="submit"' in chat


def test_the_buttons_have_line_icons_not_emoji() -> None:
    """Send by email and Print carry an inline SVG in currentColor, hidden from screen readers;
    the label is in a span of its own, so the translation doesn't wipe the icon."""
    for element_id, end in (("weekly-email", "</a>"), ("weekly-print", "</button>")):
        tag = _tag(element_id, end)
        assert "<svg" in tag and 'aria-hidden="true"' in tag and "currentColor" in tag, element_id
        assert re.search(r'<span data-i18n="weekly\.(email|print)">', tag), element_id
    for lang, strings in LOCALES.items():
        for key in ("weekly.email", "weekly.print", "weekly.share"):
            assert not EMOJI.search(strings[key]), (lang, key)


def test_weekly_back_is_a_named_icon_button() -> None:
    tag = _tag("weekly-back", "</button>")
    assert 'class="icon-btn"' in tag and "<svg" in tag and "currentColor" in tag
    assert 'data-i18n-aria="weekly.back"' in tag
    for strings in LOCALES.values():
        assert strings["weekly.back"]


def test_chat_send_is_the_round_arrow() -> None:
    """The sleep sheet's round Send (#314): an arrow, its name read out as "Send"."""
    form = _tag("chat-form", "</form>")
    send = form.split('type="submit"', 1)[1].split("</button>", 1)[0]
    assert 'class="btn-primary btn-send"' in form
    assert 'data-i18n-aria="common.send"' in send and "<svg" in send and "currentColor" in send
    # The chat's form keeps the comment form's row (textarea that may shrink, Send beside it).
    assert 'class="comment-form chat-form"' in form


def test_the_disclaimer_keeps_its_words() -> None:
    """Track B: the chat's wording is the chatbot's; only its place and size change."""
    assert LOCALES["en"]["chat.disclaimer"] == (
        "Answers come from your log and general guidance. Not medical advice. English only for now."
    )
    assert 'data-i18n="chat.disclaimer"' in _section("view-chat")


def test_the_send_row_can_shrink() -> None:
    """At 320 px the text box gives way, never the Send button (the round buttons overflowed
    twice in this redesign): the box may shrink below its own width, Send may not."""
    assert _declarations(".comment-form textarea").get("min-width") == "0"
    assert _declarations(".btn-send").get("flex") == "none"
    assert _declarations(".chat-form").get("min-width") == "0"


def test_the_emergency_reply_keeps_its_own_look() -> None:
    rules = _declarations(".chat-msg.emergency")
    assert rules.get("background") == "var(--red-deep)"
    assert rules.get("color") == "var(--on-big)"


def test_service_worker_cache_bumped() -> None:
    """Phones fetch the new screens: v81 is #346 (start screens); this PR is v82 (#347)."""
    sw = (STATIC / "sw.js").read_text("utf-8")
    found = re.search(r'"sleep-log-v(\d+)"', sw)
    assert found and int(found.group(1)) >= 82
