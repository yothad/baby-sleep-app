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

import pytest

from tests.helpers import STATIC, static_text
from tests.helpers import app_function as _function
from tests.helpers import page_sheet as _sheet
from tests.test_no_emoji import EMOJI  # the one list of emoji and icon glyphs (#320)

HTML = static_text("index.html")
APP_JS = static_text("app.js")
CSS = static_text("styles.css")
SW_JS = static_text("sw.js")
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


def _bulk() -> str:
    rest = HTML.split('<section id="view-bulk"')[1]
    return rest.split("</section>")[0]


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


# The sheets whose refusals go through showSheetError (#463): "Earlier…", Add / Edit, the
# baby's details.
SHEET_ERROR_LINES = ["when-error", "manual-error", "details-error"]


@pytest.mark.parametrize("line", SHEET_ERROR_LINES)
def test_sheet_messages_go_through_the_one_helper(line: str) -> None:
    """#463: every message in these sheets' error lines is shown by showSheetError, which
    scrolls it into view above the sticky Save row (on a short screen too). A direct write of
    a message would show it without the scroll, so app.js only ever clears a line directly."""
    writes = re.findall(rf'\$\("{line}"\)\.textContent\s*=\s*([^;]+);', APP_JS)
    assert writes, f"{line} is never cleared: the test no longer matches app.js"
    assert set(writes) == {'""'}, f"a message written straight into #{line}: {writes}"
    assert f'showSheetError("{line}", ' in APP_JS


def test_one_helper_for_the_sheet_messages() -> None:
    """#463: one helper, no copy per sheet (showManualError #411 and showDetailsError #486
    were the same two lines)."""
    assert len(re.findall(r"^function showSheetError\(", APP_JS, re.M)) == 1
    assert "showManualError" not in APP_JS and "showDetailsError" not in APP_JS
    assert "scrollIntoView" in _function("showSheetError")


def test_the_cache_is_bumped() -> None:
    version = re.search(r'const CACHE = "sleep-log-v(\d+)";', SW_JS)
    assert version and int(version.group(1)) >= 79  # v78 is #313 (slice 6); this is v79
