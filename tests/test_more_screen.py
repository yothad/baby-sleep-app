"""The More screen and the top line of the "Quiet night" redesign (#310, slice 3 of PRD 0002).

More (the fifth tab) lists by name what was scattered over the log's chips and the two baby
pickers: family, notes, weekly summary, the downloads, the babies and Account. Today's top
line shows the baby's name and "Notes" with the general notes' unread count. These tests pin
the page structure, the strings and the wiring; the browser test is ``tests/e2e/test_more.py``.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
APP_JS = (STATIC / "app.js").read_text("utf-8")
LOCALES = {
    lang: json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    for lang in ("en", "he")
}

# The rows of More, top to bottom (the consultant's "My families" stands where the parent's
# babies and "Add a baby" are; show() hides one or the other).
MORE_IDS = [
    "family-btn",
    "more-notes",
    "weekly-btn",
    "export-btn",
    "export-csv-btn",
    "baby-list",
    "more-add-baby",
    "more-families",
    "more-account",
]
# The strings this slice adds (the rest reuse existing ones: notes.title, weekly.title, ...).
NEW_KEYS = [
    "more.family",
    "more.excel",
    "more.csv",
    "more.switchBaby",
    "more.addBaby",
    "more.you",
    "more.notesNew",
    "more.ageMonths",
    "more.ageMonths.one",
    "more.ageWeeks",
    "more.ageWeeks.one",
]
NODE = shutil.which("node")
NODE_TEST = Path(__file__).resolve().parent / "js" / "more_screen.test.cjs"
# Emoji and pictographs (the redesign uses thin line icons only).
EMOJI = re.compile("[\U0001f000-\U0001faff\u2600-\u27bf\u2b00-\u2bff\ufe0f]")


def _section(view: str) -> str:
    """The HTML of ``<section id="view">``, up to the next screen, sheet or the tab bar."""
    rest = HTML.split(f'<section id="{view}"')[1]
    return re.split(r'<section id="view-|<dialog |<nav id="tabbar"', rest)[0]


def _header(view: str) -> str:
    """The top bar of a screen."""
    return _section(view).split("<header")[1].split("</header>")[0]


def _function(name: str) -> str:
    """The source of a top-level function in app.js, up to the next top-level line."""
    match = re.search(rf"^(?:async )?function {name}\(.*?(?=^\S)", APP_JS, re.S | re.M)
    assert match, f"{name} not found in app.js"
    return match.group(0)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_baby_list_in_node() -> None:
    """The baby list, the ages and a tap on a baby, with the real functions from app.js."""
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(NODE_TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def test_more_is_a_screen_with_the_rows_in_order() -> None:
    assert HTML.count('id="view-more"') == 1
    more = _section("view-more")
    positions = []
    for row in MORE_IDS:
        assert HTML.count(f'id="{row}"') == 1, f"{row} is on the page once"
        assert f'id="{row}"' in more, f"{row} is on More"
        positions.append(more.index(f'id="{row}"'))
    assert positions == sorted(positions), MORE_IDS


def test_more_is_the_fifth_tab() -> None:
    assert re.search(r'const VIEWS = \[[^\]]*"more"', APP_JS)
    assert re.search(r'const TABS = \{[^}]*more: "tab-more"', APP_JS)
    assert '$("tab-more").addEventListener("click", openMore)' in APP_JS
    assert "openAccount); // until the More screen" not in APP_JS


def test_the_rows_open_what_the_old_buttons_opened() -> None:
    for wiring in (
        '$("family-btn").addEventListener("click", () => openFamily())',
        '$("more-notes").addEventListener("click", openNotes)',
        '$("today-notes").addEventListener("click", openNotes)',
        '$("weekly-btn").addEventListener("click", openWeekly)',
        '$("export-btn").addEventListener("click", onExport)',
        '$("export-csv-btn").addEventListener("click", onExportCsv)',
        '$("more-add-baby").addEventListener("click", openAddBaby)',
        '$("more-account").addEventListener("click", openAccount)',
        '$("more-families").addEventListener("click", route)',
        '$("add-baby-back").addEventListener("click", openMore)',
    ):
        assert wiring in APP_JS, wiring
    # The weekly summary's Back returns to where it was opened: More, or the log (#313).
    assert '$("weekly-back").addEventListener("click", onWeeklyBack)' in APP_JS


def test_the_log_lost_the_moved_chips_and_keeps_notes() -> None:
    log = _section("view-log")
    for gone in ("weekly-btn", "family-btn", "export-btn", "export-csv-btn"):
        assert f'id="{gone}"' not in log, gone
    assert 'id="notes-btn"' in log


def test_the_baby_list_replaced_both_pickers() -> None:
    for text in (HTML, APP_JS):
        assert "baby-select" not in text
    assert "fillBabySelects" not in APP_JS
    # One function fills the list (and the names in the top bars).
    body = _function("fillBabyList")
    assert "has_access" in body
    assert 'aria-current="true"' in body
    assert 'dir="auto"' in body
    assert "escapeHtml(b.name)" in body


def test_top_lines_show_the_baby_and_notes_not_account() -> None:
    today = _header("view-main")
    assert 'id="today-baby"' in today and 'dir="auto"' in today
    assert 'id="today-notes"' in today
    log = _header("view-log")
    assert 'id="log-baby"' in log
    for view in ("view-main", "view-log"):
        assert "account-open" not in _header(view), view
        assert "families-open" in _header(view), view  # the consultant's way back stays


def test_add_baby_has_a_way_back_to_more() -> None:
    assert 'id="add-baby-back"' in _header("view-add-baby")
    # Shown only to a person who already has a baby (first sign-up has nowhere to go back to).
    assert "add-baby-back" in _function("openAddBaby")


def test_the_notes_number_counts_the_general_notes_only() -> None:
    body = _function("generalUnread")
    assert "sleep_session_id" in body
    # Drawn on every change of the unread answer, and cleared on a baby switch.
    assert "drawNotesCount()" in _function("refreshUnread")
    assert "drawNotesCount()" in _function("hideUnread")


def test_a_consultants_more_has_my_families_and_no_babies() -> None:
    body = _function("openMore")
    assert "isConsultantAccount()" in body
    assert '$("more-babies").hidden' in body
    assert '$("more-families").hidden' in body
    assert "refreshUnread()" in body


@pytest.mark.parametrize("lang", ["en", "he"])
def test_more_strings_in_both_languages_without_emoji(lang: str) -> None:
    strings = LOCALES[lang]
    for key in NEW_KEYS:
        assert strings.get(key), f"{lang} lacks {key}"
        assert not EMOJI.search(strings[key]), f"{lang} {key}={strings[key]!r} has an emoji"
    # Every data-i18n key on More is translated.
    for key in re.findall(r'data-i18n(?:-\w+)?="([^"]+)"', _section("view-more")):
        assert strings.get(key), f"{lang} lacks {key}"
        assert not EMOJI.search(strings[key]), f"{lang} {key}={strings[key]!r} has an emoji"
