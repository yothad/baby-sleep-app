"""The sheets of the "Quiet night" redesign (#314, slice 7 of PRD 0002).

"Earlier…", Add / Edit, one sleep with its comments, Notes, the delete question and the Add
several screen take the drawings' shapes (docs/design/quiet-night/: Earlier, Add, Sleep, Notes,
Bulk). Every id the tests and the code use stays, once on the page; the sheets' markup and the
strings they show have no emoji (line icons only); new strings are in both languages. The
browser checks (sizes, one violet button, the keyboard open, Add several's Back) are in
``tests/e2e/test_sheets.py``.
"""

import json
import re
from pathlib import Path

import pytest

from tests.test_no_emoji import EMOJI  # the one list of emoji and icon glyphs (#320)

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
APP_JS = (STATIC / "app.js").read_text("utf-8")
CSS = (STATIC / "styles.css").read_text("utf-8")
SW_JS = (STATIC / "sw.js").read_text("utf-8")
LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for lang in ("en", "he")
}

SHEETS = ["when-dialog", "manual-dialog", "delete-dialog", "sleep-dialog", "notes-dialog"]

# The ids the tests and app.js use (the spec's list, #314): none removed.
KEPT_IDS = [
    *[
        "when-dialog",
        "when-form",
        "when-title",
        "when-options",
        "when-pick-label",
        "when-close",
        "when-cancel",
    ],
    "when-error",
    *[
        "manual-dialog",
        "manual-form",
        "manual-title",
        "manual-tags",
        "manual-error",
        "manual-several",
    ],
    "manual-delete",
    "manual-cancel",
    *["delete-dialog", "delete-warning", "delete-error", "delete-cancel", "delete-confirm"],
    *[
        "sleep-dialog",
        "sleep-title",
        "sleep-sub",
        "sleep-edit",
        "sleep-edit-start",
        "sleep-comments",
    ],
    *["sleep-comment-form", "sleep-error", "sleep-reopen", "sleep-close"],
    *["notes-dialog", "notes-thread", "notes-form", "notes-error", "notes-close"],
    *["view-bulk", "bulk-back", "bulk-hint", "bulk-rows", "bulk-error", "bulk-summary", "bulk-add"],
    *[
        "bulk-save",
        "bulk-more",
        "bulk-done",
        "import-pick",
        "import-file",
        "template-csv",
        "template-xlsx",
    ],
]
# Added by this slice.
NEW_IDS = ["sleep-kind", "bulk-cancel"]
# Strings this slice adds, and those whose words changed (the emoji went).
NEW_KEYS = ["sleep.night", "sleep.nap", "comments.title"]
CHANGED_KEYS = ["bulk.addRow", "import.pick"]


def _sheet(dialog_id: str) -> str:
    """The markup of ``<dialog id=...>`` up to its end."""
    rest = HTML.split(f'<dialog id="{dialog_id}"')[1]
    return rest.split("</dialog>")[0]


def _bulk() -> str:
    rest = HTML.split('<section id="view-bulk"')[1]
    return rest.split("</section>")[0]


def _function(name: str) -> str:
    match = re.search(rf"^(?:async )?function {name}\(.*?(?=^\S)", APP_JS, re.S | re.M)
    assert match, f"{name} not found in app.js"
    return match.group(0)


@pytest.mark.parametrize("el", KEPT_IDS + NEW_IDS)
def test_every_id_is_on_the_page_once(el: str) -> None:
    assert HTML.count(f'id="{el}"') == 1, el


@pytest.mark.parametrize("part", [*SHEETS, "view-bulk"])
def test_no_emoji_in_the_sheets_markup_or_strings(part: str) -> None:
    markup = _bulk() if part == "view-bulk" else _sheet(part)
    shown = re.sub(r"<!--.*?-->", "", markup, flags=re.S)  # comments aren't on screen
    assert not EMOJI.search(shown), part
    keys = re.findall(r'data-i18n(?:-aria|-placeholder|-title)?="([\w.]+)"', markup)
    assert keys, part
    for lang, strings in LOCALES.items():
        for key in keys:
            assert not EMOJI.search(strings[key]), (lang, key, strings[key])


def test_the_js_drawn_parts_of_the_sheets_have_no_emoji() -> None:
    """The row's remove button (renderBulk) and the comment rows (loadThread)."""
    for name in ("renderBulk", "loadThread", "openSleep", "openWhen"):
        assert not EMOJI.search(_function(name)), name


@pytest.mark.parametrize("lang", ["en", "he"])
def test_new_strings_in_both_languages_without_emoji(lang: str) -> None:
    for key in NEW_KEYS + CHANGED_KEYS:
        assert LOCALES[lang].get(key), (lang, key)
        assert not EMOJI.search(LOCALES[lang][key]), (lang, key)


@pytest.mark.parametrize("part", SHEETS)
def test_one_filled_button_per_sheet(part: str) -> None:
    """Save / Send is the sheet's one violet button; the delete sheet has none (Delete is red)."""
    count = _sheet(part).count("btn-primary")
    assert count == (0 if part == "delete-dialog" else 1), part


def test_add_several_has_one_filled_button_at_a_time() -> None:
    """Save all before saving, View log after: never both (renderBulk hides one)."""
    bulk = _bulk()
    assert bulk.count("btn-primary") == 2
    body = _function("renderBulk")
    assert '$("bulk-save").hidden = done;' in body and '$("bulk-done").hidden = !done;' in body


def test_the_sheet_shape() -> None:
    """28 px top corners, 52 px fields, 56 px action buttons, colours as variables only."""
    sheet = re.search(r"^\.sheet \{(.*?)\}", CSS, re.S | re.M)
    assert sheet and "border-radius: 28px 28px 0 0" in sheet.group(1)
    assert re.search(r"min-height: 52px", CSS)
    assert re.search(r"\.sheet-actions button \{[^}]*min-height: 56px", CSS)


def test_the_icons_are_line_drawings() -> None:
    """The ✕, the Send arrow, the plus and ⬆ are inline SVG in currentColor, hidden from readers."""
    for el in ("when-close", "manual-cancel", "sleep-close", "notes-close", "bulk-back"):
        tag = HTML.split(f'id="{el}"')[1].split("</button>")[0]
        assert "<svg" in tag and 'aria-hidden="true"' in tag and "currentColor" in tag, el
        opening = HTML.split(f'id="{el}"')[0].rsplit("<", 1)[1] + tag.split(">")[0]
        assert "data-i18n-aria=" in opening, el
    for form in ("sleep-comment-form", "notes-form"):
        send = HTML.split(f'id="{form}"')[1].split("</form>")[0]
        assert 'data-i18n-aria="common.send"' in send and "<svg" in send, form
    for el in ("bulk-add", "import-pick"):
        tag = HTML.split(f'id="{el}"')[1].split("</button>")[0]
        assert "<svg" in tag and 'aria-hidden="true"' in tag, el
    assert "${CLOSE_ICON}" in _function("renderBulk")
    icon = re.search(r"^const CLOSE_ICON = '(.*)';$", APP_JS, re.M)
    assert icon and "<svg" in icon.group(1) and "currentColor" in icon.group(1)


def test_fix_start_time_uses_the_today_wording() -> None:
    tag = HTML.split('id="sleep-edit-start"')[1].split(">")[0]
    assert 'data-i18n="main.fixStart"' in tag


def test_the_sleep_sheet_says_night_or_nap() -> None:
    body = _function("openSleep")
    assert "sleep-kind" in body and "sleep.night" in body and "sleep.nap" in body


def test_add_several_goes_back_where_it_was_opened() -> None:
    """Back and Cancel return to the log when opened from it (#313's menu), else to Today."""
    assert '$("bulk-back").addEventListener("click", closeBulk);' in APP_JS
    assert '$("bulk-cancel").addEventListener("click", closeBulk);' in APP_JS
    assert "noteBulkFrom()" in _function("openBulk")
    assert "noteBulkFrom()" in _function("onImportFile")  # the log's Upload, then Back
    body = _function("closeBulk")
    assert "openLog(" in body and "openMain(" in body


def test_import_is_under_the_rows() -> None:
    bulk = _bulk()
    assert bulk.index('id="bulk-rows"') < bulk.index('id="import-pick"')


def test_send_looks_disabled_when_it_is() -> None:
    """#164: the round Send (Ask, a sleep's comments, Notes) is disabled while the history loads
    or an answer is on its way, and shows it like the big button (opacity .6)."""
    rule = re.search(r"^\.btn-send\[disabled\]\s*\{([^}]*)\}", CSS, re.M)
    assert rule, "no disabled look for .btn-send"
    assert "opacity: .6" in rule.group(1)
    assert re.search(r"^\.big-btn\[disabled\] \{ opacity: \.6; \}", CSS, re.M)


def test_the_cache_is_bumped() -> None:
    version = re.search(r'const CACHE = "sleep-log-v(\d+)";', SW_JS)
    assert version and int(version.group(1)) >= 79  # v78 is #313 (slice 6); this is v79
