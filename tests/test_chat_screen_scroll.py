"""Guards for the chat screen's scrolling (#70).

The page scrolls, not ``#chat-list`` (the list grows with its messages), so setting
``list.scrollTop`` did nothing: the newest message, the "Not sent" marker and the error line
ended up behind or below the sticky send box. The real check is a Playwright run that measures
the boxes at 360 x 780 and 320 x 568, English and Hebrew (see the PR). These tests pin the
pieces the fix relies on, so a later edit that drops one of them fails here first.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

from tests.test_small_screen_css import _declarations

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"


class _ParentsOf(HTMLParser):
    """Records the chain of enclosing element classes/ids for each element id in a page."""

    VOID = frozenset({"input", "br", "img", "meta", "link", "hr", "wbr", "source"})

    def __init__(self) -> None:
        super().__init__()
        self.stack: list[str] = []
        self.parents: dict[str, list[str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        label = " ".join(filter(None, [f"#{a['id']}" if a.get("id") else "", a.get("class")]))
        if a.get("id"):
            self.parents[a["id"]] = list(self.stack)
        if tag not in self.VOID:
            self.stack.append(label)

    def handle_endtag(self, tag: str) -> None:
        if tag not in self.VOID and self.stack:
            self.stack.pop()


def _parents(element_id: str) -> list[str]:
    p = _ParentsOf()
    p.feed((STATIC / "index.html").read_text("utf-8"))
    return p.parents[element_id]


def test_error_line_sits_in_the_sticky_footer_with_the_send_box() -> None:
    """The error stays on screen with the send box instead of at the very end of the page."""
    assert any("chat-footer" in p for p in _parents("chat-error"))
    assert any("chat-footer" in p for p in _parents("chat-form"))
    assert _declarations(".chat-footer").get("position") == "sticky"
    assert _declarations(".chat-footer").get("bottom") == "0"
    # No empty line above the send box when there's no error.
    assert _declarations(".chat-footer .error:empty").get("display") == "none"


def test_chat_scrolls_the_page_not_the_list() -> None:
    """``list.scrollTop`` can't scroll a list that isn't the scrolling element."""
    js = (STATIC / "app.js").read_text("utf-8")
    assert "list.scrollTop" not in js
    for fn in ("openChat", "onChatSend"):
        body = re.search(rf"function {fn}\(.*?\n}}\n", js, flags=re.S)
        assert body and "scrollChatToEnd()" in body.group(0), fn


def test_chat_scroll_does_nothing_after_leaving_the_chat() -> None:
    """An answer arriving after the parent tapped Back must not scroll the screen they're on."""
    js = (STATIC / "app.js").read_text("utf-8")
    body = re.search(r"function scrollChatToEnd\(.*?\n}\n", js, flags=re.S)
    assert body and 'if ($("view-chat").hidden) return;' in body.group(0)
