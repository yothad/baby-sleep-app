"""The consultant's screens of the "Quiet night" redesign (#319, slice 12 of PRD 0002).

"My families" (``view-clients``), "Add a family" (``view-add-family``) and the consultant's
"Families" link take the drawings' shapes (docs/design/quiet-night/: Consultant,
AddFamily). A restyle only: the same requests, the same ids, the same form. Every id the
tests and app.js use stays, once on the page; the markup and strings have no emoji or full-width
plus glyph (line icons only); the strings are in both languages; the colours are CSS variables
only; "access ended" comes from the server's ``has_access``, and "days left" reuses #318's
helper. The browser checks are in ``tests/e2e/test_consultant_layout.py``,
``tests/e2e/test_family.py``, ``tests/e2e/test_quiet_night_day.py`` and
``tests/e2e/test_night_mode.py``.
"""

import json
import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
APP_JS = (STATIC / "app.js").read_text("utf-8")
CSS = (STATIC / "styles.css").read_text("utf-8")
SW_JS = (STATIC / "sw.js").read_text("utf-8")
LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for lang in ("en", "he")
}
# Emoji and pictographs, the full-width plus, the cross and the angle-quote glyphs used as icons.
EMOJI = re.compile(
    "[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f\uff0b\u2715\u2039\u203a]"
)

# The ids the tests and app.js use (the spec's list, #319): none removed.
KEPT_IDS = [
    *["view-clients", "client-list", "add-family-result", "add-family-btn"],
    *["view-add-family", "add-family-back", "add-family-form", "add-family-error"],
    "more-families",
]
# Changed strings (no plus or angle-quote glyph any more; "Add a family", as in the drawing).
CHANGED_KEYS = ["clients.add", "clients.empty", "addFamily.title", "nav.families"]
CSS_START = "/* ---------- consultant screens (#319) ---------- */"
CSS_END = "/* ---------- end of consultant screens (#319) ---------- */"


def _section(view_id: str) -> str:
    """The markup of ``<section id=...>`` up to its end."""
    rest = HTML.split(f'<section id="{view_id}"')[1]
    return rest.split("</section>")[0]


def _function(name: str) -> str:
    match = re.search(rf"^(?:async )?function {name}\(.*?(?=^\S)", APP_JS, re.S | re.M)
    assert match, f"{name} not found in app.js"
    return match.group(0)


def _shown(markup: str) -> str:
    return re.sub(r"<!--.*?-->", "", markup, flags=re.S)  # comments aren't on screen


@pytest.mark.parametrize("el", KEPT_IDS)
def test_every_id_is_on_the_page_once(el: str) -> None:
    assert HTML.count(f'id="{el}"') == 1, el


def test_my_families_keeps_its_parts() -> None:
    """Account at the end of the top line, the result banner, the list and Add a family (a
    full-width filled button with a line icon) at the bottom."""
    view = _section("view-clients")
    assert view.index('data-i18n="clients.title"') < view.index("account-open")
    assert view.index('id="client-list"') < view.index('id="add-family-btn"')
    assert "bottom-actions" in view  # tests/test_tab_bar.py
    btn = re.search(r'<button[^>]*id="add-family-btn"[^>]*>(.*?)</button>', view, re.S)
    assert btn and "btn-primary clients-add" in btn.group(0), view
    assert '<svg aria-hidden="true"' in btn.group(1)
    assert 'data-i18n="clients.add"' in btn.group(1)  # the label in its own span


def test_add_a_family_fields_in_the_drawings_order() -> None:
    """✕ (named in both languages), the title, then name, birth date, the parents' emails
    and the end date, a full-width submit and the error line. The limits are unchanged."""
    view = _section("view-add-family")
    back = re.search(r'<button[^>]*id="add-family-back"[^>]*>(.*?)</button>', view, re.S)
    assert back and 'data-i18n-aria="common.close"' in back.group(0)
    assert '<svg aria-hidden="true"' in back.group(1)
    names = re.findall(r'<input name="(\w+)"', view)
    assert names == ["name", "birth_date", "parent1", "parent2", "access_until"], names
    assert re.search(r'<input name="name"[^>]*required maxlength="100"', view)
    assert re.search(r'<input name="parent1" type="email" required', view)
    assert re.search(r'<input name="access_until" type="date" required', view)
    assert view.index('name="access_until"') < view.index('type="submit"')
    assert view.index('type="submit"') < view.index('id="add-family-error"')
    # Still the date field with 8 weeks ahead, from tomorrow (no chips, #319 question 1).
    opener = _function("openAddFamily")
    assert "inWeeks(8)" in opener and "access_until.min" in opener


def test_the_families_link_is_a_line_chevron_with_text() -> None:
    """ "Families" link on Today, Log and Trends: an SVG chevron (mirrored in Hebrew by CSS)
    and the word in its own span, so the translation doesn't wipe the icon."""
    links = re.findall(r'<button[^>]*class="link families-open"[^>]*>(.*?)</button>', HTML, re.S)
    assert len(links) == 3, links
    for inner in links:
        assert '<svg aria-hidden="true"' in inner
        assert '<span data-i18n="nav.families">' in inner
    assert re.search(r'html\[dir="rtl"\] \.families-open svg \{[^}]*scaleX\(-1\)', CSS)


@pytest.mark.parametrize("view", ["view-clients", "view-add-family"])
def test_no_emoji_in_the_markup_or_its_strings(view: str) -> None:
    markup = _section(view)
    assert not EMOJI.search(_shown(markup)), view
    keys = re.findall(r'data-i18n(?:-aria|-placeholder|-title)?="([\w.]+)"', markup)
    assert keys, view
    for lang, strings in LOCALES.items():
        for key in keys:
            assert not EMOJI.search(strings[key]), (lang, key, strings[key])


@pytest.mark.parametrize("lang", ["en", "he"])
def test_changed_strings_in_both_languages(lang: str) -> None:
    for key in CHANGED_KEYS:
        assert LOCALES[lang].get(key), (lang, key)
        assert not EMOJI.search(LOCALES[lang][key]), (lang, key, LOCALES[lang][key])
    assert LOCALES["en"]["clients.add"] == "Add a family"
    assert LOCALES["en"]["addFamily.title"] == "Add a family"


def test_the_family_rows() -> None:
    """Each row: the name and one line under it, the days left from #318's helper on the
    same line, "access ended" from the server's has_access (never a date in the browser),
    and a line chevron instead of the angle-quote glyph."""
    rows, sub = _function("openClients"), _function("clientSub")
    assert "clientSub(b)" in rows and "CHEVRON_ICON" in rows
    assert re.search(r'!b\.has_access\) return `<span class="sub ended">', sub), sub
    assert re.search(r"accessUntil.*· \$\{daysLeftText\(b\.access_until\)\}</span>", sub), sub
    assert not EMOJI.search(rows + sub)
    assert re.search(r'html\[dir="rtl"\] \.client \.chev \{[^}]*scaleX\(-1\)', CSS)


def test_the_consultant_rules_use_colour_variables_only() -> None:
    """No colour written straight into the new rules: night mode replaces the variables."""
    block = re.sub(r"/\*.*?\*/", "", CSS[CSS.index(CSS_START) : CSS.index(CSS_END)], flags=re.S)
    # Class selectors only: an id such as "#add-family-btn" would read as a hex colour here.
    assert ".client" in block and ".clients-add" in block and ".add-family" in block
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b|rgba?\(\d", block), block


def test_service_worker_cache_was_bumped() -> None:
    """v83 was the version before this change (the people sheets, #318)."""
    version = re.search(r'const CACHE = "sleep-log-v(\d+)";', SW_JS)
    assert version and int(version.group(1)) >= 84
