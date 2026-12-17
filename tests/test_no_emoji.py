"""No emoji left: thin line icons in their place (#320, slice 13 of the "Quiet night" redesign).

Every icon the app draws is an inline SVG in ``currentColor`` (so night mode turns it red and
amber with the text), hidden from screen readers next to its text, or named (in English and
Hebrew) on a button that shows only the icon. Nothing is fetched from elsewhere: no icon font,
no image file, no CDN.

``EMOJI`` here is the one pattern the other screen tests import (``test_log_rows.py``,
``test_more_screen.py``, ``test_sheets.py``, ...), so there is a single list of what counts.
The browser checks (sizes, Hebrew mirroring, night colours) are in
``tests/e2e/test_icons_layout.py`` and ``tests/e2e/test_night_mode.py``.
"""

import json
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for lang in ("en", "he")
}
# Emoji and pictographs (U+1F000-1FAFF), the symbol and dingbat blocks (U+2600-27BF, which
# hold "✕" and "☰"), arrows and shapes (U+2B00-2BFF), the emoji variation selector, the
# full-width plus (U+FF0B), "↻", and the single angle quotes (U+2039, U+203A) once used as
# Back and as the chevrons.
EMOJI = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\uff0b\u21bb\u2039\u203a]"
)
# The two install hints name the browser's own menu buttons ("☰", "⋮") that the parent has to
# find on screen: they are text, not our icons (spec of #320).
BROWSER_MENU_KEYS = {"install.samsung", "install.android"}
# The screens' own files. Code comments may mention the old glyphs; they are not shown.
CODE_FILES = ["index.html", "app.js", "trends.js", "summary.js", "todaybars.js", "nightmode.js"]
SVG = re.compile(r"<svg\b.*?</svg>", re.S)


def _blank(match: re.Match[str]) -> str:
    """A stripped comment, keeping its line breaks so line numbers still point right."""
    return "\n" * match.group(0).count("\n")


def _without_comments(name: str) -> str:
    """The file's text with its comments blanked: ``<!-- -->`` in HTML, ``/* */`` and ``//``
    in JS (a ``//`` after ``:`` or a quote is a URL or a string, not a comment)."""
    text = (STATIC / name).read_text("utf-8")
    if name.endswith(".html"):
        return re.sub(r"<!--.*?-->", _blank, text, flags=re.S)
    text = re.sub(r"/\*.*?\*/", _blank, text, flags=re.S)
    return re.sub(r"(?<![:\"'`\\])//[^\n]*", "", text)


def _svgs() -> list[tuple[str, str, str]]:
    """Every inline SVG in the screens' files: (file, markup, the text just before it)."""
    out: list[tuple[str, str, str]] = []
    for name in CODE_FILES:
        text = _without_comments(name)
        out += [
            (name, m.group(0), text[max(m.start() - 40, 0) : m.start()]) for m in SVG.finditer(text)
        ]
    return out


@pytest.mark.parametrize("name", CODE_FILES)
def test_no_emoji_in_the_screens(name: str) -> None:
    """No emoji, "✕", full-width plus, "↻" or angle-quote glyph is shown by the page or its
    scripts."""
    found = [
        f"{name}:{n}: {line.strip()[:80]}"
        for n, line in enumerate(_without_comments(name).splitlines(), 1)
        if EMOJI.search(line)
    ]
    assert found == []


@pytest.mark.parametrize("lang", ["en", "he"])
def test_no_emoji_in_the_strings(lang: str) -> None:
    """No translated string carries an emoji or a glyph used as an icon (the browser's own
    menu names in the two install hints aside)."""
    found = [
        f"{lang}.json {key}={value!r}"
        for key, value in LOCALES[lang].items()
        if key not in BROWSER_MENU_KEYS and EMOJI.search(value)
    ]
    assert found == []


def test_back_is_a_word_in_both_languages() -> None:
    """Back lost its angle-quote glyph: the arrow is a line icon next to the word."""
    assert LOCALES["en"]["nav.back"] == "Back"
    assert LOCALES["he"]["nav.back"] == "חזרה"


def test_every_icon_is_drawn_here_in_the_texts_colour() -> None:
    """Every inline SVG: nothing from outside (no ``http``, ``<image>`` or ``href``), drawn in
    ``currentColor`` or not at all (no hex, ``rgb(`` or named colour), and hidden from screen
    readers (its button or text carries the name): on the SVG itself, or on the box it sits in
    (the start screens' ``.start-icon``, the big button's ``#big-icon`` for ``BIG_ICONS``)."""
    svgs = _svgs()
    assert len(svgs) > 30
    for name, svg, before in svgs:
        assert "http" not in svg and "<image" not in svg and "href" not in svg, (name, svg)
        assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(", svg), (name, svg)
        for attr, value in re.findall(r'\b(fill|stroke)="([^"]*)"', svg):
            assert value in ("none", "currentColor"), (name, attr, value, svg)
        hidden = 'aria-hidden="true"' in svg.split(">", 1)[0]
        in_hidden_box = before.endswith('aria-hidden="true">') or re.search(
            r"\b(moon|sun|retry): '$", before
        )
        assert hidden or in_hidden_box, (name, svg)


def _buttons(html: str) -> list[tuple[str, str]]:
    """The page's buttons: (opening tag, inner markup)."""
    return re.findall(r"(<button\b[^>]*>)(.*?)</button>", html, flags=re.S)


def test_icon_only_buttons_are_named_in_both_languages() -> None:
    """A button that shows only an icon (✕, +, Back arrows, Send) has its name from
    ``data-i18n-aria``, and the key is in en.json and he.json."""
    html = _without_comments("index.html")
    icon_only = [
        tag
        for tag, inner in _buttons(html)
        if "<svg" in inner and not re.sub(r"<svg\b.*?</svg>|<[^>]+>|\s", "", inner, flags=re.S)
    ]
    assert len(icon_only) > 10
    for tag in icon_only:
        key = re.search(r'data-i18n-aria="([^"]+)"', tag)
        assert key, tag
        assert key.group(1) in LOCALES["en"] and key.group(1) in LOCALES["he"], tag


@pytest.mark.parametrize(
    "button_id", ["install-close", "invite-card-close", "dropped-dismiss", "tags-close"]
)
def test_the_cards_close_is_a_drawn_cross_with_a_name(button_id: str) -> None:
    """The cards' and the install bar's ✕ is the sheets' thin cross, named "Dismiss"."""
    html = _without_comments("index.html")
    tag, inner = next((t, i) for t, i in _buttons(html) if f'id="{button_id}"' in t)
    assert 'class="nudge-close"' in tag and 'data-i18n-aria="common.dismiss"' in tag
    assert '<path d="M6 6l12 12M18 6L6 18"/>' in inner


def test_the_install_bar_draws_a_phone() -> None:
    """The phone emoji became a line drawing of a phone, hidden from screen readers."""
    html = _without_comments("index.html")
    bar = html.split('id="install-bar"')[1].split("</div>")[0]
    icon = SVG.search(bar)
    assert icon and 'class="install-icon"' in icon.group(0)


@pytest.mark.parametrize("button_id", ["add-baby-back", "import-back"])
def test_back_is_an_arrow_and_the_word(button_id: str) -> None:
    """Back on Add a baby and Upload: a direction icon (mirrored in Hebrew) and the word, the
    word in its own span so translating it keeps the icon."""
    html = _without_comments("index.html")
    tag, inner = next((t, i) for t, i in _buttons(html) if f'id="{button_id}"' in t)
    assert "data-i18n" not in tag
    assert 'class="icon-dir"' in inner and '<span data-i18n="nav.back">Back</span>' in inner


def test_more_rows_end_in_a_drawn_chevron() -> None:
    """Each of More's rows ends in a line chevron (class ``more-chev``, mirrored in Hebrew)."""
    html = _without_comments("index.html")
    more = html.split('<section id="view-more"')[1].split("</section>")[0]
    rows = [inner for tag, inner in _buttons(more) if 'class="more-row' in tag]
    assert len(rows) == 8
    for row in rows:
        assert re.search(r'<svg class="more-chev icon-dir"[^>]*>', row), row


def test_direction_icons_turn_round_in_hebrew() -> None:
    """One rule mirrors every icon that points somewhere (an SVG isn't turned by the text's
    direction, as the angle-quote glyph was)."""
    css = (STATIC / "styles.css").read_text("utf-8")
    assert re.search(r'html\[dir="rtl"\] \.icon-dir \{[^}]*transform: scaleX\(-1\)', css)


def test_one_comment_icon_for_the_log_rows_and_the_unread_card() -> None:
    """The unread card's speech-bubble emoji is the log rows' comment drawing: one constant."""
    app_js = (STATIC / "app.js").read_text("utf-8")
    assert re.search(r"^const COMMENT_ICON = '<svg", app_js, flags=re.M)
    assert app_js.count('<path d="M5 5h14a1 1 0 0 1 1 1v9') == 1
    unread = app_js.split("function unreadHtml")[1].split("\n}\n")[0]
    assert "COMMENT_ICON" in unread
    row = app_js.split("const comments = r.comment_count")[1].split("\n")[0]
    assert "COMMENT_ICON" in row
