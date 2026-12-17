"""The upload screen of "Add several sleeps" (#38, slice 2), plus the export and template buttons.

The behaviour runs in node with the real functions from app.js, a fake page and a fake server
(``tests/js/import_screen.test.cjs``; skipped where node isn't installed, CI has it). The
checks below keep the screen, the server, ``tuning.py`` and the locale files in step. The
browser runs (EN + HE, 360 px) are in the PR.
"""

import json
import re
import shutil
import subprocess
import typing
from pathlib import Path

import pytest

from baby_sleep import tuning
from baby_sleep.schemas import SleepImportFileProblem
from baby_sleep.services.export import SLEEP_LOG_HEADERS
from baby_sleep.services.sleep_import import COLUMNS

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "src" / "baby_sleep" / "static"
APP_JS = (STATIC / "app.js").read_text("utf-8")
HTML = (STATIC / "index.html").read_text("utf-8")
NODE = shutil.which("node")
TEST = Path(__file__).resolve().parent / "js" / "import_screen.test.cjs"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_import_screen_in_node() -> None:
    assert NODE is not None
    run = subprocess.run(  # noqa: S603 - fixed args: node and our own test file
        [NODE, "--test", "--test-reporter=tap", str(TEST)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert "# fail 0" in run.stdout and "# pass 0" not in run.stdout, run.stdout


def _strings(lang: str) -> dict[str, str]:
    data: dict[str, str] = json.loads((STATIC / "locales" / f"{lang}.json").read_text("utf-8"))
    return data


def _js_object(name: str) -> dict[str, str]:
    m = re.search(rf"^const {name} = \{{(.*?)^\}};", APP_JS, re.M | re.S)
    assert m, f"{name} not found in app.js"
    return dict(re.findall(r'(\w+): "([^"]+)"', m.group(1)))


def test_the_form_and_the_server_flag_the_same_long_sleep() -> None:
    m = re.search(r"^const BULK_LONG_MIN = (\d+) \* 60;", APP_JS, re.M)
    assert m, "BULK_LONG_MIN not found in app.js"
    assert int(m.group(1)) * 60 == tuning.BULK_LONG_SLEEP_MIN


def test_every_whole_file_problem_has_a_translated_text() -> None:
    keys = _js_object("IMPORT_FILE_KEYS")
    types = typing.get_args(SleepImportFileProblem.model_fields["type"].annotation)
    assert set(keys) == set(types)
    for lang in ("en", "he"):
        strings = _strings(lang)
        for key in keys.values():
            assert strings.get(key), (lang, key)
        for key in ("import.err.tooManyRows", "import.err.tooManyNew"):
            assert "{max}" in strings[key], (lang, key)
            assert "{rows}" in strings[key], (lang, key)


def test_the_screen_names_the_columns_the_server_reads() -> None:
    """A line's problem names its column as the file does, so the names must be the export's."""
    columns = _js_object("IMPORT_COLUMNS")
    assert set(columns) == set(COLUMNS.values())
    for field, header in columns.items():
        assert header in SLEEP_LOG_HEADERS
        assert COLUMNS[header.lower()] == field


def test_the_new_strings_are_in_hebrew_too() -> None:
    en, he = _strings("en"), _strings("he")
    new = [k for k in en if k.startswith("import.") or k in ("log.csv", "log.csvTitle")]
    assert len(new) > 30
    for key in new:
        assert he.get(key), key
        # Real Hebrew, not English copied over.
        assert re.search("[א-ת]", he[key]), (key, he[key])


def test_buttons_are_on_their_screens() -> None:
    bulk = HTML[
        HTML.index('<section id="view-bulk"') : HTML.index(
            "</section>", HTML.index('<section id="view-bulk"')
        )
    ]
    for el in ('id="import-pick"', 'id="import-file"', 'id="template-csv"', 'id="template-xlsx"'):
        assert el in bulk, el
    assert 'accept=".csv,.xlsx' in bulk
    # The downloads moved from the log to More (#310).
    more = HTML[
        HTML.index('<section id="view-more"') : HTML.index(
            "</section>", HTML.index('<section id="view-more"')
        )
    ]
    assert 'id="export-btn"' in more and 'id="export-csv-btn"' in more
    # The log's "more" menu also opens the upload, through the same picker (#313).
    log = HTML[
        HTML.index('<section id="view-log"') : HTML.index(
            "</section>", HTML.index('<section id="view-log"')
        )
    ]
    assert 'id="log-import"' in log and 'id="import-file"' not in log
    assert '<section id="view-import"' in HTML
    views = re.search(r"^const VIEWS = \[[^\]]*\];", APP_JS, re.M | re.S)
    assert views and '"import"' in views.group(0)


def test_service_worker_cache_was_bumped() -> None:
    sw = (STATIC / "sw.js").read_text("utf-8")
    version = int(re.search(r'"sleep-log-v(\d+)"', sw).group(1))  # type: ignore[union-attr]
    assert version >= 44
