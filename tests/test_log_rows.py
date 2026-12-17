"""The log's rows and header (#313, slice 6 of PRD 0002 "Quiet night"; the app part of #92).

Checked here in the static files; the screen itself is ``tests/e2e/test_log_rows.py`` and the
wakings helper ``tests/js/today_bars.test.cjs``.

* The top of the log: Weekly summary (``#log-weekly``; ``#weekly-btn`` stays on More, ids stay
  unique), Notes with its unread count (``#notes-btn``), "+" (``#log-add``) and a "more" menu
  (``#log-more``, ``aria-expanded``) holding add several (``#log-bulk``), import
  (``#log-import``) and both downloads (``#log-excel``, ``#log-csv``), each calling the
  function its older button calls (no copy).
* A row: time range, "nap" or "night", the comment count with a line icon (no emoji), the
  duration. "added manually" left the row for the sleep's own sheet.
* A day's header: its total from each sleep's ``whole_minutes`` (never the app's own rounding
  of ``duration_minutes``, #92) and its night's wakings from one ``GET /stats?days=30``.
* Weekly summary's Back returns to where it was opened (Log or More).
* New strings in English and Hebrew, without emoji.
"""

import json
import re
from pathlib import Path

from tests.test_no_emoji import EMOJI  # the one list of emoji and icon glyphs (#320)

STATIC = Path(__file__).resolve().parents[1] / "src" / "baby_sleep" / "static"
HTML = (STATIC / "index.html").read_text("utf-8")
APP_JS = (STATIC / "app.js").read_text("utf-8")
NEW_IDS = ("log-weekly", "log-add", "log-more", "log-menu", "log-bulk", "log-import")
NEW_IDS += ("log-excel", "log-csv")
NEW_KEYS = ("log.menu", "log.import", "log.nap", "log.night")
NEW_KEYS += ("log.comments", "log.comments.one")


def _strings(lang: str) -> dict[str, str]:
    data: dict[str, str] = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    return data


def _section(view_id: str) -> str:
    start = HTML.index(f'<section id="{view_id}"')
    return HTML[start : HTML.index("</section>", start)]


def _function(name: str) -> str:
    """The source of one top-level function in app.js (up to its closing brace)."""
    m = re.search(rf"(?:async )?function {name}\(.*?\n}}\n", APP_JS, flags=re.S)
    assert m, name
    return m.group(0)


def test_the_new_ids_exist_once_each_on_the_log() -> None:
    log = _section("view-log")
    for el in (*NEW_IDS, "notes-btn"):
        assert HTML.count(f'id="{el}"') == 1, el
        assert f'id="{el}"' in log, el
    # The ids that stay elsewhere are not copied onto the log.
    for el in ("weekly-btn", "export-btn", "export-csv-btn", "import-pick", "trends-btn"):
        assert f'id="{el}"' not in log, el
    add = re.search(r'<button[^>]*id="log-add"[^>]*>', log)
    assert add and 'data-i18n-aria="manual.addTitle"' in add.group(0)
    more = re.search(r'<button[^>]*id="log-more"[^>]*>', log)
    assert more and 'aria-expanded="false"' in more.group(0) and "aria-controls" in more.group(0)


def test_the_log_buttons_call_the_existing_functions() -> None:
    for wiring in (
        '$("log-weekly").addEventListener("click", () => openWeekly("log"))',
        '$("log-add").addEventListener("click", () => openManual())',
        '$("log-excel").addEventListener("click", onExport)',
        '$("log-csv").addEventListener("click", onExportCsv)',
        '$("notes-btn").addEventListener("click", openNotes)',
    ):
        assert wiring in APP_JS, wiring
    assert "openBulk()" in _function("onLogMenuClick")
    assert '$("import-file").click()' in _function("onLogMenuClick")
    # The downloads mark the button that was tapped as busy, whichever it is.
    assert "currentTarget" in _function("onExport") and "currentTarget" in _function("onExportCsv")


def test_notes_on_the_log_shows_the_unread_count() -> None:
    counts = re.search(r"const NOTES_COUNTS = \[(.*?)\];", APP_JS)
    assert counts and '"notes-btn"' in counts.group(1)
    notes = re.search(r'<button[^>]*id="notes-btn".*?</button>', HTML, re.S)
    assert notes and 'class="notes-count"' in notes.group(0)
    assert "💬" not in notes.group(0)


def test_a_row_has_no_emoji_and_no_added_manually() -> None:
    row = _function("entryHtml")
    assert "💬" not in row
    assert "log.addedManually" not in row
    assert 't("log.nap")' in row and 't("log.night")' in row
    # The comment line icon is the shared COMMENT_ICON (#320), hidden and in currentColor.
    icon = re.search(r"^const COMMENT_ICON = '(.*)';$", APP_JS, flags=re.M)
    assert icon and "${COMMENT_ICON}" in row
    assert 'aria-hidden="true"' in icon.group(1) and "currentColor" in icon.group(1)
    assert "log.addedManually" in _function("openSleep")


def test_the_day_header_adds_whole_minutes_and_shows_wakings_from_stats() -> None:
    render = _function("renderLog")
    assert "duration_minutes" not in render  # never the app's own sum (#92)
    assert "log.dayNaps" not in APP_JS and "log.dayNight" not in APP_JS
    assert "nightWakings(" in render and '"today.wakings"' in render
    assert "/stats?days=${LOG_STATS_DAYS}" in APP_JS
    assert re.search(r"^const LOG_STATS_DAYS = 30;", APP_JS, re.M)


def test_weekly_summary_goes_back_where_it_was_opened() -> None:
    assert '$("weekly-back").addEventListener("click", onWeeklyBack)' in APP_JS
    back = _function("onWeeklyBack")
    assert "openLog(" in back and "openMore()" in back


def test_a_consultant_gets_no_add_bulk_or_import() -> None:
    body = _function("renderLogHead")
    for el in ("log-add", "log-bulk", "log-import"):
        assert f'$("{el}").hidden = !isParent()' in body, el


def test_the_new_strings_are_in_both_languages_without_emoji() -> None:
    en, he = _strings("en"), _strings("he")
    for key in NEW_KEYS:
        assert en.get(key) and he.get(key), key
        assert re.search("[א-ת]", he[key]), (key, he[key])
        assert not EMOJI.search(en[key]) and not EMOJI.search(he[key]), key
    # Strings the log no longer uses are gone.
    for key in ("log.notes", "log.dayNaps", "log.dayNight"):
        assert key not in en and key not in he, key


def test_service_worker_cache_was_bumped() -> None:
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 78  # v77 is #312 (the week); this PR is v78 (#313)
